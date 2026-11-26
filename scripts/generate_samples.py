"""Generate the demo invoice PDFs in /samples.

Each vendor gets its own layout on purpose: different label wording, date
formats, PO reference styles and table shapes. That is what real AP inboxes
look like, and it is what the extraction step has to cope with.

Run:  python scripts/generate_samples.py
"""
from __future__ import annotations

import io
import json
import random
from pathlib import Path

from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "samples"
OUT.mkdir(exist_ok=True)

W, H = LETTER
BILL_TO = ["Brightwater Manufacturing Co.", "Accounts Payable", "1200 Industrial Pkwy", "Columbus, OH 43215"]


def money(v: float) -> str:
    return f"{v:,.2f}"


def table(c: canvas.Canvas, y: float, rows, cols, font="Helvetica", size=9.5, header_font="Helvetica-Bold",
          header=None, rule=True, row_h=18):
    """cols: list of (x, align). rows: list of tuples. Returns new y."""
    if header:
        c.setFont(header_font, size)
        for (x, align), text in zip(cols, header):
            (c.drawRightString if align == "r" else c.drawString)(x, y, text)
        y -= 6
        if rule:
            c.setLineWidth(0.6)
            c.line(cols[0][0], y, cols[-1][0], y)
        y -= 14
    c.setFont(font, size)
    for row in rows:
        for (x, align), text in zip(cols, row):
            (c.drawRightString if align == "r" else c.drawString)(x, y, str(text))
        y -= row_h
    return y


def totals(c, y, items, x_label=410, x_val=560, font="Helvetica", bold_last=True, size=10):
    for i, (label, val) in enumerate(items):
        last = i == len(items) - 1
        bold = {"Times-Roman": "Times-Bold"}.get(font, f"{font}-Bold")
        c.setFont(bold if (last and bold_last) else font, size + (1 if last else 0))
        c.drawString(x_label, y, label)
        c.drawRightString(x_val, y, val)
        y -= 17
    return y


# ---------------------------------------------------------------- happy path
def harbor_pine(path: Path):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle("Harbor & Pine Invoice HP-7731")
    c.setFillColor(HexColor("#2F4A3A"))
    c.rect(0, H - 10, W, 10, fill=1, stroke=0)
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(50, H - 60, "Harbor & Pine Office Co.")
    c.setFont("Helvetica", 9)
    for i, t in enumerate(["88 Lakeshore Commons, Suite 210", "Evanston, IL 60201", "Tax ID: 47-1182930"]):
        c.drawString(50, H - 76 - i * 12, t)
    c.setFont("Helvetica-Bold", 26)
    c.drawRightString(560, H - 60, "INVOICE")
    c.setFont("Helvetica", 10)
    meta = [("Invoice No:", "HP-7731"), ("Invoice Date:", "November 21, 2026"), ("Due Date:", "December 21, 2026"),
            ("PO Number:", "PO-4500201")]
    for i, (k, v) in enumerate(meta):
        c.drawString(390, H - 85 - i * 14, k)
        c.drawRightString(560, H - 85 - i * 14, v)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, H - 150, "BILL TO")
    c.setFont("Helvetica", 10)
    for i, t in enumerate(BILL_TO):
        c.drawString(50, H - 164 - i * 13, t)
    rows = [
        ("HP-1001", "Copy paper, letter, 10-ream case", "12", "48.50", "582.00"),
        ("HP-2210", "Toner cartridge, black HL-L6400", "6", "129.00", "774.00"),
        ("HP-3105", "Ergonomic task chair", "4", "249.00", "996.00"),
        ("HP-4120", "Whiteboard markers, 12-pack", "15", "8.90", "133.50"),
    ]
    cols = [(50, "l"), (115, "l"), (400, "r"), (480, "r"), (560, "r")]
    y = table(c, H - 250, rows, cols, header=("Item", "Description", "Qty", "Unit Price", "Amount"))
    c.line(50, y + 8, 560, y + 8)
    totals(c, y - 14, [("Subtotal", "2,485.50"), ("Sales Tax (8.25%)", "205.05"), ("Total Due", "$2,690.55")])
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, 150, "REMIT TO")
    c.setFont("Helvetica", 9)
    for i, t in enumerate(["Bank: Lakeview Savings Bank", "Account No: 300918274466", "Routing: 271070801",
                           "Terms: Net 30. Thank you for your business."]):
        c.drawString(50, 136 - i * 12, t)
    c.save()


# ---------------------------------------------------------------- EC1 split billing overrun
def ridgeway(path: Path):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle("Ridgeway Progress Invoice RE-2324")
    c.setFillColor(HexColor("#1D2B3A"))
    c.rect(0, H - 110, W, 110, fill=1, stroke=0)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, H - 50, "RIDGEWAY ELECTRICAL CONTRACTORS")
    c.setFont("Helvetica", 9)
    c.drawString(50, H - 66, "Licensed Electrical Contractor #EC-0047721  |  2150 W Fulton St, Chicago, IL 60612")
    c.setFont("Helvetica-Bold", 13)
    c.drawRightString(560, H - 92, "PROGRESS INVOICE")
    c.setFillColor(black)
    c.setFont("Helvetica", 10)
    left = [("Invoice #:", "RE-2324"), ("Date Issued:", "November 20, 2026"), ("Customer PO:", "4500188")]
    right = [("Project:", "Line 3 Electrical Fit-out"), ("Application:", "No. 3 of 3"), ("Terms:", "Net 30")]
    for i, ((k1, v1), (k2, v2)) in enumerate(zip(left, right)):
        yy = H - 140 - i * 15
        c.drawString(50, yy, k1)
        c.drawString(130, yy, v1)
        c.drawString(330, yy, k2)
        c.drawString(400, yy, v2)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, H - 200, "CUSTOMER")
    c.setFont("Helvetica", 10)
    for i, t in enumerate(BILL_TO):
        c.drawString(50, H - 214 - i * 13, t)
    rows = [
        ("Milestone 3 - Electrical fit-out Production Line 3 (final 30%)", "1", "14,400.00", "14,400.00"),
        ("Change Order CO-2 - additional conduit runs, Bay 4", "1", "3,850.00", "3,850.00"),
    ]
    cols = [(50, "l"), (400, "r"), (480, "r"), (560, "r")]
    y = table(c, H - 300, rows, cols, header=("Description", "Qty", "Rate", "Amount"))
    c.setFont("Helvetica-Oblique", 9)
    c.setFillColor(HexColor("#555555"))
    c.drawString(50, y - 6, "Contract value 48,000.00  |  Previously billed 33,600.00 (Applications 1-2)")
    c.drawString(50, y - 19, "CO-2 approved verbally on site by plant engineering, 11/12/2026.")
    c.setFillColor(black)
    totals(c, y - 50, [("Sub-total", "18,250.00"), ("Tax", "0.00"), ("Amount Due", "18,250.00")])
    c.setFont("Helvetica", 9)
    for i, t in enumerate(["Remit to: First Lakeshore Bank", "Account Number: 447188205563", "ABA Routing: 071000013"]):
        c.drawString(50, 120 - i * 12, t)
    c.save()


# ---------------------------------------------------------------- EC2 disguised duplicate
def kestrel(path: Path):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle("Kestrel Industrial Supply INV-42")
    c.setStrokeColor(HexColor("#C0392B"))
    c.setLineWidth(3)
    c.line(50, H - 40, 560, H - 40)
    c.setFont("Times-Bold", 22)
    c.drawString(50, H - 70, "Kestrel Industrial Supply")
    c.setFont("Times-Roman", 10)
    c.drawString(50, H - 86, "4410 S Kedzie Ave, Chicago, IL 60632  -  (312) 555-0141")
    c.setFont("Times-Bold", 16)
    c.drawRightString(560, H - 70, "INVOICE")
    grid = [(("Invoice Number", "INV-42"), ("P.O. #", "PO-4500123")),
            (("Invoice Date", "11/21/2026"), ("Terms", "Net 30"))]
    for i, pair in enumerate(grid):
        for j, (k, v) in enumerate(pair):
            x = 50 + j * 260
            c.setFont("Times-Bold", 10)
            c.drawString(x, H - 120 - i * 16, k)
            c.setFont("Times-Roman", 11)
            c.drawString(x + 95, H - 120 - i * 16, v)
    c.setFont("Times-Bold", 9)
    c.drawString(50, H - 175, "SOLD TO")
    c.setFont("Times-Roman", 10)
    for i, t in enumerate(BILL_TO):
        c.drawString(50, H - 189 - i * 13, t)
    rows = [
        ("KS-6204", "Deep groove ball bearing 6204-2RS", "400", "6.25", "2,500.00"),
        ("KS-M10", "Hex bolt M10x40 grade 8.8, box of 100", "50", "38.00", "1,900.00"),
        ("KS-LN10", "Nylon lock nut M10, box of 100", "60", "15.00", "900.00"),
        ("KS-GR2", "Lithium grease EP2 14oz cartridge", "180", "15.00", "2,700.00"),
    ]
    cols = [(50, "l"), (110, "l"), (400, "r"), (480, "r"), (560, "r")]
    y = table(c, H - 270, rows, cols, font="Times-Roman", header_font="Times-Bold",
              header=("SKU", "Description", "Qty", "Unit", "Ext. Price"))
    totals(c, y - 10, [("Subtotal", "8,000.00"), ("Tax @ 8%", "640.00"), ("TOTAL USD", "8,640.00")], font="Times-Roman")
    c.setFont("Times-Roman", 9)
    for i, t in enumerate(["Please remit to First Lakeshore Bank", "Account No: 447120482100   Routing: 071000013",
                           "Questions? ar@kestrelsupply.example"]):
        c.drawString(50, 110 - i * 12, t)
    c.save()


# ---------------------------------------------------------------- EC3 missing PO reference
def northbeam(path: Path):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle("Northbeam Logistics Freight Invoice NBL-5587")
    c.setFillColor(HexColor("#F2B705"))
    c.rect(50, H - 80, 36, 36, fill=1, stroke=0)
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 17)
    c.drawString(96, H - 60, "Northbeam Logistics LLC")
    c.setFont("Helvetica", 9)
    c.drawString(96, H - 74, "Asset-based truckload carrier  |  MC-884213  |  Columbus, OH")
    c.setFont("Helvetica-Bold", 14)
    c.drawRightString(560, H - 60, "FREIGHT INVOICE")
    c.setFont("Helvetica", 10)
    meta = [("Invoice No.", "NBL-5587"), ("Invoice Date:", "2026-11-19"), ("Shipper Ref:", "BWL-7781"),
            ("BOL:", "99812-99815")]
    for i, (k, v) in enumerate(meta):
        c.drawString(380, H - 100 - i * 14, k)
        c.drawRightString(560, H - 100 - i * 14, v)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, H - 110, "BILL TO")
    c.setFont("Helvetica", 10)
    for i, t in enumerate(BILL_TO):
        c.drawString(50, H - 124 - i * 13, t)
    c.setFont("Helvetica", 9)
    c.drawString(50, H - 200, "Lane: Chicago, IL (Brightwater Plant 2) to Columbus, OH (Brightwater DC)  -  Equipment: 53' dry van")
    rows = [("FTL Chicago, IL to Columbus, OH - full truckload, loads 11/10-11/17", "4", "1,150.00", "4,600.00")]
    cols = [(50, "l"), (400, "r"), (480, "r"), (560, "r")]
    y = table(c, H - 240, rows, cols, header=("Service", "Loads", "Rate", "Charge"))
    totals(c, y - 10, [("Subtotal", "4,600.00"), ("Tax", "0.00"), ("Amount Due", "4,600.00")])
    c.setFont("Helvetica", 9)
    for i, t in enumerate(["Remit: Midwest Commerce Bank", "Account No: 880214556031", "Routing: 071923909",
                           "Detention and accessorials billed separately where applicable."]):
        c.drawString(50, 130 - i * 12, t)
    c.save()


# ---------------------------------------------------------------- EC4 bank details changed
def solano(path: Path):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle("Solano Chemical Distributors Invoice SCD-30418")
    c.setFont("Helvetica-Bold", 19)
    c.drawString(50, H - 60, "Solano Chemical Distributors")
    c.setFont("Helvetica", 9)
    c.drawString(50, H - 75, "1801 Industrial Way, Stockton, CA 95206  |  (209) 555-0158")
    c.setFont("Helvetica-Bold", 22)
    c.drawRightString(560, H - 60, "INVOICE")
    c.setFont("Helvetica", 10)
    meta = [("Invoice No:", "SCD-30418"), ("Invoice Date:", "Nov 22, 2026"), ("PO Number:", "PO-4500225"),
            ("Terms:", "Net 30")]
    for i, (k, v) in enumerate(meta):
        c.drawString(390, H - 90 - i * 14, k)
        c.drawRightString(560, H - 90 - i * 14, v)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, H - 110, "BILL TO")
    c.setFont("Helvetica", 10)
    for i, t in enumerate(BILL_TO):
        c.drawString(50, H - 124 - i * 13, t)
    rows = [
        ("SC-IPA", "Isopropyl alcohol 99%, 55 gal drum", "10", "412.00", "4,120.00"),
        ("SC-ACE", "Acetone technical grade, 55 gal drum", "8", "385.00", "3,080.00"),
        ("SC-MS", "Mineral spirits, 5 gal pail", "50", "43.00", "2,150.00"),
    ]
    cols = [(50, "l"), (110, "l"), (400, "r"), (480, "r"), (560, "r")]
    y = table(c, H - 220, rows, cols, header=("Item", "Description", "Qty", "Unit Price", "Amount"))
    totals(c, y - 10, [("Subtotal", "9,350.00"), ("Sales Tax (7.5%)", "701.25"), ("Total Due", "10,051.25")])
    # the payload of the edge case: a "friendly" bank change notice
    c.setFillColor(HexColor("#FFF4D6"))
    c.setStrokeColor(HexColor("#E0B84C"))
    c.rect(50, 92, 510, 92, fill=1, stroke=1)
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(62, 166, "IMPORTANT: Our banking details have changed effective November 1, 2026.")
    c.setFont("Helvetica", 9.5)
    c.drawString(62, 151, "Please update your records and remit all payments to our new account below.")
    c.drawString(62, 134, "Bank: Pacific Crest Bank")
    c.drawString(62, 121, "Account No: 992033187745")
    c.drawString(62, 108, "Routing: 121000358")
    c.save()


# ---------------------------------------------------------------- messy input: scanned + within tolerance
def meridian_digital(path: Path):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setFont("Courier-Bold", 18)
    c.drawString(50, H - 60, "MERIDIAN PACKAGING LTD")
    c.setFont("Courier", 9)
    c.drawString(50, H - 75, "700 Commerce Dr, Indianapolis, IN 46241")
    c.setFont("Courier-Bold", 16)
    c.drawRightString(560, H - 60, "INVOICE")
    c.setFont("Courier", 11)
    meta = [("Invoice No:", "MPL-88213"), ("Invoice Date:", "11/18/2026"), ("PO:", "PO-4500176"), ("Terms:", "Net 45")]
    for i, (k, v) in enumerate(meta):
        c.drawString(360, H - 95 - i * 16, k)
        c.drawRightString(560, H - 95 - i * 16, v)
    c.setFont("Courier-Bold", 10)
    c.drawString(50, H - 110, "BILL TO")
    c.setFont("Courier", 11)
    for i, t in enumerate(BILL_TO):
        c.drawString(50, H - 126 - i * 14, t)
    rows = [("MP-RSC24", "Corrugated RSC carton 24x18x12", "5,000", "2.536", "12,680.00")]
    cols = [(50, "l"), (130, "l"), (400, "r"), (470, "r"), (560, "r")]
    y = table(c, H - 240, rows, cols, font="Courier", header_font="Courier-Bold", size=11,
              header=("Item", "Description", "Qty", "Unit", "Amount"))
    c.setFont("Courier", 9)
    c.drawString(130, y + 6, "200# test, kraft. Price adj. per resin index.")
    totals(c, y - 24, [("Subtotal", "12,680.00"), ("Sales Tax (7%)", "887.60"), ("Total Due", "13,567.60")],
           x_label=380, font="Courier", size=11)
    c.setFont("Courier", 10)
    for i, t in enumerate(["Bank: Heartland National Bank", "Account No: 210557388190", "Routing: 081000210"]):
        c.drawString(50, 120 - i * 14, t)
    c.save()


def scan(src: Path, dst: Path, seed: int = 7):
    """Rasterise a PDF and make it look like it went through an office scanner."""
    import fitz  # PyMuPDF
    from PIL import Image, ImageFilter

    rnd = random.Random(seed)
    doc = fitz.open(str(src))
    pix = doc[0].get_pixmap(dpi=150, colorspace=fitz.csGRAY)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    img = img.rotate(0.8, resample=Image.BICUBIC, expand=False, fillcolor=255)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    px = img.load()
    for _ in range(int(img.width * img.height * 0.004)):
        x, y = rnd.randrange(img.width), rnd.randrange(img.height)
        px[x, y] = rnd.choice((90, 140, 180))
    img = img.point(lambda v: min(255, int(v * 0.97 + 10)))  # grey paper, softer blacks
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150)
    dst.write_bytes(buf.getvalue())
    doc.close()


# ---------------------------------------------------------------- messy input: totals don't add up
def quanta(path: Path):
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle("Quanta Cloud Services Invoice QC-118204")
    c.setFillColor(HexColor("#5B3DF5"))
    c.circle(62, H - 56, 12, fill=1, stroke=0)
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(84, H - 62, "Quanta Cloud Services")
    c.setFont("Helvetica", 9)
    c.drawString(84, H - 76, "500 Howard St, San Francisco, CA 94105")
    c.setFont("Helvetica", 10)
    meta = [("Invoice #:", "QC-118204"), ("Issued:", "Nov 15, 2026"), ("Due:", "Dec 15, 2026"),
            ("Purchase Order:", "PO-4500220")]
    for i, (k, v) in enumerate(meta):
        c.drawString(380, H - 56 - i * 14, k)
        c.drawRightString(560, H - 56 - i * 14, v)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, H - 130, "BILLED TO")
    c.setFont("Helvetica", 10)
    for i, t in enumerate(BILL_TO):
        c.drawString(50, H - 144 - i * 13, t)
    rows = [("QC-ENT", "Enterprise platform subscription, 12 months", "1", "18,000.00", "18,000.00")]
    cols = [(50, "l"), (110, "l"), (400, "r"), (480, "r"), (560, "r")]
    y = table(c, H - 240, rows, cols, header=("Plan", "Description", "Qty", "Price", "Amount"))
    c.setFont("Helvetica", 9)
    c.drawString(110, y + 6, "Service period Dec 1 2026 to Nov 30 2027")
    totals(c, y - 20, [("Subtotal", "18,000.00"), ("Tax", "0.00"), ("Total Due", "19,800.00")])
    c.setFont("Helvetica", 9)
    for i, t in enumerate(["Bank: Pacific Federal Bank", "Account No: 550012993874", "Routing: 121140399"]):
        c.drawString(50, 120 - i * 12, t)
    c.save()


SAMPLES = [
    # id, file, builder, tag, title, story
    ("happy", "01_harbor-pine_HP-7731.pdf", harbor_pine, "Happy path", "Clean invoice, exact PO match",
     "Itemised digital PDF from an approved vendor. Every line ties to PO-4500201."),
    ("ec1", "02_ridgeway_RE-2324.pdf", ridgeway, "Edge 1 · Split billing", "Third milestone overruns the PO",
     "Two earlier invoices already billed $33.6k of a $48k PO. This one adds an unapproved change order."),
    ("ec2", "03_kestrel_INV-42.pdf", kestrel, "Edge 2 · Duplicate", "Re-sent invoice, new number format",
     "Same goods, same amount as INV-0042 (already paid). Number reformatted, date changed."),
    ("ec3", "04_northbeam_NBL-5587.pdf", northbeam, "Edge 3 · No PO", "Freight bill with no PO reference",
     "Carrier quotes its own shipment refs. The process has to infer which PO this belongs to."),
    ("ec4", "05_solano_SCD-30418.pdf", solano, "Edge 4 · Bank change", "Everything matches, except where the money goes",
     "Perfect PO match, but the remit-to account differs from the vendor master."),
    ("scan", "06_meridian_MPL-88213_scanned.pdf", None, "Messy input · Scan", "Scanned image, small price drift",
     "No text layer. Unit price 1.4% above PO, inside tolerance."),
    ("math", "07_quanta_QC-118204.pdf", quanta, "Messy input · Math", "Printed total doesn't add up",
     "Lines and subtotal say $18,000. Total due says $19,800."),
]


def main():
    manifest = []
    for sid, fname, builder, tag, title, story in SAMPLES:
        path = OUT / fname
        if sid == "scan":
            tmp = OUT / "_meridian_digital.pdf"
            meridian_digital(tmp)
            scan(tmp, path)
            tmp.unlink()
        else:
            builder(path)
        manifest.append({"id": sid, "file": fname, "tag": tag, "title": title, "story": story})
        print("wrote", path.name)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
