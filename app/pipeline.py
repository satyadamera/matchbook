"""Orchestrates one run: intake → extract → validate → vendor → PO match → duplicate → decision.

Each stage emits events into an in-memory buffer that the SSE endpoint streams
to the browser. The same events are saved on the run, so any past run can be
replayed exactly as it happened.
"""
from __future__ import annotations

import hashlib
import threading
import time
import traceback
import uuid
from pathlib import Path

import pdfplumber

from . import db, extract, rules
from .config import STAGE_MIN_MS, engine_model

STAGES = [
    ("intake", "Intake", "Receive the document and inspect it"),
    ("extract", "Extract", "Read the fields off the page"),
    ("validate", "Validate", "Required fields, arithmetic, tax, dates"),
    ("vendor", "Vendor", "Vendor master and remit-to bank"),
    ("po_match", "PO match", "Find the PO, check open balance and lines"),
    ("duplicate", "Duplicate", "Search the ledger for repeats"),
    ("decision", "Decision", "Apply policy and route"),
]

_live: dict[str, dict] = {}
_live_lock = threading.Lock()


def live(run_id: str) -> dict | None:
    with _live_lock:
        return _live.get(run_id)


class Run:
    def __init__(self, run_id: str):
        self.id = run_id
        self.t0 = time.perf_counter()
        self.events: list[dict] = []
        with _live_lock:
            _live[run_id] = {"events": self.events, "done": False}

    def t(self) -> int:
        return int((time.perf_counter() - self.t0) * 1000)

    def emit(self, **ev):
        ev["t"] = self.t()
        self.events.append(ev)

    def finish(self):
        with _live_lock:
            if self.id in _live:
                _live[self.id]["done"] = True


def _stage(run: Run, sid: str, fn):
    """Run one stage with start/end events and a minimum on-screen duration."""
    start = time.perf_counter()
    run.emit(type="stage", stage=sid, state="running")
    log = lambda text: run.emit(type="log", stage=sid, text=text)  # noqa: E731
    result = fn(log)
    elapsed = (time.perf_counter() - start) * 1000
    if elapsed < STAGE_MIN_MS:
        time.sleep((STAGE_MIN_MS - elapsed) / 1000)
    payload = result.to_dict() if isinstance(result, rules.StageResult) else result
    run.emit(type="stage", stage=sid, state="done", ms=int(elapsed), **payload)
    return result


def start(source: str, label: str | None, filename: str, path: str, engine_req: str | None) -> str:
    run_id = uuid.uuid4().hex[:10]
    engine = extract.resolve_engine(engine_req)
    db.create_run(run_id, source, label, filename, path, engine)
    run = Run(run_id)
    threading.Thread(target=_execute, args=(run, filename, path, engine), daemon=True).start()
    return run_id


def _execute(run: Run, filename: str, path: str, engine: str):
    run.emit(type="run", run_id=run.id, filename=filename, engine=engine,
             model=engine_model(engine),
             stages=[{"id": s, "name": n, "blurb": b} for s, n, b in STAGES])
    state: dict = {}
    all_findings: list[rules.Finding] = []
    try:
        # 1 intake
        def intake(log):
            raw = Path(path).read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            with pdfplumber.open(path) as pdf:
                pages = len(pdf.pages)
                chars = sum(len(p.chars) for p in pdf.pages)
            state["has_text"] = chars > 40
            log(f"{filename} · {len(raw) / 1024:.0f} KB · {pages} page{'s' if pages != 1 else ''}")
            log(f"sha256 {digest[:16]}…")
            log("Text layer found: digital PDF" if state["has_text"] else "No text layer: scanned image")
            return {"status": "pass", "summary": f"{pages} page{'s' if pages != 1 else ''} · "
                                                 f"{'digital' if state['has_text'] else 'scanned'}",
                    "checks": [{"label": "Valid PDF", "result": "pass", "detail": f"{pages} page(s)"},
                               {"label": "Document type", "result": "info",
                                "detail": "digital text layer" if state["has_text"] else "image only, needs OCR/vision"}],
                    "data": {"pages": pages, "sha256": digest, "has_text": state["has_text"]}}

        _stage(run, "intake", intake)

        # 2 extract
        def do_extract(log):
            fields, used, fallback = extract.run(path, state["has_text"], engine, log)
            state["inv"] = fields
            state["engine_used"] = used
            found = sum(1 for k in ("vendor_name", "invoice_number", "invoice_date", "po_reference", "subtotal",
                                    "tax_amount", "total") if fields.get(k) is not None)
            checks = [{"label": "Engine", "result": "warn" if fallback else "info",
                       "detail": fields.get("engine") + (f" (fallback: {fallback})" if fallback else "")},
                      {"label": "Header fields found", "result": "pass" if found >= 6 else "warn",
                       "detail": f"{found} of 7"},
                      {"label": "Line items", "result": "pass" if fields["line_items"] else "warn",
                       "detail": f"{len(fields['line_items'])} line(s)"}]
            return {"status": "warn" if fallback else "pass",
                    "summary": f"{fields.get('vendor_name') or 'unknown vendor'} · "
                               f"{fields.get('invoice_number') or 'no number'} · {rules.money(fields.get('total'))}",
                    "checks": checks, "data": {"fields": fields}}

        _stage(run, "extract", do_extract)
        ctx = rules.Context(state["inv"])

        # 3-6 rules
        for sid, fn in (("validate", rules.validate), ("vendor", rules.vendor_check), ("po_match", rules.po_match),
                        ("duplicate", rules.duplicate_check)):
            def go(log, fn=fn):
                res = fn(ctx)
                gap = min(0.11, STAGE_MIN_MS / 1000 / max(len(res.checks), 1)) if STAGE_MIN_MS else 0
                for c in res.checks:  # drip the checks onto the tape so a watcher can follow them
                    log(c["label"] + (f": {c['detail']}" if c["detail"] else ""))
                    time.sleep(gap)
                return res

            res = _stage(run, sid, go)
            all_findings.extend(res.findings)

        # 7 decision
        def do_decide(log):
            out = rules.decide(ctx, all_findings)
            state["decision"] = out
            log(f"{len(all_findings)} finding(s) → {out['decision'].replace('_', ' ').upper()}")
            return {"status": {"approved": "pass", "on_hold": "hold", "rejected": "fail"}[out["decision"]],
                    "summary": out["decision"].replace("_", " "), "checks": [], "data": {}}

        _stage(run, "decision", do_decide)
        out = state["decision"]
        inv = state["inv"]

        # post to ledger: approvals consume PO balance; holds are visible to duplicate checks
        if out["vendor_id"] and inv.get("invoice_number"):
            db.record_ledger(out["vendor_id"], inv["invoice_number"], inv.get("invoice_date"), out["po_number"],
                             ctx.subtotal, ctx.tax, ctx.total, out["decision"], run.id)

        run.emit(type="decision", **out)
        db.update_run(run.id, status="done", finished_at=db.now_iso(), decision=out["decision"],
                      headline=out["headline"], vendor_id=out["vendor_id"],
                      vendor_name=(ctx.vendor or {}).get("name") or inv.get("vendor_name"),
                      invoice_number=inv.get("invoice_number"), total=ctx.total, po_number=out["po_number"],
                      duration_ms=run.t(), findings=out["reasons"], extracted=inv, outcome=out,
                      extractor=state.get("engine_used", engine))
    except Exception as e:  # the process never dies silently: the run is routed to a person
        traceback.print_exc()
        run.emit(type="error", message=f"{type(e).__name__}: {e}")
        db.update_run(run.id, status="error", finished_at=db.now_iso(), decision="on_hold",
                      headline=f"Processing error, routed to manual review ({type(e).__name__})",
                      duration_ms=run.t())
    finally:
        run.emit(type="end")
        db.update_run(run.id, events=run.events)
        run.finish()


def resolve(run_id: str, action: str, note: str, reviewer: str) -> dict:
    """A reviewer's call on a held invoice.

    Approval never takes a PO past its value: when the hold was an overrun, only the part the PO still
    covers is approved and the excess is recorded as rejected (the vendor bills it again once the PO is
    amended)."""
    r = db.get_run(run_id)
    if not r or r["decision"] != "on_hold":
        raise ValueError("Only held runs can be resolved")
    if r.get("resolution"):
        raise ValueError("Run already resolved")
    if not note:
        raise ValueError("A note is required for the audit trail")
    out = r.get("outcome") or {}
    po = out.get("po_number")
    res = {"action": "approved" if action == "approve" else "rejected", "note": note, "reviewer": reviewer,
           "at": db.now_iso()}
    row = db.ledger_row_for_run(run_id)
    approvable = out.get("approvable")
    if action == "approve" and row and approvable is not None and row["subtotal"] \
            and approvable < row["subtotal"] - 0.005:
        if approvable <= 0.005:
            raise ValueError(f"Nothing is left on {po}. Amend the PO before approving, or reject the invoice")
        share = approvable / row["subtotal"]
        tax = round((row["tax"] or 0) * share, 2)
        db.approve_partially(run_id, po, round(approvable, 2), tax)
        res.update(approved_amount=round(approvable + tax, 2),
                   excess=round((row["total"] or 0) - approvable - tax, 2))
    else:
        db.update_ledger_for_run(run_id, res["action"], po)
    db.update_run(run_id, resolution=res)
    return res
