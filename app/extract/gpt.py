"""OpenAI extractor: same job, schema and instructions as the Claude one, different model.

The PDF goes to the Responses API as a file (OpenAI passes the model both the
text layer and an image of each page, so scans work too). Structured outputs in
strict mode force the reply into the same JSON schema, so the rules engine never
knows which model read the invoice.
"""
from __future__ import annotations

import base64
import json
import os
from typing import Callable

import openai

from ..config import OPENAI_EFFORT, OPENAI_MODEL
from .claude import SCHEMA, SYSTEM, ExtractionError

Log = Callable[[str], None]


def _reasoning_model(model: str) -> bool:
    return model.startswith(("gpt-5", "o1", "o3", "o4"))


def extract(path: str, log: Log) -> dict:
    with open(path, "rb") as fh:
        pdf_b64 = base64.standard_b64encode(fh.read()).decode("ascii")

    client = openai.OpenAI(timeout=90.0, max_retries=2)
    request = dict(
        model=OPENAI_MODEL,
        instructions=SYSTEM,
        input=[{
            "role": "user",
            "content": [
                {"type": "input_file", "filename": os.path.basename(path),
                 "file_data": f"data:application/pdf;base64,{pdf_b64}"},
                {"type": "input_text", "text": "Transcribe this invoice."},
            ],
        }],
        text={"format": {"type": "json_schema", "name": "invoice", "schema": SCHEMA, "strict": True}},
        max_output_tokens=16000,
        store=False,
    )
    if _reasoning_model(OPENAI_MODEL):
        request["reasoning"] = {"effort": OPENAI_EFFORT}
    log(f"Sending document to {OPENAI_MODEL} (structured output"
        + (f", effort={OPENAI_EFFORT})" if _reasoning_model(OPENAI_MODEL) else ")"))
    resp = client.responses.create(**request)

    if resp.status == "incomplete":
        reason = getattr(resp.incomplete_details, "reason", None) or "unknown"
        raise ExtractionError(f"Extraction was cut off ({reason})")
    for item in resp.output:
        for part in getattr(item, "content", None) or []:
            if getattr(part, "type", "") == "refusal":
                raise ExtractionError("Model declined to read this document")
    text = resp.output_text
    if not text:
        raise ExtractionError("Model returned no content")
    data = json.loads(text)
    u = resp.usage
    log(f"Received structured JSON · {u.input_tokens:,} in / {u.output_tokens:,} out tokens")
    data["engine"] = f"openai:{resp.model}"
    return data
