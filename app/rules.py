"""Deterministic rules engine. The model reads the invoice; this code decides.

Every stage returns `checks` (what was looked at, shown on the live tape) and
`findings` (anything that changes the outcome). The decision is a pure function
of the findings, so every outcome can be traced to a named rule and a number.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

from . import db
from .config import POLICY, RULE_INDEX, today

SEVERITY_RANK = {"info": 0, "warn": 1, "hold": 2, "reject": 3}


def money(v: float | None) -> str:
    return "—" if v is None else f"${v:,.2f}"


def mask(acct: str | None) -> str:
    return f"••••{acct[-4:]}" if acct else "—"


@dataclass
class Finding:
    code: str
    title: str
    detail: str
    owner: str | None = None
    action: str | None = None
    severity: str = ""
    stage: str = ""
    amount: float | None = None

    def __post_init__(self):
        rule = RULE_INDEX.get(self.code)
        if rule:
            self.severity = self.severity or rule[2]
            self.stage = self.stage or rule[1]


@dataclass
class StageResult:
    checks: list[dict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    data: dict = field(default_factory=dict)
    summary: str = ""

    def check(self, label: str, result: str, detail: str = ""):
        self.checks.append({"label": label, "result": result, "detail": detail})

    def add(self, f: Finding):
        self.findings.append(f)
        self.check(f.title, "fail" if f.severity == "reject" else "warn" if f.severity in ("hold", "warn") else "info",
                   f.detail)

    @property
    def status(self) -> str:
        sev = max((SEVERITY_RANK[f.severity] for f in self.findings), default=0)
        return {0: "pass", 1: "warn", 2: "hold", 3: "fail"}[sev]

    def to_dict(self) -> dict:
        return {"checks": self.checks, "findings": [asdict(f) for f in self.findings], "data": self.data,
                "summary": self.summary, "status": self.status}


# --- helpers --------------------------------------------------------------------
STOP = {"and", "the", "of", "for", "to", "a", "an", "with", "per", "box", "in", "on", "by"}


def tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (s or "").lower()) if t not in STOP}


def overlap(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def squash(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def norm_invoice_no(s: str | None) -> str:
    """'INV-0042', 'inv 42', 'INV42' -> 'INV42'."""
    t = re.sub(r"[^A-Z0-9]", "", (s or "").upper())
    return re.sub(r"\d+", lambda m: str(int(m.group())), t)


def digits_core(s: str | None) -> str:
    d = re.findall(r"\d+", s or "")
    return str(int(d[-1])) if d else ""


def d(iso: str | None) -> date | None:
    try:
        return date.fromisoformat(iso) if iso else None
    except ValueError:
        return None


class Context:
    """Everything the stages learn, passed forward."""

    def __init__(self, inv: dict):
        self.inv = inv
        self.subtotal: float | None = inv.get("subtotal")
        self.tax: float | None = inv.get("tax_amount")
        self.total: float | None = inv.get("total")
        self.vendor: dict | None = None
        self.po: dict | None = None
        self.po_inferred = False
        self.open_balance: float | None = None
        self.approvable: float | None = None


# --- stage: validate --------------------------------------------------------------
def validate(ctx: Context) -> StageResult:
    r = StageResult()
    inv, tol = ctx.inv, POLICY["math_tolerance"]
    conf = inv.get("confidence", {})

    # required fields
    if inv.get("invoice_number"):
        r.check("Invoice number present", "pass", inv["invoice_number"])
    else:
        r.add(Finding("FIELD_MISSING_NUMBER", "No invoice number on the document",
                      "Without a unique number the invoice can't be posted or checked for duplicates.",
                      owner="Vendor", action="Reissue the invoice with an invoice number"))
    if inv.get("total") is not None:
        r.check("Total due present", "pass", money(inv["total"]))
    else:
        r.add(Finding("FIELD_MISSING_TOTAL", "No total due found", "The document doesn't state an amount payable.",
                      owner="Vendor", action="Reissue the invoice with a clear total"))
    if inv.get("invoice_date"):
        r.check("Invoice date present", "pass", inv["invoice_date"])
    else:
        r.add(Finding("FIELD_MISSING_DATE", "No invoice date", "Terms and the duplicate window can't be applied.",
                      owner="AP clerk", action="Confirm the invoice date with the vendor"))

    # extraction confidence, only for fields that were actually found
    low = [k for k, v in conf.items() if inv.get(k) not in (None, [], "") and v < POLICY["min_field_confidence"]]
    if low:
        r.add(Finding("LOW_CONFIDENCE", f"Low read confidence: {', '.join(low)}",
                      "These values were hard to read; a person should check them against the image.",
                      owner="AP clerk", action=f"Verify {', '.join(low)} against the document"))
    else:
        r.check("Key fields read with confidence", "pass",
                f"lowest {min((v for k, v in conf.items() if inv.get(k)), default=1):.0%}")

    # a model's confidence is not reliable on an unreadable image: it can invent values and still report 90%
    if inv.get("document_quality") == "scanned_poor":
        r.add(Finding("POOR_SCAN", "Poor-quality scan",
                      "The image is blurry or damaged. Values read from it aren't trusted, whatever confidence was "
                      "reported, until a person compares them with the document.",
                      owner="AP clerk", action="Check every key field against the image, or ask the vendor for a "
                                               "clean copy"))

    # line arithmetic
    lines = inv.get("line_items") or []
    bad_ext = [li for li in lines if None not in (li["quantity"], li["unit_price"], li["amount"])
               and abs(li["quantity"] * li["unit_price"] - li["amount"]) > tol]
    for li in bad_ext:
        r.add(Finding("MATH_LINE_EXT", "Line extension is wrong",
                      f"“{li['description'][:48]}”: {li['quantity']:g} × {money(li['unit_price'])} = "
                      f"{money(li['quantity'] * li['unit_price'])}, invoice says {money(li['amount'])}.",
                      owner="Vendor", action="Reissue with corrected line amounts"))
    if lines and not bad_ext:
        r.check(f"{len(lines)} line(s): qty × price = amount", "pass")

    line_sum = round(sum(li["amount"] or 0 for li in lines), 2) if lines else None
    if ctx.subtotal is None:
        if line_sum is not None:
            ctx.subtotal = line_sum
            r.check("Subtotal not printed; derived from lines", "info", money(line_sum))
        elif ctx.total is not None:
            ctx.subtotal = round(ctx.total - (ctx.tax or 0), 2)
            r.check("Subtotal derived from total − tax", "info", money(ctx.subtotal))
    elif line_sum is not None:
        if abs(line_sum - ctx.subtotal) > tol:
            r.add(Finding("MATH_LINES", "Lines don't add up to the subtotal",
                          f"Lines sum to {money(line_sum)}; subtotal printed as {money(ctx.subtotal)}.",
                          owner="Vendor", action="Reissue with a corrected subtotal"))
        else:
            r.check("Lines add up to subtotal", "pass", money(line_sum))

    # subtotal + tax = total
    if ctx.subtotal is not None and ctx.total is not None:
        if ctx.tax is None:
            implied = round(ctx.total - ctx.subtotal, 2)
            if abs(implied) <= tol:
                ctx.tax = 0.0
                r.check("No tax line; total equals subtotal", "pass")
            elif implied > 0:
                ctx.tax = implied
                r.check("Tax not shown separately", "info",
                        f"implied tax {money(implied)}"
                        + (f" ({implied / ctx.subtotal:.2%})" if ctx.subtotal else "") + " treated as embedded")
            else:
                r.add(Finding("MATH_TOTAL", "Total is less than the subtotal",
                              f"Subtotal {money(ctx.subtotal)}, total {money(ctx.total)}.", owner="Vendor",
                              action="Reissue with a corrected total"))
        else:
            expect = round(ctx.subtotal + ctx.tax, 2)
            if abs(expect - ctx.total) > tol:
                r.add(Finding("MATH_TOTAL", "Printed total doesn't add up",
                              f"{money(ctx.subtotal)} + {money(ctx.tax)} tax = {money(expect)}, but the invoice asks "
                              f"for {money(ctx.total)} ({money(ctx.total - expect)} difference).",
                              owner="Vendor", action="Reissue with a corrected total", amount=ctx.total - expect))
            else:
                r.check("Subtotal + tax = total", "pass", f"{money(ctx.subtotal)} + {money(ctx.tax)}")

    # tax sanity
    if ctx.subtotal and ctx.tax:
        eff = ctx.tax / ctx.subtotal * 100
        printed = inv.get("tax_rate_percent")
        if eff > POLICY["max_tax_rate_pct"]:
            r.add(Finding("TAX_RATE_HIGH", f"Tax rate {eff:.2f}% is above the {POLICY['max_tax_rate_pct']:g}% ceiling",
                          "Check the vendor's tax registration and ship-to jurisdiction.", owner="AP clerk",
                          action="Confirm tax treatment"))
        elif printed and abs(printed - eff) > 0.1:
            r.check("Printed tax rate vs. calculated", "warn", f"printed {printed:g}%, actual {eff:.2f}%")
        else:
            r.check("Tax rate plausible", "pass", f"{eff:.2f}%")

    # dates & currency
    inv_date = d(inv.get("invoice_date"))
    if inv_date:
        if inv_date > today() + timedelta(days=1):
            r.add(Finding("DATE_FUTURE", "Invoice is dated in the future", f"Dated {inv_date}, today is {today()}.",
                          owner="AP clerk", action="Confirm the date with the vendor"))
        elif (today() - inv_date).days > POLICY["stale_invoice_days"]:
            r.add(Finding("DATE_STALE", "Invoice is over a year old", f"Dated {inv_date}.", owner="AP clerk",
                          action="Check whether this was already settled"))
        else:
            r.check("Invoice date in range", "pass", str(inv_date))
    if (inv.get("currency") or "USD") != "USD":
        r.add(Finding("CURRENCY", f"Billed in {inv['currency']}", "Purchase orders are in USD.", owner="AP clerk",
                      action="Confirm currency and FX treatment with the buyer"))

    # credit notes are money owed to us: never scheduled for payment, and always negative in the ledger.
    # Checked after the arithmetic, which runs on the amounts as printed.
    if inv.get("document_type") == "credit_note" or (ctx.total is not None and ctx.total < 0):
        for k in ("subtotal", "tax", "total"):
            v = getattr(ctx, k)
            if v is not None:
                setattr(ctx, k, -abs(v))
        r.add(Finding("CREDIT_NOTE", "Credit note, not a bill",
                      f"The vendor owes {money(abs(ctx.total or 0))} back. A credit note is never paid out.",
                      owner="AP clerk", action="Don't pay. Apply it against the vendor's next payment and "
                                               "confirm which PO it reduces"))

    n_fail = sum(1 for c in r.checks if c["result"] in ("fail", "warn"))
    r.summary = f"{len(r.checks)} checks · " + ("all clear" if not n_fail else f"{n_fail} flagged")
    r.data = {"subtotal": ctx.subtotal, "tax": ctx.tax, "total": ctx.total, "line_sum": line_sum}
    return r


# --- stage: vendor ------------------------------------------------------------------
def match_vendor(name: str | None) -> tuple[dict | None, float]:
    if not name:
        return None, 0.0
    key = squash(name)
    best, score = None, 0.0
    for v in db.vendors():
        for n in [v["name"]] + [a for a in (v["aliases"] or "").split("|") if a]:
            k = squash(n)
            s = 1.0 if (k == key or (len(k) > 5 and k in key)) else difflib.SequenceMatcher(None, k, key).ratio()
            if s > score:
                best, score = v, s
    return (best, score) if score >= 0.85 else (None, score)


def vendor_check(ctx: Context) -> StageResult:
    r = StageResult()
    inv = ctx.inv
    v, score = match_vendor(inv.get("vendor_name"))
    if not v:
        r.add(Finding("VENDOR_UNKNOWN", f"“{inv.get('vendor_name') or 'Unknown'}” isn't an approved vendor",
                      f"No vendor-master record matches (best similarity {score:.0%}).", owner="Procurement",
                      action="Onboard the vendor or identify the correct record"))
        r.summary = "no vendor-master match"
        return r
    ctx.vendor = v
    r.check("Matched vendor master", "pass", f"{v['vendor_id']} · {v['name']} ({score:.0%})")
    if v["status"] != "active":
        r.add(Finding("VENDOR_INACTIVE", f"{v['name']} is {v['status']}", "Payments to inactive vendors are blocked.",
                      owner="Procurement", action="Confirm whether the vendor should be reactivated"))
    else:
        r.check("Vendor active", "pass", v["payment_terms"])

    acct, routing = inv.get("remit_account_number"), inv.get("remit_routing_number")
    if acct or routing:
        acct_ok = not acct or acct == v["account_number"]
        rout_ok = not routing or routing == v["routing_number"]
        if acct_ok and rout_ok:
            r.check("Remit-to bank matches master", "pass", f"{v['bank_name']} {mask(v['account_number'])}")
        else:
            r.add(Finding(
                "BANK_MISMATCH", "Bank details differ from the vendor master",
                f"Invoice says pay {inv.get('remit_bank_name') or 'a new bank'} {mask(acct)}; master has "
                f"{v['bank_name']} {mask(v['account_number'])}."
                + (" The invoice itself announces a bank change, a common pattern in payment-diversion fraud."
                   if inv.get("payment_instruction_change") else ""),
                owner="Treasury",
                action=f"Call {v['name']} on the number on file {v['phone']} (not the invoice) to verify. "
                       f"Keep payment blocked until verified in writing."))
            r.data["bank"] = {"invoice": {"bank": inv.get("remit_bank_name"), "account": mask(acct),
                                          "routing": routing},
                              "master": {"bank": v["bank_name"], "account": mask(v["account_number"]),
                                         "routing": v["routing_number"]}}
    else:
        r.check("No bank details printed", "info", f"will pay to {v['bank_name']} {mask(v['account_number'])} on file")
    r.data["vendor"] = {"id": v["vendor_id"], "name": v["name"], "status": v["status"], "terms": v["payment_terms"]}
    r.summary = f"{v['vendor_id']} · {v['name']}"
    return r


# --- stage: PO match --------------------------------------------------------------------
def _po_text(po: dict) -> str:
    return " ".join([po["description"]] + [l["description"] for l in db.po_lines(po["po_number"])])


def infer_po(ctx: Context) -> list[dict]:
    if not ctx.vendor:
        return []
    inv_text = " ".join(li["description"] for li in ctx.inv.get("line_items") or []) or (ctx.inv.get("notes") or "")
    sub = ctx.subtotal or 0
    inv_date = d(ctx.inv.get("invoice_date"))
    tol = POLICY["price_tolerance_pct"]
    out = []
    for po in db.open_pos_for_vendor(ctx.vendor["vendor_id"]):
        billed, _ = db.po_billed(po["po_number"])
        open_bal = po["amount"] - billed
        desc = overlap(inv_text, _po_text(po))
        amt = 1.0 if sub <= open_bal * (1 + tol) else 0.5 * max(open_bal, 0) / sub if sub else 0
        dt = 1.0 if (inv_date and inv_date >= d(po["issue_date"])) else 0.3
        score = round(0.5 * desc + 0.35 * amt + 0.15 * dt, 3)
        out.append({"po_number": po["po_number"], "description": po["description"], "open_balance": round(open_bal, 2),
                    "score": score, "parts": {"description": round(desc, 2), "amount_fit": round(amt, 2),
                                              "date": dt}})
    return sorted(out, key=lambda x: -x["score"])


def po_match(ctx: Context) -> StageResult:
    r = StageResult()
    inv = ctx.inv
    ref = inv.get("po_reference")
    po = db.purchase_order(ref) if ref else None

    if ref and not po:
        r.add(Finding("PO_NOT_FOUND", f"{ref} doesn't exist", "The PO quoted on the invoice isn't in the PO register.",
                      owner="Buyer", action="Identify the correct PO"))
    elif po and ctx.vendor and po["vendor_id"] != ctx.vendor["vendor_id"]:
        r.add(Finding("PO_WRONG_VENDOR", f"{ref} belongs to another vendor",
                      f"{ref} was issued to {po['vendor_id']}, not {ctx.vendor['vendor_id']}.", owner="Buyer",
                      action="Confirm which PO this invoice belongs to"))
        po = None
    elif po and po["status"] != "open":
        r.add(Finding("PO_CLOSED", f"{ref} is {po['status']}", "No further invoices should be billed against it.",
                      owner="Buyer", action="Reopen the PO or point the vendor to the current one"))
    elif po:
        r.check("PO quoted on invoice", "pass", f"{po['po_number']} · {po['description']}")

    if not po:
        cands = infer_po(ctx)
        r.data["candidates"] = cands[:4]
        top = cands[0] if cands else None
        gap = top["score"] - cands[1]["score"] if len(cands) > 1 else 1.0
        if top and top["score"] >= POLICY["inferred_po_min_score"] and gap >= POLICY["inferred_po_min_gap"]:
            po = db.purchase_order(top["po_number"])
            ctx.po_inferred = True
            r.check(f"Searched {len(cands)} open PO(s) for {ctx.vendor['name']}", "info",
                    f"best {top['po_number']} scored {top['score']:.2f}, next {cands[1]['score']:.2f}"
                    if len(cands) > 1 else f"best {top['po_number']} scored {top['score']:.2f}")
            if not ref:
                r.add(Finding(
                    "PO_INFERRED", f"No PO quoted, likely {po['po_number']}",
                    f"Matched on vendor, line description ({top['parts']['description']:.0%} overlap) and open "
                    f"balance ({money(top['open_balance'])} available). Score {top['score']:.2f}.",
                    owner="Buyer", action=f"Confirm {po['po_number']} and ask the vendor to quote POs in future",
                    severity="warn" if POLICY["auto_apply_inferred_po"] else "hold"))
        elif not ref:
            r.add(Finding("PO_MISSING", "No PO quoted and none could be inferred",
                          f"{len(cands)} open PO(s) for this vendor; none scored above "
                          f"{POLICY['inferred_po_min_score']:.2f} with a clear lead.", owner="Buyer",
                          action="Provide the PO number or raise a PO"))

    ctx.po = po
    if not po:
        r.summary = "no PO to match against"
        return r

    # cumulative balance check: this is what catches split / progressive billing overruns
    billed, prior = db.po_billed(po["po_number"])
    open_bal = round(po["amount"] - billed, 2)
    sub = ctx.subtotal or 0
    variance = round(sub - open_bal, 2)
    allowed = min(POLICY["price_tolerance_pct"] * po["amount"], POLICY["price_tolerance_abs"])
    ctx.open_balance = open_bal
    r.data["po"] = {"po_number": po["po_number"], "description": po["description"], "amount": po["amount"],
                    "billed": billed, "open_before": open_bal, "this_invoice": sub, "variance": variance,
                    "allowed_variance": round(allowed, 2), "inferred": ctx.po_inferred, "buyer": po["buyer"],
                    "prior_invoices": [{"invoice_number": p["invoice_number"], "date": p["invoice_date"],
                                        "amount": p["subtotal"], "status": p["status"]} for p in prior]}
    if prior:
        r.check(f"{len(prior)} earlier invoice(s) on this PO", "info",
                f"{money(billed)} of {money(po['amount'])} already billed")
    if variance <= 0.005:
        r.check("Within PO open balance", "pass", f"{money(sub)} of {money(open_bal)} open")
        ctx.approvable = sub
    elif variance <= allowed:
        r.add(Finding("WITHIN_TOLERANCE", f"{money(variance)} over PO, inside tolerance",
                      f"Open balance {money(open_bal)}, invoice {money(sub)}. Tolerance is "
                      f"{POLICY['price_tolerance_pct']:.0%} of PO value capped at {money(POLICY['price_tolerance_abs'])}"
                      f" ({money(allowed)} here).", amount=variance))
        ctx.approvable = sub
    elif open_bal <= 0.005:
        r.add(Finding("OVER_PO_BALANCE", f"{po['po_number']} is already fully billed",
                      f"{money(billed)} of {money(po['amount'])} has been invoiced"
                      + (f" ({', '.join(p['invoice_number'] for p in prior)})" if prior else "")
                      + f"; nothing is left for this {money(sub)}.",
                      owner="Buyer", action=f"Check whether this repeats an earlier invoice; otherwise raise a new PO",
                      amount=variance))
        ctx.approvable = 0.0
    else:
        pct = variance / open_bal
        r.add(Finding("OVER_PO_BALANCE", f"Bills {money(variance)} more than {po['po_number']} has left",
                      f"{money(billed)} already billed + {money(sub)} now = {money(billed + sub)} against a "
                      f"{money(po['amount'])} PO ({(billed + sub) / po['amount']:.0%}). Over by {pct:.1%} of the open "
                      f"balance; tolerance is {money(allowed)}.",
                      owner="Buyer", action=f"Approve {money(max(open_bal, 0))} within the PO; amend the PO or "
                                            f"reject the {money(variance)} excess", amount=variance))
        ctx.approvable = max(open_bal, 0)

    # line-level match
    po_lines = db.po_lines(po["po_number"])
    matched_rows, not_on_po = [], []
    for li in inv.get("line_items") or []:
        best, bscore = None, 0.0
        for pl in po_lines:
            s = 1.0 if li["sku"] and pl["sku"] and li["sku"].upper() == pl["sku"].upper() else \
                overlap(li["description"], pl["description"])
            if s > bscore:
                best, bscore = pl, s
        row = {"description": li["description"], "amount": li["amount"], "po_line": None, "result": "pass", "note": ""}
        if not best or bscore < 0.34:
            not_on_po.append(li)
            row.update(result="warn", note="not on PO")
        else:
            row["po_line"] = best["line_no"]
            if best["match_type"] == "quantity" and li["unit_price"] is not None and best["unit_price"]:
                pv = (li["unit_price"] - best["unit_price"]) / best["unit_price"]
                if pv > POLICY["price_tolerance_pct"]:
                    r.add(Finding("LINE_PRICE", f"Price above PO on “{li['description'][:40]}”",
                                  f"{money(li['unit_price'])} vs PO {money(best['unit_price'])} (+{pv:.1%}).",
                                  owner="Buyer", action="Confirm the price change or ask for a credit note"))
                    row.update(result="warn", note=f"price +{pv:.1%}")
                elif pv > 0.0001:
                    row.update(result="info", note=f"price +{pv:.1%} (in tolerance)")
                if li["quantity"] and li["quantity"] > best["quantity"] + 1e-9:
                    r.add(Finding("LINE_QTY", f"More billed than ordered on “{li['description'][:40]}”",
                                  f"{li['quantity']:g} billed vs {best['quantity']:g} ordered.", owner="Buyer",
                                  action="Confirm receipt of the extra quantity"))
                    row.update(result="warn", note="qty over PO")
            else:
                row["note"] = row["note"] or "amount-based line"
        matched_rows.append(row)
    if not_on_po:
        amt = sum(li["amount"] or 0 for li in not_on_po)
        r.add(Finding("LINE_NOT_ON_PO", f"{len(not_on_po)} line(s) not on the PO",
                      "; ".join(f"“{li['description'][:60]}” {money(li['amount'])}" for li in not_on_po)
                      + (f". Note on invoice: {inv['notes']}" if inv.get("notes") else ""),
                      owner="Buyer", action="Raise a PO amendment / change order, or reject these lines", amount=amt))
    elif matched_rows:
        r.check(f"All {len(matched_rows)} line(s) map to PO lines", "pass")
    r.data["lines"] = matched_rows
    r.summary = f"{po['po_number']}{' (inferred)' if ctx.po_inferred else ''} · open {money(open_bal)}"
    return r


# --- stage: duplicate --------------------------------------------------------------
def duplicate_check(ctx: Context) -> StageResult:
    r = StageResult()
    inv = ctx.inv
    if not ctx.vendor:
        r.check("Skipped: vendor not identified", "info")
        r.summary = "skipped"
        return r
    ledger = db.ledger_for_vendor(ctx.vendor["vendor_id"])
    num, total, inv_date = inv.get("invoice_number"), ctx.total, d(inv.get("invoice_date"))
    key = norm_invoice_no(num)
    r.check(f"Compared against {len(ledger)} ledger record(s) for this vendor", "info",
            f"normalised number {key or '—'}")
    exact = [l for l in ledger if key and norm_invoice_no(l["invoice_number"]) == key]
    if exact:
        l = exact[0]
        same_fmt = l["invoice_number"] == num
        r.add(Finding("DUPLICATE", f"Already in the ledger as {l['invoice_number']}",
                      (f"Same number" if same_fmt else f"“{num}” and “{l['invoice_number']}” normalise to the same "
                       f"number ({key})") + f"; recorded {l['invoice_date']} for {money(l['total'])}, status "
                      f"{l['status']}.", owner="Vendor",
                      action="No payment. Tell the vendor this invoice was already received" +
                             (" and paid" if l["status"] == "paid" else "")))
        r.data["match"] = {"field_rows": [
            ["Invoice #", num, l["invoice_number"]], ["Date", inv.get("invoice_date"), l["invoice_date"]],
            ["PO", inv.get("po_reference"), l["po_number"]], ["Total", money(total), money(l["total"])],
            ["Status", "incoming", l["status"]]]}
    else:
        window = POLICY["duplicate_window_days"]
        probable = []
        for l in ledger:
            ld = d(l["invoice_date"])
            same_amt = total is not None and abs((l["total"] or 0) - total) < 0.01
            close = inv_date and ld and abs((inv_date - ld).days) <= window
            same_core = digits_core(num) and digits_core(num) == digits_core(l["invoice_number"])
            if same_amt and (close or same_core):
                probable.append(l)
        if probable:
            l = probable[0]
            r.add(Finding("PROBABLE_DUPLICATE", f"Looks like {l['invoice_number']} again",
                          f"Same vendor and amount ({money(total)}), {l['invoice_date']} vs {inv.get('invoice_date')}, "
                          f"different number.", owner="AP clerk",
                          action=f"Compare with {l['invoice_number']} before paying"))
            r.data["match"] = {"field_rows": [
                ["Invoice #", num, l["invoice_number"]], ["Date", inv.get("invoice_date"), l["invoice_date"]],
                ["Total", money(total), money(l["total"])], ["Status", "incoming", l["status"]]]}
        else:
            r.check("No duplicate or near-duplicate", "pass",
                    f"exact number, and same amount within {window} days")
    r.summary = r.findings[0].title if r.findings else "unique"
    return r


# --- decision ------------------------------------------------------------------------
def decide(ctx: Context, findings: list[Finding]) -> dict:
    worst = max((SEVERITY_RANK[f.severity] for f in findings), default=0)
    decision = {3: "rejected", 2: "on_hold"}.get(worst, "approved")
    blocking = sorted([f for f in findings if SEVERITY_RANK[f.severity] >= 2],
                      key=lambda f: -SEVERITY_RANK[f.severity])
    notes = [f for f in findings if f.severity == "warn"]
    inv, v = ctx.inv, ctx.vendor

    if decision == "approved":
        net = re.search(r"net\s*(\d+)", (v or {}).get("payment_terms") or "", re.I)  # "2/10 Net 30" -> 30
        terms = int(net.group(1)) if net else 30
        base = d(inv.get("invoice_date")) or today()
        pay_on = d(inv.get("due_date")) or base + timedelta(days=terms)
        headline = f"Matches {ctx.po['po_number']}. Scheduled for payment on {pay_on:%b %d, %Y}."
    else:
        pay_on = None
        headline = blocking[0].title if blocking else ""

    # who has to do what
    actions: dict[str, list[str]] = {}
    # a rejection ends the invoice's life: only list what the rejection itself requires
    acting = [f for f in blocking if f.severity == "reject"] if decision == "rejected" else blocking + notes
    for f in acting:
        if f.action and f.owner:
            if f.action not in actions.setdefault(f.owner, []):
                actions[f.owner].append(f.action)

    vendor_msg = None
    if decision == "rejected":
        reasons = [f for f in blocking if f.owner == "Vendor"] or blocking
        name = v["name"] if v else (inv.get("vendor_name") or "there")
        lines = "\n".join(f"  • {f.title}: {f.detail}" for f in reasons)
        vendor_msg = {
            "subject": f"Invoice {inv.get('invoice_number') or '(no number)'}: not processed",
            "body": f"Hello {name} team,\n\nWe received invoice {inv.get('invoice_number') or '(no number)'} "
                    f"for {money(ctx.total)} and couldn't process it:\n\n{lines}\n\n"
                    + ("Please send a corrected invoice and we'll process it on receipt."
                       if any(f.code.startswith(("MATH", "FIELD")) for f in reasons)
                       else "No action is needed if this was sent in error.")
                    + "\n\nThanks,\nAccounts Payable, Brightwater Manufacturing Co.",
        }
    return {
        "decision": decision,
        "headline": headline,
        "pay_on": pay_on.isoformat() if pay_on else None,
        "amount": ctx.total,
        "subtotal": ctx.subtotal,
        "approvable": ctx.approvable if decision != "rejected" else 0,
        "po_number": ctx.po["po_number"] if ctx.po else None,
        "po_inferred": ctx.po_inferred,
        "vendor_id": v["vendor_id"] if v else None,
        "actions": [{"owner": k, "items": vs} for k, vs in actions.items()],
        "vendor_message": vendor_msg,
        "reasons": [asdict(f) for f in sorted(findings, key=lambda f: -SEVERITY_RANK[f.severity])],
    }
