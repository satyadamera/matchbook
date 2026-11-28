"""Extraction dispatcher: pick an engine, normalise its output into one shape."""
from __future__ import annotations

import re
from typing import Callable

from ..config import engines
from . import local

Log = Callable[[str], None]

FIELDS = ["vendor_name", "invoice_number", "invoice_date", "due_date", "po_reference", "currency", "line_items",
          "subtotal", "tax_amount", "tax_rate_percent", "total", "remit_bank_name", "remit_account_number",
          "remit_routing_number", "payment_instruction_change", "notes", "document_type", "document_quality", "confidence", "engine"]


def resolve_engine(requested: str | None) -> str:
    """The requested engine if it's usable, else the first available one (Claude, OpenAI, local)."""
    available = [e["id"] for e in engines() if e["available"]]
    return requested if requested in available else available[0]


def _r2(v):
    return round(float(v), 4) if isinstance(v, (int, float)) else None


def normalise(d: dict) -> dict:
    out = {k: d.get(k) for k in FIELDS}
    out["line_items"] = [
        {"sku": li.get("sku") or None, "description": (li.get("description") or "").strip(),
         "quantity": _r2(li.get("quantity")), "unit_price": _r2(li.get("unit_price")), "amount": _r2(li.get("amount"))}
        for li in (d.get("line_items") or [])
    ]
    for k in ("subtotal", "tax_amount", "tax_rate_percent", "total"):
        out[k] = _r2(out[k])
    if out["remit_account_number"]:
        out["remit_account_number"] = re.sub(r"\D", "", str(out["remit_account_number"])) or None
    if out["po_reference"]:
        digits = re.sub(r"\D", "", str(out["po_reference"]))
        out["po_reference_raw"] = out["po_reference"]
        out["po_reference"] = f"PO-{digits}" if len(digits) >= 6 else out["po_reference"]
    out["currency"] = (out["currency"] or "USD").upper().replace("$", "USD")
    out["payment_instruction_change"] = bool(out["payment_instruction_change"])
    out["document_type"] = out["document_type"] or "invoice"
    conf = out["confidence"] or {}
    out["confidence"] = {k: float(conf.get(k, 0.0) or 0.0) for k in
                         ("vendor_name", "invoice_number", "invoice_date", "po_reference", "total", "line_items")}
    return out


def run(path: str, has_text: bool, engine: str, log: Log) -> tuple[dict, str, str | None]:
    """Returns (fields, engine_used, fallback_reason)."""
    if engine in ("claude", "openai"):
        try:
            if engine == "claude":
                from . import claude as model
            else:
                from . import gpt as model
            return normalise(model.extract(path, log)), engine, None
        except Exception as e:  # network, auth, refusal: degrade to local, never stop the line
            reason = f"{type(e).__name__}: {str(e)[:160]}"
            log(f"{engine} unavailable ({reason}); falling back to local extractor")
            return normalise(local.extract(path, has_text, log)), "local", reason
    return normalise(local.extract(path, has_text, log)), "local", None
