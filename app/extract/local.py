"""Local extractor: PDF text layer (or OCR for scans) + label-driven parsing.

No network, no API key. It's the fallback when Claude isn't configured or is
unreachable, so the process always runs. It's deliberately conservative: when a
label isn't found the field stays empty and confidence is 0, so the rules
engine routes the invoice to a person instead of guessing.
"""
from __future__ import annotations

import re
import statistics
import threading
from datetime import datetime
from typing import Callable

import pdfplumber

from .. import db

Log = Callable[[str], None]

NUM = r"\d{1,3}(?:,\d{3})*(?:\.\d{2,4})|\d+\.\d{2,4}"
MONEY = rf"\$?\s?({NUM})"
DATE = r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|[A-Za-z]{3,9}\.?\s*\d{1,2},?\s*\d{4})"
I = re.IGNORECASE

RX = {
    "invoice_number": re.compile(r"invoice\s*(?:no\.?|number|num|#)\s*[:#.]?\s*([A-Z0-9][A-Z0-9\-/]{1,30})", I),
    "invoice_date": re.compile(r"(?:invoice\s*date|date\s*issued|issued|^date)\s*[:.]?\s*" + DATE, I),
    "due_date": re.compile(r"(?:due\s*date|payment\s*due|\bdue)\s*[:.]?\s*" + DATE, I),
    "po_reference": re.compile(
        r"\b(?:purchase\s*order|customer\s*p\.?\s*o\.?|p\.?\s*o\.?)\s*(?:number|no\.?|#|ref(?:erence)?)?\s*[:#.]?\s*"
        r"(?:PO[\s-]?)?(\d{6,10})\b", I),
    "subtotal": re.compile(r"sub\s*-?\s*total\s*:?\s*" + MONEY, I),
    "tax": re.compile(r"\b(?:sales\s*tax|tax|vat|gst)\b(?!\s*id)\s*(?:\(\s*([\d.]+)\s*%\s*\)|@\s*([\d.]+)\s*%)?\s*:?\s*"
                      + MONEY, I),
    "total_primary": re.compile(r"(?:total\s*(?:amount\s*)?due|amount\s*due|balance\s*due|invoice\s*total|grand\s*total)"
                                r"\s*(?:\(?usd\)?)?\s*:?\s*" + MONEY, I),
    "total_fallback": re.compile(r"(?<![a-z-])total\s*(?:usd)?\s*:?\s*" + MONEY, I),
    "account": re.compile(r"(?:account|acct)\.?\s*(?:no\.?|number|#)?\s*[:#]?\s*(\d[\d -]{5,20}\d)", I),
    "routing": re.compile(r"(?:routing|aba)\s*(?:routing)?\s*(?:no\.?|number|#)?\s*[:#]?\s*(\d{9})", I),
    "bank_name": re.compile(r"((?:[A-Z][a-z&.']+\s*){1,4}Bank)\b"),
    "bank_change": re.compile(r"(bank(?:ing)?\s*(?:details|information|account)\s*(?:have|has)\s*changed|"
                              r"new\s*(?:bank|account)|update\s*your\s*records)", I),
}
LINE_RX = re.compile(
    r"^(?:(?P<sku>[A-Z]{1,4}-[A-Z0-9]+(?:-[A-Z0-9]+)*)\s+)?(?P<desc>.+?)\s+"
    rf"(?P<qty>\d{{1,3}}(?:,\d{{3}})*(?:\.\d+)?)\s+\$?(?P<unit>{NUM})\s+\$?(?P<amt>{NUM})$")


def num(s: str | None) -> float | None:
    if s is None:
        return None
    try:
        return float(s.replace(",", "").replace("$", "").strip())
    except ValueError:
        return None


def parse_date(s: str | None) -> str | None:
    if not s:
        return None
    t = s.replace(",", " ").replace(".", " ")
    t = re.sub(r"([A-Za-z])(\d)", r"\1 \2", t)
    t = re.sub(r"\s+", " ", t).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


# --- text acquisition ---------------------------------------------------------
def text_layer(path: str) -> list[str]:
    out = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            out.extend((page.extract_text() or "").splitlines())
    return [l.strip() for l in out if l.strip()]


_ocr_engine = None
_ocr_lock = threading.Lock()


def get_ocr(log: Log | None = None):
    """Load the OCR model once; concurrent callers wait for the same instance."""
    global _ocr_engine
    with _ocr_lock:
        if _ocr_engine is None:
            if log:
                log("Loading OCR model (first use)")
            from rapidocr import RapidOCR
            _ocr_engine = RapidOCR()
    return _ocr_engine


def ocr_lines(path: str, log: Log) -> list[tuple[str, float]]:
    """OCR every page, then rebuild reading-order rows (with skew correction)."""
    import numpy as np
    import pymupdf

    engine = get_ocr(log)
    rows_out: list[tuple[str, float]] = []
    doc = pymupdf.open(path)
    for pno, page in enumerate(doc):
        pix = page.get_pixmap(dpi=200)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        if pix.n == 1:
            img = np.repeat(img, 3, axis=2)
        elif pix.n == 4:
            img = img[:, :, :3]
        with _ocr_lock:  # one inference at a time; the model isn't shared-state safe
            res = engine(img)
        if res.boxes is None or not len(res.boxes):
            continue
        boxes = [(b, t, float(s)) for b, t, s in zip(res.boxes, res.txts, res.scores)]
        slopes = [(b[1][1] - b[0][1]) / (b[1][0] - b[0][0]) for b, _, _ in boxes if (b[1][0] - b[0][0]) > 150]
        skew = statistics.median(slopes) if slopes else 0.0
        heights = [abs(b[3][1] - b[0][1]) for b, _, _ in boxes]
        tol = 0.6 * (statistics.median(heights) if heights else 20)
        items = []
        for b, t, s in boxes:
            cx = sum(p[0] for p in b) / 4
            cy = sum(p[1] for p in b) / 4
            items.append((cy - skew * cx, cx, t, s))
        items.sort()
        row: list = []
        for it in items:
            if row and abs(it[0] - row[0][0]) > tol:
                rows_out.append(_join(row))
                row = []
            row.append(it)
        if row:
            rows_out.append(_join(row))
        log(f"Page {pno + 1}: {len(boxes)} text regions, skew {skew * 57.3:+.1f}°, {len(rows_out)} rows")
    doc.close()
    return rows_out


def _join(row) -> tuple[str, float]:
    row = sorted(row, key=lambda r: r[1])
    return " ".join(r[2] for r in row), min(r[3] for r in row)


# --- parsing -------------------------------------------------------------------
def _first(lines, key, group=1):
    for text, conf in lines:
        m = RX[key].search(text)
        if m:
            return m, conf
    return None, 0.0


def _identify_vendor(lines) -> tuple[str | None, float]:
    text = squash(" ".join(t for t, _ in lines[:14]))
    full = squash(" ".join(t for t, _ in lines))
    best = None
    for v in db.vendors():
        names = [v["name"]] + [a for a in (v["aliases"] or "").split("|") if a]
        for n in names:
            k = squash(n)
            if k and k in text:
                return v["name"], 0.97
            if k and k in full and best is None:
                best = (v["name"], 0.85)
    if best:
        return best
    # unknown vendor: assume the first non-title line is the letterhead
    for t, c in lines[:4]:
        if not re.fullmatch(r"(tax\s*)?invoice", t.strip(), I):
            return re.split(r"\s{2,}|\bINVOICE\b", t)[0].strip() or t, 0.5
    return None, 0.0


def parse(lines: list[tuple[str, float]], scanned: bool) -> dict:
    f: dict = {"confidence": {}}
    conf = f["confidence"]

    f["vendor_name"], conf["vendor_name"] = _identify_vendor(lines)

    invoice_no = None
    for text, c in lines:
        for m in RX["invoice_number"].finditer(text):
            if re.search(r"\d", m.group(1)):
                invoice_no, conf["invoice_number"] = m.group(1).rstrip(".-"), c
                break
        if invoice_no:
            break
    f["invoice_number"] = invoice_no
    conf.setdefault("invoice_number", 0.0)

    m, c = _first(lines, "invoice_date")
    f["invoice_date"] = parse_date(m.group(1)) if m else None
    conf["invoice_date"] = c if f["invoice_date"] else 0.0
    m, _ = _first(lines, "due_date")
    f["due_date"] = parse_date(m.group(1)) if m else None

    m, c = _first(lines, "po_reference")
    f["po_reference"] = f"PO-{m.group(1)}" if m else None
    conf["po_reference"] = c if m else 0.0

    m, _ = _first(lines, "subtotal")
    f["subtotal"] = num(m.group(1)) if m else None
    m, _ = _first(lines, "tax")
    if m:
        f["tax_amount"] = num(m.group(3))
        rate = m.group(1) or m.group(2)
        f["tax_rate_percent"] = float(rate) if rate else None
    else:
        f["tax_amount"], f["tax_rate_percent"] = None, None

    m, c = _first(lines, "total_primary")
    if not m:
        # last "total" line on the page, not the first: subtotal-like lines come earlier
        cands = [(RX["total_fallback"].search(t), cc) for t, cc in lines]
        cands = [(mm, cc) for mm, cc in cands if mm]
        m, c = cands[-1] if cands else (None, 0.0)
    f["total"] = num(m.group(1)) if m else None
    conf["total"] = c if m else 0.0

    items = []
    for text, c in lines:
        mm = LINE_RX.match(text)
        if mm:
            items.append({
                "sku": mm.group("sku"), "description": mm.group("desc").strip(" -|"),
                "quantity": num(mm.group("qty")), "unit_price": num(mm.group("unit")), "amount": num(mm.group("amt")),
            })
    f["line_items"] = items
    conf["line_items"] = (min(c for _, c in lines) if scanned else 0.95) if items else 0.0

    joined = "\n".join(t for t, _ in lines)
    m = RX["account"].search(joined)
    f["remit_account_number"] = re.sub(r"\D", "", m.group(1)) if m else None
    m = RX["routing"].search(joined)
    f["remit_routing_number"] = m.group(1) if m else None
    bank_lines = [t for t, _ in lines if re.search(r"bank|remit", t, I)]
    f["remit_bank_name"] = None
    for t in bank_lines:
        m = RX["bank_name"].search(t)
        if m:
            f["remit_bank_name"] = m.group(1).strip()
            break
    f["payment_instruction_change"] = bool(RX["bank_change"].search(joined))
    f["currency"] = "EUR" if re.search(r"\bEUR\b|€", joined) else "GBP" if re.search(r"\bGBP\b|£", joined) else "USD"
    notes = [t for t, _ in lines if re.search(r"changed|approved verbally|change order|reminder|copy", t, I)
             and not LINE_RX.match(t)]
    f["notes"] = " / ".join(notes[:3]) or None
    f["document_type"] = "credit_note" if re.search(r"credit\s*(note|memo)", joined, I) else "invoice"
    return f


def extract(path: str, has_text: bool, log: Log) -> dict:
    if has_text:
        log("Reading the PDF text layer")
        lines = [(t, 0.97) for t in text_layer(path)]
        scanned = False
    else:
        log("No text layer: running OCR")
        lines = ocr_lines(path, log)
        scanned = True
    log(f"{len(lines)} lines of text to parse")
    f = parse(lines, scanned)
    if scanned:
        mean = statistics.mean(c for _, c in lines) if lines else 0
        f["document_quality"] = "scanned_clear" if mean > 0.9 else "scanned_poor"
    else:
        f["document_quality"] = "clean_digital"
    f["engine"] = "local-ocr" if scanned else "local-text"
    return f
