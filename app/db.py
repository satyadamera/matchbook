"""SQLite store: the 'procurement system' (vendors, POs, ledger) plus run history."""
from __future__ import annotations

import csv
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH, SEED_DIR

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS vendors (
  vendor_id TEXT PRIMARY KEY, name TEXT, aliases TEXT, status TEXT, tax_id TEXT,
  bank_name TEXT, account_number TEXT, routing_number TEXT, phone TEXT, payment_terms TEXT
);
CREATE TABLE IF NOT EXISTS purchase_orders (
  po_number TEXT PRIMARY KEY, vendor_id TEXT, issue_date TEXT, description TEXT,
  amount REAL, currency TEXT, status TEXT, buyer TEXT
);
CREATE TABLE IF NOT EXISTS po_lines (
  po_number TEXT, line_no INTEGER, sku TEXT, description TEXT, quantity REAL,
  unit_price REAL, match_type TEXT, PRIMARY KEY (po_number, line_no)
);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, vendor_id TEXT, invoice_number TEXT, invoice_date TEXT,
  po_number TEXT, subtotal REAL, tax REAL, total REAL, status TEXT, recorded_at TEXT,
  run_id TEXT, source TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, seq INTEGER, created_at TEXT, finished_at TEXT, source TEXT, label TEXT,
  filename TEXT, file_path TEXT, extractor TEXT, status TEXT, decision TEXT, headline TEXT,
  vendor_id TEXT, vendor_name TEXT, invoice_number TEXT, total REAL, po_number TEXT,
  duration_ms INTEGER, findings TEXT, extracted TEXT, events TEXT, outcome TEXT, resolution TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conn():
    with _lock:
        c = sqlite3.connect(DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()


def _read_csv(name: str):
    with open(SEED_DIR / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def init(reset: bool = False) -> None:
    with conn() as c:
        if reset:
            for t in ("vendors", "purchase_orders", "po_lines", "ledger", "runs"):
                c.execute(f"DROP TABLE IF EXISTS {t}")
        c.executescript(SCHEMA)
        if c.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]:
            return
        for r in _read_csv("vendors.csv"):
            c.execute("INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?,?,?)", tuple(r.values()))
        for r in _read_csv("purchase_orders.csv"):
            c.execute("INSERT INTO purchase_orders VALUES (?,?,?,?,?,?,?,?)",
                      (r["po_number"], r["vendor_id"], r["issue_date"], r["description"], float(r["amount"]),
                       r["currency"], r["status"], r["buyer"]))
        for r in _read_csv("po_lines.csv"):
            c.execute("INSERT INTO po_lines VALUES (?,?,?,?,?,?,?)",
                      (r["po_number"], int(r["line_no"]), r["sku"] or None, r["description"], float(r["quantity"]),
                       float(r["unit_price"]), r["match_type"]))
        for r in _read_csv("invoice_ledger.csv"):
            c.execute("INSERT INTO ledger (vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total,"
                      " status, recorded_at, run_id, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (r["vendor_id"], r["invoice_number"], r["invoice_date"], r["po_number"], float(r["subtotal"]),
                       float(r["tax"]), float(r["total"]), r["status"], r["recorded_at"], None, "seed"))


def rows(sql: str, args=()) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql: str, args=()) -> dict | None:
    r = rows(sql, args)
    return r[0] if r else None


def execute(sql: str, args=()) -> None:
    with conn() as c:
        c.execute(sql, args)


# --- domain queries ---------------------------------------------------------
def vendors() -> list[dict]:
    return rows("SELECT * FROM vendors ORDER BY vendor_id")


def vendor(vendor_id: str) -> dict | None:
    return one("SELECT * FROM vendors WHERE vendor_id=?", (vendor_id,))


def purchase_order(po_number: str) -> dict | None:
    return one("SELECT * FROM purchase_orders WHERE po_number=?", (po_number,))


def po_lines(po_number: str) -> list[dict]:
    return rows("SELECT * FROM po_lines WHERE po_number=? ORDER BY line_no", (po_number,))


def open_pos_for_vendor(vendor_id: str) -> list[dict]:
    return rows("SELECT * FROM purchase_orders WHERE vendor_id=? AND status='open'", (vendor_id,))


BILLED_STATUSES = ("approved", "paid")


def po_billed(po_number: str) -> tuple[float, list[dict]]:
    """Amount already billed (pre-tax) against a PO by approved/paid invoices."""
    inv = rows("SELECT * FROM ledger WHERE po_number=? AND status IN ('approved','paid') ORDER BY invoice_date",
               (po_number,))
    return round(sum(r["subtotal"] or 0 for r in inv), 2), inv


def ledger_for_vendor(vendor_id: str) -> list[dict]:
    return rows("SELECT * FROM ledger WHERE vendor_id=? AND status != 'rejected' ORDER BY invoice_date", (vendor_id,))


def purchase_orders_with_usage() -> list[dict]:
    out = []
    for po in rows("SELECT p.*, v.name AS vendor_name FROM purchase_orders p JOIN vendors v USING(vendor_id)"
                   " ORDER BY po_number"):
        billed, inv = po_billed(po["po_number"])
        held = rows("SELECT COALESCE(SUM(subtotal),0) AS s FROM ledger WHERE po_number=? AND status='on_hold'",
                    (po["po_number"],))[0]["s"]
        po.update(billed=billed, open_balance=round(po["amount"] - billed, 2), on_hold=round(held, 2),
                  invoices=len(inv))
        out.append(po)
    return out


def record_ledger(vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total, status, run_id,
                  source="process"):
    execute("INSERT INTO ledger (vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total, status,"
            " recorded_at, run_id, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total, status, now_iso(), run_id,
             source))


def update_ledger_for_run(run_id: str, status: str, po_number: str | None = None) -> None:
    if po_number:
        execute("UPDATE ledger SET status=?, po_number=? WHERE run_id=?", (status, po_number, run_id))
    else:
        execute("UPDATE ledger SET status=? WHERE run_id=?", (status, run_id))


def ledger_row_for_run(run_id: str) -> dict | None:
    return one("SELECT * FROM ledger WHERE run_id=?", (run_id,))


def approve_partially(run_id: str, po_number: str | None, subtotal: float, tax: float) -> None:
    """Split a held invoice: the part the PO covers is approved, the excess is kept as a rejected line."""
    with conn() as c:
        row = c.execute("SELECT * FROM ledger WHERE run_id=?", (run_id,)).fetchone()
        excess_sub = round(row["subtotal"] - subtotal, 2)
        excess_tax = round((row["tax"] or 0) - tax, 2)
        c.execute("UPDATE ledger SET status='approved', po_number=?, subtotal=?, tax=?, total=? WHERE id=?",
                  (po_number or row["po_number"], subtotal, tax, round(subtotal + tax, 2), row["id"]))
        c.execute("INSERT INTO ledger (vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total, status,"
                  " recorded_at, run_id, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (row["vendor_id"], row["invoice_number"], row["invoice_date"], po_number or row["po_number"],
                   excess_sub, excess_tax, round(excess_sub + excess_tax, 2), "rejected", now_iso(), run_id,
                   "process · excess over PO"))


# --- runs ---------------------------------------------------------------------
JSON_COLS = ("findings", "extracted", "events", "outcome", "resolution")


def _decode(r: dict | None) -> dict | None:
    if r is None:
        return None
    for k in JSON_COLS:
        if r.get(k):
            r[k] = json.loads(r[k])
    return r


def create_run(run_id: str, source: str, label: str | None, filename: str, file_path: str, extractor: str) -> int:
    with conn() as c:
        seq = (c.execute("SELECT COALESCE(MAX(seq),0) FROM runs").fetchone()[0] or 0) + 1
        c.execute("INSERT INTO runs (id, seq, created_at, source, label, filename, file_path, extractor, status)"
                  " VALUES (?,?,?,?,?,?,?,?,?)", (run_id, seq, now_iso(), source, label, filename, file_path,
                                                  extractor, "running"))
    return seq


def update_run(run_id: str, **fields) -> None:
    if not fields:
        return
    for k in JSON_COLS:
        if k in fields and fields[k] is not None and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k], default=str)
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE runs SET {cols} WHERE id=?", (*fields.values(), run_id))


def get_run(run_id: str) -> dict | None:
    return _decode(one("SELECT * FROM runs WHERE id=?", (run_id,)))


def list_runs(limit: int = 200) -> list[dict]:
    out = []
    for r in rows("SELECT id, seq, created_at, finished_at, source, label, filename, extractor, status, decision,"
                  " headline, vendor_id, vendor_name, invoice_number, total, po_number, duration_ms, findings,"
                  " resolution FROM runs ORDER BY seq DESC LIMIT ?", (limit,)):
        out.append(_decode(r))
    return out
