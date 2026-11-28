"""Runtime configuration and the AP policy (every number the rules engine uses)."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Read KEY=value lines from .env for local runs. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
SEED_DIR = ROOT / "data" / "seed"
SAMPLES_DIR = ROOT / "samples"
STATIC_DIR = ROOT / "static"
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "matchbook.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# --- extraction -------------------------------------------------------------
CLAUDE_MODEL = os.getenv("EXTRACT_MODEL", "claude-opus-5-5")
CLAUDE_EFFORT = os.getenv("EXTRACT_EFFORT", "low")  # extraction is transcription, not reasoning
EXTRACTOR_DEFAULT = os.getenv("EXTRACTOR", "auto")  # auto | claude | local


# gpt-4.1-mini: cheapest model that got every prepared case right (nano models misread the scan's bank digits)
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
OPENAI_EFFORT = os.getenv("OPENAI_EFFORT", "low")  # only used by reasoning models (gpt-5*, o*)


def claude_available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def openai_available() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


def engines() -> list[dict]:
    """Extraction engines in order of preference. Model engines need a key; local always works."""
    return [
        {"id": "claude", "label": "Claude", "model": CLAUDE_MODEL, "effort": CLAUDE_EFFORT,
         "available": claude_available()},
        {"id": "openai", "label": "OpenAI", "model": OPENAI_MODEL,
         "effort": OPENAI_EFFORT if OPENAI_MODEL.startswith(("gpt-5", "o1", "o3", "o4")) else None,
         "available": openai_available()},
        {"id": "local", "label": "Local", "model": "local parser + OCR", "effort": None, "available": True},
    ]


def engine_model(engine: str) -> str:
    return next((e["model"] for e in engines() if e["id"] == engine), engine)


# --- pacing -----------------------------------------------------------------
# Deterministic stages finish in milliseconds. A short floor per stage keeps the
# live view readable for a human watching it; set to 0 for batch use.
STAGE_MIN_MS = int(os.getenv("STAGE_MIN_MS", "550"))

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_PAGES = int(os.getenv("MAX_PAGES", "10"))  # invoices are short; caps model cost on a public link
BUYER_NAME = "Brightwater Manufacturing Co."
BASE_CURRENCY = "USD"


def today() -> date:
    """Business date. Pinned via env so demo data stays coherent; defaults to real today."""
    v = os.getenv("BUSINESS_DATE")
    return date.fromisoformat(v) if v else date.today()


# --- AP policy ----------------------------------------------------------------
POLICY = {
    "price_tolerance_pct": 0.02,     # invoice may exceed PO open balance / unit price by up to 2% ...
    "price_tolerance_abs": 500.00,   # ... and never by more than $500
    "math_tolerance": 1.00,          # rounding slack when re-adding lines, tax and totals
    "min_field_confidence": 0.75,    # extracted key fields below this go to a human
    "duplicate_window_days": 45,     # same vendor + same amount inside this window = probable duplicate
    "inferred_po_min_score": 0.60,   # minimum score to suggest a PO when none is quoted
    "inferred_po_min_gap": 0.15,     # ... and it must beat the runner-up by this much
    "auto_apply_inferred_po": False, # "no PO, no pay": an inferred PO is a suggestion, a human confirms
    "max_tax_rate_pct": 15.0,
    "stale_invoice_days": 365,
}

# Rule catalogue: shown on the Policy page and used to label findings.
RULES = [
    # code, stage, outcome, description
    ("FIELD_MISSING_NUMBER", "validate", "reject", "No invoice number: it can't be posted or checked for duplicates."),
    ("FIELD_MISSING_TOTAL", "validate", "reject", "No total due could be found on the document."),
    ("FIELD_MISSING_DATE", "validate", "hold", "No invoice date: payment terms and duplicate window can't be applied."),
    ("LOW_CONFIDENCE", "validate", "hold", "A key field was read with low confidence; a person checks it against the image."),
    ("POOR_SCAN", "validate", "hold", "The scan is blurry or damaged. A model's own confidence isn't trusted on bad images, so a person checks every key field."),
    ("CREDIT_NOTE", "validate", "hold", "A credit note (money owed back to us) is never paid; it's applied against the vendor's next payment."),
    ("MATH_LINES", "validate", "reject", "Line items don't add up to the subtotal (beyond rounding)."),
    ("MATH_LINE_EXT", "validate", "reject", "A line's quantity × unit price doesn't equal its amount."),
    ("MATH_TOTAL", "validate", "reject", "Subtotal + tax doesn't equal the total due."),
    ("TAX_RATE_HIGH", "validate", "hold", "Effective tax rate is above the policy ceiling."),
    ("DATE_FUTURE", "validate", "hold", "Invoice is dated in the future."),
    ("DATE_STALE", "validate", "hold", "Invoice is more than a year old."),
    ("CURRENCY", "validate", "hold", "Invoice currency differs from the PO currency."),
    ("VENDOR_UNKNOWN", "vendor", "hold", "Vendor isn't in the vendor master."),
    ("VENDOR_INACTIVE", "vendor", "reject", "Vendor exists but is inactive / blocked."),
    ("BANK_MISMATCH", "vendor", "hold", "Remit-to bank details differ from the vendor master. Payment blocked pending call-back verification."),
    ("PO_NOT_FOUND", "po_match", "hold", "Quoted PO doesn't exist."),
    ("PO_WRONG_VENDOR", "po_match", "hold", "Quoted PO belongs to a different vendor."),
    ("PO_CLOSED", "po_match", "hold", "Quoted PO is closed."),
    ("PO_INFERRED", "po_match", "hold", "No PO quoted; a likely PO was inferred and needs a buyer to confirm."),
    ("PO_MISSING", "po_match", "hold", "No PO quoted and none could be inferred."),
    ("OVER_PO_BALANCE", "po_match", "hold", "Invoice exceeds the PO's open balance beyond tolerance (includes earlier partial invoices)."),
    ("WITHIN_TOLERANCE", "po_match", "warn", "Invoice is above the PO open balance but inside tolerance; accepted and noted."),
    ("LINE_NOT_ON_PO", "po_match", "hold", "An invoice line has no matching PO line."),
    ("LINE_PRICE", "po_match", "hold", "Unit price differs from the PO price beyond tolerance."),
    ("LINE_QTY", "po_match", "hold", "Quantity billed exceeds quantity ordered."),
    ("DUPLICATE", "duplicate", "reject", "Same vendor and same invoice number (after normalising format) already in the ledger."),
    ("PROBABLE_DUPLICATE", "duplicate", "hold", "Same vendor, same amount, close dates, different number."),
]
RULE_INDEX = {r[0]: r for r in RULES}
