# matchbook: invoice to decision

An accounts-payable process that takes a vendor invoice (PDF, scan or photo), reads it, checks it against the
procurement system, and returns a decision you can defend: **approve**, **hold for a named person**, or
**reject with a note to the vendor**. Every step is visible while it runs.

Built for the AI Solutions Analyst case study, problem PS-1.

```
Intake → Extract → Validate → Vendor → PO match → Duplicate → Decision
          (model)  └────────────── deterministic rules ──────────────┘
```

**The model reads; rules decide.** The model (OpenAI `gpt-4.1-mini` by default; Claude is also supported) only
transcribes the page into a fixed JSON schema, with a confidence score per field. Matching, tolerances, duplicate detection and the final call are plain Python with named rules
and explicit numbers ([app/config.py](app/config.py)). Every outcome traces back to a rule code, so it's
reproducible and auditable.

## What's in the UI

| Page | What it shows |
|---|---|
| **Process** | Drop an invoice or run a prepared case. A live "audit tape" shows each stage as it runs: extracted fields with confidence, every check, the PO balance bar, the ledger comparison. The verdict panel stamps the decision and lists the reasons, who acts next, a draft email to the vendor, and approve/reject buttons for held invoices. |
| **Ledger** | Dashboard: volume, straight-through rate, $ approved, $ waiting on a person, outcome mix, why invoices stop, the review queue, and every run (click a row to replay it). |
| **Records** | The system of record: POs with utilisation, the vendor master (bank on file), the invoice ledger. |
| **Policy** | Every rule, its outcome and its threshold. |

## Prepared cases

| Case | What's going on | Outcome |
|---|---|---|
| Happy path | Clean itemised PDF; every line ties to the PO | **Approved**, payment date set |
| Edge 1 · Split billing | Third milestone invoice: two earlier invoices already billed $33.6k of a $48k PO, and this one adds a $3,850 change order that isn't on the PO | **Hold** (buyer): a reviewer can approve the $14,400 the PO covers; the $3,850 excess is recorded as rejected |
| Edge 2 · Duplicate | Re-sent invoice: `INV-42` vs `INV-0042` (already paid), new date | **Rejected**, with a vendor note |
| Edge 3 · No PO | Freight bill quoting only shipment refs | **Hold** (buyer): PO inferred and scored, confirm with one click |
| Edge 4 · Bank change | Everything matches, but the invoice asks to pay a new bank account | **Hold** (treasury): payment blocked, call-back on the number on file |
| Messy · Scan | Image-only PDF; unit price 1.4% over PO | **Approved**, variance noted (inside tolerance) |
| Messy · Math | Lines say $18,000; total due says $19,800 | **Rejected**: the printed total is never trusted |

The process keeps state: approvals use up PO balance and land in the ledger, so **running the happy path twice
rejects the second run as a duplicate**. Use **Reset demo** (top right) to start clean.

See [docs/PROCESS.md](docs/PROCESS.md) for the process map, decision logic, edge-case rationale, assumptions and
a demo script.

## Run locally

```bash
python -m pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...     # optional (or OPENAI_API_KEY, or put either in .env); without one the local parser + OCR is used
uvicorn app.main:app --port 8000
# open http://localhost:8000
```

Check every case end to end, using a throwaway database:

```bash
python scripts/smoke_test.py          # local extractor
python scripts/smoke_test.py claude   # Claude extractor (needs the key)
python scripts/edge_suite.py          # 27 more scenarios: every rule, messy formats, adversarial inputs
```

The edge suite covers credit notes, unreadable photos and prompt injection. See
[docs/PROCESS.md](docs/PROCESS.md#beyond-the-prepared-cases-27-more-scenarios) for what it found.

Regenerate the sample PDFs with `python scripts/generate_samples.py`.

## Deploy

It's a single container: FastAPI serves the API and the UI, and SQLite seeds itself on boot.

- **Render** (free): push the repo, then New → Blueprint (uses [render.yaml](render.yaml)) and paste
  `OPENAI_API_KEY` when asked. The free plan sleeps after 15 minutes idle and takes about a minute to wake, so
  open the link a minute before a demo. Switch `plan` to `starter` to keep it awake.
- **Railway / Fly.io / Cloud Run**: deploy the [Dockerfile](Dockerfile). The app listens on `$PORT`.

| Env var | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | (none) | Enables Claude extraction. Without a model key, or if the API fails, the local extractor takes over and the tape says so. |
| `OPENAI_API_KEY` | (none) | Enables OpenAI extraction (same schema and instructions). Used when no Anthropic key is set; both can be picked in the UI. |
| `OPENAI_MODEL` | `gpt-4.1-mini` | OpenAI model used for extraction: the cheapest that read every prepared case correctly (~$0.001 per invoice). `OPENAI_EFFORT` (default `low`) applies to reasoning models only |
| `EXTRACT_MODEL` | `claude-opus-5-5` | Model used for extraction |
| `EXTRACT_EFFORT` | `low` | Extraction is transcription, not reasoning |
| `STAGE_MIN_MS` | `550` | Minimum on-screen time per stage so people can follow the live view; `0` for batch use |
| `BUSINESS_DATE` | today | Pin "today" for a reproducible demo |
| `DATA_DIR` | `./data` | Where SQLite and uploads live |

Data lives in SQLite on the container's disk, so a redeploy resets it to the seed state. That's intended for a demo.

## Layout

```
app/
  main.py          API routes, SSE stream, dashboard stats
  pipeline.py      stage orchestration, live events, ledger posting, reviewer resolution
  rules.py         validate / vendor / PO match / duplicate / decide
  extract/         gpt.py and claude.py (PDF → JSON schema), local.py (text layer or OCR + parser)
  config.py        policy thresholds and the rule catalogue
  db.py            SQLite: vendors, POs, PO lines, ledger, runs
static/            index.html, app.css, app.js (no build step)
data/seed/         vendor master, POs, PO lines, invoice history (CSV)
samples/           the prepared invoice PDFs + manifest
scripts/           generate_samples.py, smoke_test.py
```
