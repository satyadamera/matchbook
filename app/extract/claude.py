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
from .prompt import SCHEMA, SYSTEM, ExtractionError

Log = Callable[[str], None]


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
