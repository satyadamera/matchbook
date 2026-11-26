"""Claude extractor: the PDF goes to Claude as a document; JSON comes back in a fixed schema.

Claude reads the page the way a person does (layout, scans, odd labels), which
is what makes it robust across vendor formats. It's told to *transcribe*, not
to fix: if the printed total is wrong, we want the wrong total, because
catching it is the rules engine's job.
"""
from __future__ import annotations

import base64
import json
from typing import Callable

import anthropic

from ..config import CLAUDE_EFFORT, CLAUDE_MODEL

Log = Callable[[str], None]

CONF_KEYS = ["vendor_name", "invoice_number", "invoice_date", "po_reference", "total", "line_items"]
S = {"type": ["string", "null"]}
N = {"type": ["number", "null"]}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "vendor_name": S,
        "invoice_number": S,
        "invoice_date": {"type": ["string", "null"], "description": "ISO YYYY-MM-DD"},
        "due_date": {"type": ["string", "null"], "description": "ISO YYYY-MM-DD"},
        "po_reference": {"type": ["string", "null"], "description": "Buyer purchase order number exactly as printed"},
        "currency": S,
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"sku": S, "description": {"type": "string"}, "quantity": N, "unit_price": N,
                               "amount": N},
                "required": ["sku", "description", "quantity", "unit_price", "amount"],
            },
        },
        "subtotal": N,
        "tax_amount": N,
        "tax_rate_percent": N,
        "total": N,
        "remit_bank_name": S,
        "remit_account_number": {"type": ["string", "null"], "description": "Digits only"},
        "remit_routing_number": S,
        "payment_instruction_change": {"type": "boolean"},
        "notes": S,
        "document_quality": {"type": "string", "enum": ["clean_digital", "scanned_clear", "scanned_poor"]},
        "confidence": {
            "type": "object",
            "additionalProperties": False,
            "properties": {k: {"type": "number"} for k in CONF_KEYS},
            "required": CONF_KEYS,
        },
    },
    "required": ["vendor_name", "invoice_number", "invoice_date", "due_date", "po_reference", "currency",
                 "line_items", "subtotal", "tax_amount", "tax_rate_percent", "total", "remit_bank_name",
                 "remit_account_number", "remit_routing_number", "payment_instruction_change", "notes",
                 "document_quality", "confidence"],
}

SYSTEM = """You transcribe vendor invoices for an accounts-payable team. Your output feeds a rules engine that \
decides whether the invoice gets paid, so accuracy matters more than completeness.

Transcribe what is printed. Never correct, infer or recompute values: if the lines don't add up to the printed \
total, return the printed numbers as they are. If a field isn't on the document, return null rather than \
guessing. In particular, only fill po_reference when a buyer purchase order number is actually printed; \
shipment refs, BOL numbers and project names are not PO numbers.

Dates go out as YYYY-MM-DD. Money values are plain numbers without currency symbols or thousands separators. \
List every billable line in line_items; leave out subtotal, tax and total rows.

remit_* fields hold the bank details printed for payment, if any. Set payment_instruction_change to true when \
the document says the payment or banking details have changed or asks the buyer to update its records.

notes: one short sentence with anything an AP clerk should know that the fields don't capture (for example \
a change order, a verbal approval, or a "copy" or "reminder" stamp). Use null if there's nothing.

confidence: for each listed field, give 0 to 1 for how sure you are that you read it correctly from the page. \
Use less than 0.7 when the print is smudged, cut off or ambiguous, and 0 when the field is absent."""


class ExtractionError(Exception):
    pass


def extract(path: str, log: Log) -> dict:
    with open(path, "rb") as fh:
        pdf_b64 = base64.standard_b64encode(fh.read()).decode("ascii")

    client = anthropic.Anthropic(timeout=90.0, max_retries=2)
    request = dict(
        model=CLAUDE_MODEL,
        max_tokens=16000,
        system=SYSTEM,
        output_config={"effort": CLAUDE_EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{
            "role": "user",
            "content": [
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_b64}},
                {"type": "text", "text": "Transcribe this invoice."},
            ],
        }],
    )
    log(f"Sending document to {CLAUDE_MODEL} (structured output, effort={CLAUDE_EFFORT})")
    try:
        # Server-side fallback: if the model declines, the API reruns the request on a fallback model.
        resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **request)
    except anthropic.BadRequestError as e:
        if "fallback" not in str(e).lower():
            raise
        resp = client.messages.create(**request)

    if resp.stop_reason == "refusal":
        raise ExtractionError("Model declined to read this document")
    if resp.stop_reason == "max_tokens":
        raise ExtractionError("Extraction was cut off (max_tokens)")
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if not text:
        raise ExtractionError("Model returned no content")
    data = json.loads(text)
    u = resp.usage
    log(f"Received structured JSON · {u.input_tokens:,} in / {u.output_tokens:,} out tokens")
    data["engine"] = f"claude:{resp.model}"
    return data
