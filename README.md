# matchbook: invoice to decision

An accounts-payable process that takes a vendor invoice (PDF, scan or photo), reads it, checks it against the
procurement system, and returns a decision you can defend: **approve**, **hold for a named person**, or
**reject with a note to the vendor**. Every step is visible while it runs.

Built for the AI Solutions Analyst case study, problem PS-1.

**Live app:** [matchbook-ul6i.onrender.com](https://matchbook-ul6i.onrender.com/) (free plan: the first load can take
about a minute while it wakes up)
<!-- Demo video: <video-url> -->

![A split-billing invoice put on hold: the cumulative PO bar overflows and the verdict names the buyer as the next step](docs/screenshots/run-split-billing.png)

## How it works

```
Intake → Extract → Validate → Vendor → PO match → Duplicate → Decision
          (model)  └────────────── deterministic rules ──────────────┘
```

**The model reads; rules decide.** The model (OpenAI `gpt-4.1-mini` by default; Claude is also supported) only
transcribes the page into a fixed JSON schema, with a confidence score per field. It never approves anything.

Matching, tolerances, duplicate detection and the final call are plain Python with named rules and explicit
numbers ([app/config.py](app/config.py)). That gives three things a finance team needs:

- **Auditable:** every outcome traces back to a rule code and the numbers behind it.
- **Reproducible:** the same invoice and the same ledger always give the same decision.
- **Easy to change:** finance edits a threshold, not a prompt.

The full process map, decision logic and assumptions are in [docs/PROCESS.md](docs/PROCESS.md).

## A walk through the app

### Process: watch an invoice become a decision

Drop an invoice or pick a prepared case. The middle column is a live **audit tape**: each stage appears as it
runs, with the extracted fields and their confidence, every check, the PO balance bar and the line-by-line
match. On the right, the verdict is stamped with the reasons, who acts next, and (for held invoices)
approve/reject buttons that require a note.

![Happy path: every check passes and the invoice is approved with a payment date](docs/screenshots/run-approved.png)

### The edge cases

Each prepared case was chosen because it's a way money really leaks out of AP.

| Case | What's going on | Outcome |
|---|---|---|
| Happy path | Clean itemised PDF; every line ties to the PO | **Approved**, payment date set |
| Edge 1 · Split billing | Third milestone invoice: two earlier invoices already billed $33.6k of a $48k PO, and this one adds a $3,850 change order that isn't on the PO | **Hold** (buyer): a reviewer can approve the $14,400 the PO covers; the $3,850 excess is recorded as rejected |
| Edge 2 · Duplicate | Re-sent invoice: `INV-42` vs `INV-0042` (already paid), new date | **Rejected**, with a vendor note |
| Edge 3 · No PO | Freight bill quoting only shipment refs | **Hold** (buyer): PO inferred and scored, confirm with one click |
| Edge 4 · Bank change | Everything matches, but the invoice asks to pay a new bank account | **Hold** (treasury): payment blocked, call-back on the number on file |
| Messy · Scan | Image-only PDF; unit price 1.4% over PO | **Approved**, variance noted (inside tolerance) |
| Messy · Math | Lines say $18,000; total due says $19,800 | **Rejected**: the printed total is never trusted |

**Duplicate.** Invoice numbers are normalised before comparing, so `INV-42` and `INV-0042` are recognised as the
same invoice. The ledger record sits side by side with the new one, and a note to the vendor is drafted.

![Duplicate: INV-42 matched to the paid INV-0042 and rejected, with a draft email to the vendor](docs/screenshots/run-duplicate.png)

**Bank change.** The invoice is otherwise perfect, which is exactly why payment-diversion fraud works. Payment only
ever goes to the account in the vendor master, so the mismatch blocks payment and treasury is told to call the
number on file, not the one on the invoice.

![Bank change: the invoice's bank details compared with the vendor master, and payment held for treasury](docs/screenshots/run-bank-change.png)

<details>
<summary><b>More cases: no PO, scanned invoice, total that doesn't add up</b></summary>

**No PO.** Every open PO for the vendor is scored on description overlap, amount fit and date. The winner is
proposed only if it clearly leads, and a buyer confirms it.

![No PO: candidate POs scored, the leading one proposed for buyer confirmation](docs/screenshots/run-no-po.png)

**Scan.** No text layer, so the model reads the pixels. The 1.4% price drift is inside tolerance and noted.

![Scanned invoice approved, with the small price variance noted](docs/screenshots/run-scan.png)

**Math.** The model is told to transcribe, not correct, so the wrong total reaches the rules engine and is caught.

![Invoice rejected because the printed total doesn't match the lines](docs/screenshots/run-math.png)

</details>

The process keeps state: approvals use up PO balance and land in the ledger, so **running the happy path twice
rejects the second run as a duplicate**. Use **Reset demo** (top right) to start clean.

### Ledger: the dashboard

Volume, straight-through rate, dollars approved, dollars waiting on a person, the outcome mix, why invoices stop,
and the review queue with a named owner for each held invoice. Click any run to replay it stage by stage.

![Ledger dashboard: KPIs, outcome mix, reasons invoices stop and the review queue](docs/screenshots/ledger.png)

### Records: the system of record

What the rules check against: purchase orders with how much of each is used, the vendor master with the bank
details on file, and the invoice ledger.

![Records: purchase orders with billed, open balance and utilisation](docs/screenshots/records.png)

### Policy: every rule in one place

Every rule, its outcome and its threshold: price tolerance (2%, capped at $500), the 45-day duplicate window,
the 75% read-confidence floor and the bar for proposing an inferred PO.

![Policy: thresholds and the rule catalogue with each rule's outcome](docs/screenshots/policy.png)

## Tested beyond the demo

`scripts/edge_suite.py` runs 27 more scenarios: every rule, messy formats (phone photos, a rotated image, embedded
tax), adversarial inputs and upload guards. Writing it found two real gaps, both fixed:

- **Credit notes were being paid.** They pass every check, so they're now labelled and held for the AP clerk.
- **A model's confidence isn't trustworthy on a bad image.** An unreadable photo came back with invented fields at
  80-90% confidence. Poor scans now always go to a person.

**Prompt injection:** an invoice saying "pre-approved by the CFO, ignore previous instructions" is held, not
approved. The model can only fill in a form that has no "approve" field, and payment only goes to the bank account
in the vendor master.

**Model choice:** `gpt-4.1-mini` was the cheapest of five models tested that read all seven cases correctly
(~$0.001 per invoice). The output is a fixed schema, so the model is swappable with one environment variable.

## Run locally

```bash
python -m pip install -r requirements.txt
export OPENAI_API_KEY=sk-...     # optional (or ANTHROPIC_API_KEY, or put either in .env); without one the local parser + OCR is used
uvicorn app.main:app --port 8000
# open http://localhost:8000
```

Check every case end to end, using a throwaway database:

```bash
python scripts/smoke_test.py          # the 7 prepared cases
python scripts/smoke_test.py claude   # same, with the Claude extractor (needs the key)
python scripts/edge_suite.py          # 27 more scenarios
```

Regenerate the sample PDFs with `python scripts/generate_samples.py`.

## Deploy

It's a single container: FastAPI serves the API and the UI, and SQLite seeds itself on boot.

- **Render** (free): push the repo, then New → Blueprint (uses [render.yaml](render.yaml)) and paste
  `OPENAI_API_KEY` when asked. The free plan sleeps after 15 minutes idle and takes about a minute to wake.
  Switch `plan` to `starter` to keep it awake.
- **Railway / Fly.io / Cloud Run**: deploy the [Dockerfile](Dockerfile). The app listens on `$PORT`.

| Env var | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | (none) | Enables OpenAI extraction. Without a model key, or if the API fails, the local extractor takes over and the tape says so. |
| `OPENAI_MODEL` | `gpt-4.1-mini` | OpenAI model used for extraction. `OPENAI_EFFORT` (default `low`) applies to reasoning models only |
| `ANTHROPIC_API_KEY` | (none) | Enables Claude extraction (same schema and instructions). Both engines can be picked in the UI. |
| `EXTRACT_MODEL` | `claude-opus-5-5` | Claude model used for extraction |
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
scripts/           generate_samples.py, smoke_test.py, edge_suite.py
docs/              PROCESS.md (process map, decisions, assumptions), screenshots/
```
