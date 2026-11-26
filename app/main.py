"""HTTP API + static UI."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import uuid
from collections import Counter
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, extract, pipeline
from .config import (CLAUDE_EFFORT, CLAUDE_MODEL, MAX_PAGES, MAX_UPLOAD_BYTES, POLICY, RULES, SAMPLES_DIR, STATIC_DIR,
                     UPLOAD_DIR, claude_available, engines, today)

app = FastAPI(title="Matchbook · AP invoice desk", docs_url="/api/docs")
db.init()


def manifest() -> list[dict]:
    return json.loads((SAMPLES_DIR / "manifest.json").read_text(encoding="utf-8"))


# --- meta -------------------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/meta")
def meta():
    return {
        "claude_available": claude_available(),
        "model": CLAUDE_MODEL,
        "effort": CLAUDE_EFFORT,
        "engines": engines(),
        "default_engine": extract.resolve_engine(None),
        "business_date": today().isoformat(),
        "stages": [{"id": s, "name": n, "blurb": b} for s, n, b in pipeline.STAGES],
        "samples": manifest(),
    }


@app.get("/api/policy")
def policy():
    return {"policy": POLICY,
            "rules": [{"code": c, "stage": s, "outcome": o, "description": d} for c, s, o, d in RULES]}


@app.get("/api/samples/{name}")
def sample_file(name: str):
    files = {m["file"] for m in manifest()}
    if name not in files:
        raise HTTPException(404)
    return FileResponse(SAMPLES_DIR / name, media_type="application/pdf")


# --- runs ---------------------------------------------------------------------------
def _page_count(raw: bytes) -> int:
    """Page count, or 0 when the file can't be parsed (the pipeline then routes it to manual review)."""
    import pymupdf
    try:
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            return doc.page_count
    except Exception:
        return 0


def _image_to_pdf(raw: bytes, dest: Path) -> None:
    import pymupdf
    img = pymupdf.open(stream=raw)
    pdf_bytes = img.convert_to_pdf()
    dest.write_bytes(pdf_bytes)


@app.post("/api/runs")
async def create_run(sample_id: str | None = Form(None), engine: str | None = Form(None),
                     file: UploadFile | None = File(None)):
    if sample_id:
        m = next((s for s in manifest() if s["id"] == sample_id), None)
        if not m:
            raise HTTPException(404, "Unknown sample")
        run_id = pipeline.start("sample", m["tag"], m["file"], str(SAMPLES_DIR / m["file"]), engine)
        return {"run_id": run_id}
    if not file:
        raise HTTPException(400, "Send a sample_id or a file")
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File is larger than 15 MB")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", file.filename or "upload.pdf")[:80]
    dest = UPLOAD_DIR / f"{uuid.uuid4().hex[:8]}_{Path(name).stem}.pdf"
    if raw[:5] == b"%PDF-":
        pages = _page_count(raw)
        if pages > MAX_PAGES:
            raise HTTPException(413, f"That PDF has {pages} pages; invoices up to {MAX_PAGES} pages are accepted")
        dest.write_bytes(raw)
    elif raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:3] == b"\xff\xd8\xff":
        _image_to_pdf(raw, dest)
    else:
        raise HTTPException(415, "Upload a PDF, PNG or JPG")
    run_id = pipeline.start("upload", None, name, str(dest), engine)
    return {"run_id": run_id}


@app.get("/api/runs")
def list_runs():
    return db.list_runs()


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    r = db.get_run(run_id)
    if not r:
        raise HTTPException(404)
    r.pop("file_path", None)
    return r


@app.get("/api/runs/{run_id}/document")
def run_document(run_id: str):
    r = db.get_run(run_id)
    if not r or not r.get("file_path") or not Path(r["file_path"]).exists():
        raise HTTPException(404)
    return FileResponse(r["file_path"], media_type="application/pdf")


@app.get("/api/runs/{run_id}/events")
async def run_events(run_id: str):
    async def stream():
        sent = 0
        while True:
            lv = pipeline.live(run_id)
            if lv is None:  # finished in an earlier process: replay from storage
                r = db.get_run(run_id)
                for ev in (r or {}).get("events") or [{"type": "end"}]:
                    yield f"data: {json.dumps(ev, default=str)}\n\n"
                return
            events = lv["events"]
            while sent < len(events):
                yield f"data: {json.dumps(events[sent], default=str)}\n\n"
                sent += 1
            if lv["done"] and sent >= len(events):
                return
            await asyncio.sleep(0.08)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Resolution(BaseModel):
    action: str
    note: str = ""
    reviewer: str = "AP reviewer"


@app.post("/api/runs/{run_id}/resolve")
def resolve(run_id: str, body: Resolution):
    if body.action not in ("approve", "reject"):
        raise HTTPException(400, "action must be approve or reject")
    if not body.note.strip():
        raise HTTPException(400, "A note is required for the audit trail")
    try:
        return pipeline.resolve(run_id, body.action, body.note.strip()[:500], body.reviewer.strip()[:60])
    except ValueError as e:
        raise HTTPException(409, str(e))


# --- dashboard & records -------------------------------------------------------------
def final_state(r: dict) -> str:
    if r.get("resolution"):
        return r["resolution"]["action"]
    return r.get("decision") or "running"


@app.get("/api/stats")
def stats():
    runs = [r for r in db.list_runs(1000) if r["status"] in ("done", "error")]
    n = len(runs)
    auto = [r for r in runs if r["decision"] == "approved"]
    states = Counter(final_state(r) for r in runs)
    exceptions = Counter()
    for r in runs:
        for f in r.get("findings") or []:
            if f["severity"] in ("hold", "reject"):
                exceptions[f["code"]] += 1
    def amount(r: dict) -> float:  # a partly approved overrun counts only what was approved
        res = r.get("resolution") or {}
        return res.get("approved_amount", r["total"] or 0) if res.get("action") == "approved" else r["total"] or 0

    sum_of = lambda rs: round(sum(amount(r) for r in rs), 2)  # noqa: E731
    durations = [r["duration_ms"] for r in runs if r.get("duration_ms")]
    return {
        "runs": n,
        "straight_through_rate": (len(auto) / n) if n else None,
        "approved_value": sum_of([r for r in runs if final_state(r) == "approved"]),
        "held_value": sum_of([r for r in runs if final_state(r) == "on_hold"]),
        "rejected_value": sum_of([r for r in runs if final_state(r) == "rejected"]),
        "avg_duration_ms": int(sum(durations) / len(durations)) if durations else None,
        "states": {k: states.get(k, 0) for k in ("approved", "on_hold", "rejected")},
        "needs_review": states.get("on_hold", 0),
        "exceptions": [{"code": k, "count": v} for k, v in exceptions.most_common()],
        "engines": Counter((r["extractor"] or "?") for r in runs),
    }


@app.get("/api/records")
def records():
    vendors = db.vendors()
    for v in vendors:
        v["account_masked"] = f"••••{v['account_number'][-4:]}"
        v.pop("account_number", None)
    ledger = db.rows("SELECT l.*, v.name AS vendor_name FROM ledger l LEFT JOIN vendors v USING(vendor_id)"
                     " ORDER BY l.id DESC")
    return {"vendors": vendors, "purchase_orders": db.purchase_orders_with_usage(), "ledger": ledger}


@app.post("/api/reset")
def reset():
    db.init(reset=True)
    for p in UPLOAD_DIR.glob("*"):
        if p.is_file():
            p.unlink(missing_ok=True)
        else:
            shutil.rmtree(p, ignore_errors=True)
    return {"ok": True}


# --- UI ---------------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.exception_handler(Exception)
async def unhandled(_, exc: Exception):
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)


@app.on_event("startup")
def _warm_extractor():
    """Load the default extractor in the background so the first invoice isn't slow.

    On a small free instance, importing an AI SDK takes many seconds; doing it at boot (while the host is
    still waking up) keeps that out of the first demo run. OCR is only loaded when no model engine is
    configured, since it's just a fallback then."""
    import importlib
    import threading

    engine = extract.resolve_engine(None)

    def warm():
        try:
            if engine == "local":
                from .extract import local
                local.get_ocr()
            else:
                importlib.import_module(f".extract.{'gpt' if engine == 'openai' else 'claude'}", __package__)
        except Exception as e:  # warm-up is an optimisation; a failure here must not stop the app
            print("Extractor warm-up skipped:", e)

    threading.Thread(target=warm, daemon=True).start()
