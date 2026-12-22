"""Build the synthetic "Kestrel Freight" investigation case as split raw images.

Output (under tests/demo_case/kestrel_case/evidence/):
    Laptop/KF-LT-0231.001 .002 .003   FAT32 laptop disk, 64 MiB in 24 MiB segments
    Phone/RV-PHONE.001 .002 .003      FAT32 phone storage, 40 MiB in 16 MiB segments
    image_manifest.json               SHA-256 of each full image and each segment

Everything is FICTION. People, companies, addresses, numbers and events are invented;
e-mail domains use the reserved ``.example.test`` space and IPs use TEST-NET ranges.
The builder is deterministic: same bytes on every run.

Run:  .venv\\Scripts\\python.exe tests\\demo_case\\kestrel_case\\build_case.py
"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import struct
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

SECTOR = 512
RESERVED = 32
OUT = Path(__file__).resolve().parent / "evidence"


# --------------------------------------------------------------------------
# FAT32 writer: sub-directories, long file names, timestamps, deleted entries
# --------------------------------------------------------------------------

def fat_dt(ts: datetime) -> tuple[int, int]:
    date = ((ts.year - 1980) << 9) | (ts.month << 5) | ts.day
    time = (ts.hour << 11) | (ts.minute << 5) | (ts.second // 2)
    return date, time


class Node:
    def __init__(self, name, data=None, created=None, modified=None, accessed=None, deleted=False):
        self.name = name
        self.data = data            # None => directory
        self.children: list[Node] = []
        self.created = created
        self.modified = modified or created
        self.accessed = accessed or self.modified
        self.deleted = deleted
        self.cluster = 0
        self.dir_clusters: list[int] = []
        self.parent: Node | None = None

    @property
    def is_dir(self):
        return self.data is None


def _short_ok(name: str) -> bool:
    base, _, ext = name.rpartition(".")
    if not base:
        base, ext = name, ""
    return (name == name.upper() and len(base) <= 8 and len(ext) <= 3
            and all(c.isalnum() or c in "_-" for c in base + ext))


def _short_name(name: str, taken: set[str]) -> str:
    if _short_ok(name):
        base, _, ext = name.rpartition(".")
        if not base:
            base, ext = name, ""
        s = base.ljust(8) + ext.ljust(3)
        taken.add(s)
        return s
    base, _, ext = name.rpartition(".")
    if not base:
        base, ext = name, ""
    clean = "".join(c for c in base.upper() if c.isalnum())[:6] or "FILE"
    ext = "".join(c for c in ext.upper() if c.isalnum())[:3]
    n = 1
    while True:
        s = f"{clean}~{n}".ljust(8) + ext.ljust(3)
        if s not in taken:
            taken.add(s)
            return s
        n += 1


def _checksum(short11: bytes) -> int:
    s = 0
    for b in short11:
        s = (((s & 1) << 7) + (s >> 1) + b) & 0xFF
    return s


def _lfn_entries(name: str, short11: bytes) -> list[bytes]:
    chars = list(name) + ["\0"]
    while len(chars) % 13:
        chars.append("\uffff")
    chunks = [chars[i:i + 13] for i in range(0, len(chars), 13)]
    out = []
    ck = _checksum(short11)
    for idx in range(len(chunks) - 1, -1, -1):
        seq = idx + 1
        if idx == len(chunks) - 1:
            seq |= 0x40
        c = chunks[idx]
        e = bytearray(32)
        e[0] = seq
        e[11] = 0x0F
        e[13] = ck
        for pos, ch in zip(list(range(1, 11, 2)) + list(range(14, 26, 2)) + [28, 30], c):
            struct.pack_into("<H", e, pos, ord(ch))
        out.append(bytes(e))
    return out


def _entry(short11: bytes, attr: int, cluster: int, size: int, n: Node | None) -> bytes:
    e = bytearray(32)
    e[0:11] = short11
    e[11] = attr
    if n and n.created:
        cd, ct = fat_dt(n.created)
        wd, wt = fat_dt(n.modified)
        ad, _ = fat_dt(n.accessed)
        struct.pack_into("<HHH", e, 14, ct, cd, ad)
        struct.pack_into("<HH", e, 22, wt, wd)
    struct.pack_into("<H", e, 20, cluster >> 16)
    struct.pack_into("<H", e, 26, cluster & 0xFFFF)
    struct.pack_into("<I", e, 28, size)
    return bytes(e)


def build_fat32(label: str, total_bytes: int, root: Node, serial: int) -> bytes:
    total_sectors = total_bytes // SECTOR
    spf = (total_sectors * 4 + SECTOR - 1) // SECTOR + 1
    data_start = (RESERVED + 2 * spf) * SECTOR
    clusters = total_sectors - RESERVED - 2 * spf
    assert clusters > 65525, "needs >65525 clusters to be FAT32"
    img = bytearray(total_sectors * SECTOR)
    fat = [0] * (clusters + 2)
    fat[0], fat[1] = 0x0FFFFFF8, 0x0FFFFFFF
    nxt = 2

    def alloc(count: int) -> list[int]:
        nonlocal nxt
        cs = list(range(nxt, nxt + count))
        nxt += count
        assert nxt < clusters + 2, "image too small"
        return cs

    def chain(cs: list[int], free: bool = False):
        if free:
            return
        for i, c in enumerate(cs):
            fat[c] = cs[i + 1] if i + 1 < len(cs) else 0x0FFFFFFF

    def coff(c: int) -> int:
        return data_start + (c - 2) * SECTOR

    # ---- layout pass: directory clusters first (pre-order), then file clusters
    def walk(d: Node):
        taken: set[str] = set()
        d._short = {}
        count = 0 if d is root else 2
        for ch in d.children:
            s = _short_name(ch.name, taken)
            d._short[id(ch)] = s
            count += 1 if _short_ok(ch.name) else 1 + (len(ch.name) + 1 + 12) // 13
        needed = max(1, (count * 32 + SECTOR - 1) // SECTOR)
        d.dir_clusters = alloc(needed)
        d.cluster = d.dir_clusters[0]
        chain(d.dir_clusters)
        for ch in d.children:
            ch.parent = d
            if ch.is_dir:
                walk(ch)

    root.parent = None
    walk(root)
    assert root.cluster == 2

    def place_files(d: Node):
        for ch in d.children:
            if ch.is_dir:
                place_files(ch)
            else:
                need = (len(ch.data) + SECTOR - 1) // SECTOR
                cs = alloc(need) if need else []
                ch.cluster = cs[0] if cs else 0
                chain(cs, free=ch.deleted)  # deleted: FAT chain freed, bytes stay
                for i, c in enumerate(cs):
                    blob = ch.data[i * SECTOR:(i + 1) * SECTOR]
                    img[coff(c):coff(c) + len(blob)] = blob

    place_files(root)

    def write_dir(d: Node):
        buf = bytearray()
        if d is not root:
            buf += _entry(b".          ", 0x10, d.cluster, 0, d)
            buf += _entry(b"..         ", 0x10, d.parent.cluster if d.parent is not root else 0, 0, d.parent)
        for ch in d.children:
            short = d._short[id(ch)].encode("ascii")
            ents = [] if _short_ok(ch.name) else _lfn_entries(ch.name, short)
            ents.append(_entry(short, 0x10 if ch.is_dir else 0x20, ch.cluster, 0 if ch.is_dir else len(ch.data), ch))
            if ch.deleted:
                ents = [bytes([0xE5]) + e[1:] for e in ents]
            buf += b"".join(ents)
        for i, c in enumerate(d.dir_clusters):
            blob = bytes(buf[i * SECTOR:(i + 1) * SECTOR])
            img[coff(c):coff(c) + len(blob)] = blob
        for ch in d.children:
            if ch.is_dir:
                write_dir(ch)

    write_dir(root)

    boot = bytearray(SECTOR)
    boot[0:3] = b"\xeb\x58\x90"
    boot[3:11] = b"MSDOS5.0"
    struct.pack_into("<HBHBHHBHHHII", boot, 11, SECTOR, 1, RESERVED, 2, 0, 0, 0xF8, 0, 63, 255, 0, total_sectors)
    struct.pack_into("<I", boot, 36, spf)
    struct.pack_into("<HHI", boot, 40, 0, 0, 2)
    struct.pack_into("<HH", boot, 48, 1, 6)
    boot[64] = 0x80
    boot[66] = 0x29
    struct.pack_into("<I", boot, 67, serial)
    boot[71:82] = label.upper().ljust(11)[:11].encode("ascii")
    boot[82:90] = b"FAT32   "
    boot[510:512] = b"\x55\xaa"
    img[0:SECTOR] = boot
    img[6 * SECTOR:7 * SECTOR] = boot
    fsinfo = bytearray(SECTOR)
    struct.pack_into("<I", fsinfo, 0, 0x41615252)
    struct.pack_into("<I", fsinfo, 484, 0x61417272)
    struct.pack_into("<II", fsinfo, 488, clusters - nxt + 2, nxt)
    struct.pack_into("<I", fsinfo, 508, 0xAA550000)
    img[SECTOR:2 * SECTOR] = fsinfo
    img[7 * SECTOR:8 * SECTOR] = fsinfo
    fat_bytes = struct.pack("<" + "I" * len(fat), *fat).ljust(spf * SECTOR, b"\0")
    img[RESERVED * SECTOR:RESERVED * SECTOR + spf * SECTOR] = fat_bytes
    img[(RESERVED + spf) * SECTOR:(RESERVED + 2 * spf) * SECTOR] = fat_bytes
    return bytes(img)


def mkdirs(root: Node, path: str, when: datetime) -> Node:
    cur = root
    for part in [p for p in path.split("/") if p]:
        nxt = next((c for c in cur.children if c.is_dir and c.name == part), None)
        if nxt is None:
            nxt = Node(part, None, when, when, when)
            cur.children.append(nxt)
        cur = nxt
    return cur


def put(root: Node, path: str, data: bytes | str, created: str, modified: str | None = None,
        accessed: str | None = None, deleted: bool = False):
    if isinstance(data, str):
        data = data.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
    c = datetime.fromisoformat(created)
    m = datetime.fromisoformat(modified) if modified else c
    a = datetime.fromisoformat(accessed) if accessed else m
    folder, _, name = path.rpartition("/")
    mkdirs(root, folder, c).children.append(Node(name, data, c, m, a, deleted))


# --------------------------------------------------------------------------
# Document builders (valid DOCX / XLSX / PDF so the worker really parses them)
# --------------------------------------------------------------------------

def make_docx(title: str, paragraphs: list[str], author: str, when: str) -> bytes:
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(p)}</w:t></w:r></w:p>" for p in [title] + paragraphs)
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>',
        "word/document.xml": f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>',
        "docProps/core.xml": f'<?xml version="1.0" encoding="UTF-8"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"><dc:title>{escape(title)}</dc:title><dc:creator>{escape(author)}</dc:creator><dcterms:created>{when}Z</dcterms:created><dcterms:modified>{when}Z</dcterms:modified></cp:coreProperties>',
    }
    return _zip(files)


def make_xlsx(sheet_name: str, rows: list[list], author: str, when: str) -> bytes:
    shared: list[str] = []

    def sidx(s: str) -> int:
        if s not in shared:
            shared.append(s)
        return shared.index(s)

    rx = []
    for r, row in enumerate(rows, 1):
        cells = []
        for c, v in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="s"><v>{sidx(str(v))}</v></c>')
        rx.append(f'<row r="{r}">{"".join(cells)}</row>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="{escape(sheet_name)}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{"".join(rx)}</sheetData></worksheet>',
        "xl/sharedStrings.xml": '<?xml version="1.0" encoding="UTF-8"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' + "".join(f"<si><t>{escape(s)}</t></si>" for s in shared) + "</sst>",
    }
    return _zip(files)


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            info = zipfile.ZipInfo(name, (2026, 10, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, content)
    return buf.getvalue()


def make_pdf(title: str, lines: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1, pageCompression=0)
    c.setTitle(title)
    y = 800
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, y, title)
    c.setFont("Helvetica", 10.5)
    y -= 28
    for line in lines:
        if y < 60:
            c.showPage()
            c.setFont("Helvetica", 10.5)
            y = 800
        c.drawString(50, y, line)
        y -= 16
    c.save()
    return buf.getvalue()


def make_sqlite(builder) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.sqlite"
        con = sqlite3.connect(p)
        builder(con)
        con.commit()
        con.close()
        return p.read_bytes()


def eml(frm, to, subject, date, body, cc=None, msgid=None, attach_note=None) -> str:
    h = [f"From: {frm}", f"To: {to}"]
    if cc:
        h.append(f"Cc: {cc}")
    h += [f"Subject: {subject}", f"Date: {date}", f"Message-ID: <{msgid}>", "MIME-Version: 1.0",
          "Content-Type: text/plain; charset=utf-8"]
    if attach_note:
        body += f"\n\n[Attachment: {attach_note}]"
    return "\n".join(h) + "\n\n" + body + "\n"


# --------------------------------------------------------------------------
# The story
# --------------------------------------------------------------------------
# Kestrel Freight Solutions Pvt Ltd (Bengaluru). Senior Pricing Analyst Rohan Verma
# is recruited by competitor SwiftHaul Logistics (Meera Iyer). Before resigning he copies the
# confidential Q4 customer rate-card workbook to a USB stick, uploads it to an external
# file-drop site, e-mails it from a personal mailbox, then deletes traces.

ROHAN = "rohan.verma@kestrelfreight.example.test"
ROHAN_P = "rohan.v.personal@mailbox.example.test"
MEERA = "meera.iyer@swifthaul.example.test"
ANITA = "anita.rao@kestrelfreight.example.test"
KARTHIK = "karthik.nair@kestrelfreight.example.test"
R_PHONE = "+91-98765-43210"
M_PHONE = "+91-98765-43211"
USB_SER = "4C530001230814115423"
MAC = "3C:22:FB:7A:90:1D"


def laptop_root() -> Node:
    r = Node("", None, datetime(2026, 8, 1, 9), datetime(2026, 8, 1, 9), datetime(2026, 8, 1, 9))
    W = "Users/Rohan/Documents/Work"
    put(r, "SYNTHETIC_DEMO_DATA.txt",
        "This disk image is a SYNTHETIC teaching dataset (IDFA demo, fictional 'Kestrel Freight' case).\n"
        "All people, companies, numbers and events are invented. Not real evidence.\n", "2026-08-01T09:00:00")

    rows = [["Customer", "Lane", "Contract rate INR/km", "Volume (trips/month)", "Margin %", "Valid till"]]
    cust = [("Aster Pharma Ltd", "BLR-MAA", 41.5, 120, 18.2), ("Brightline Retail", "BLR-HYD", 38.0, 260, 15.9),
            ("Cobalt Auto Parts", "PNQ-BLR", 44.2, 85, 21.4), ("Dolphin Foods", "BLR-COK", 39.8, 140, 17.0),
            ("Evergreen Textiles", "CJB-BLR", 36.5, 95, 14.2), ("Falcon Electronics", "BLR-DEL", 52.9, 60, 24.8),
            ("Granite Builders", "HYD-BLR", 37.1, 75, 13.6), ("Helix Medical", "MAA-BLR", 43.3, 110, 20.1)]
    for n, lane, rate, vol, mg in cust:
        rows.append([n, lane, rate, vol, mg, "2027-03-31"])
    rows += [[], ["CONFIDENTIAL - Kestrel Freight Solutions internal pricing. Do not forward outside the company."],
             ["Prepared by", "Rohan Verma", "Approved by", "Anita Rao (HR/Commercial)"]]
    master = make_xlsx("Q4 Rate Cards", rows, "Rohan Verma", "2026-09-30T17:20:00")
    put(r, f"{W}/Q4_Pricing_Master.xlsx", master, "2026-09-30T17:20:00", "2026-10-12T18:02:00", "2026-10-14T22:44:10")
    put(r, f"{W}/Q4_Pricing_Master_COPY.xlsx", master, "2026-10-14T22:47:31", "2026-10-12T18:02:00",
        "2026-10-14T22:47:31", deleted=True)
    put(r, f"{W}/Customer_RateCards_Summary.docx", make_docx(
        "Customer Rate Cards - Summary for Q4 Review",
        ["Kestrel Freight Solutions Pvt Ltd - Commercial team. Internal and confidential.",
         "The Q4 pricing master (Q4_Pricing_Master.xlsx) lists contracted per-kilometre rates for eight key accounts.",
         "Highest-margin lane: BLR-DEL for Falcon Electronics at 24.8 percent. Lowest: Granite Builders on HYD-BLR at 13.6 percent.",
         "Renewal negotiations for Aster Pharma and Helix Medical open in November. Rates must not be shared outside Kestrel Freight.",
         "Owner: Rohan Verma, Senior Pricing Analyst. Reviewer: Anita Rao."],
        "Rohan Verma", "2026-10-02T11:05:00"), "2026-10-02T11:05:00", "2026-10-09T16:30:00")
    put(r, f"{W}/Resignation_Letter_DRAFT.docx", make_docx(
        "Resignation Letter (draft)",
        ["To: Anita Rao, Head of HR and Commercial, Kestrel Freight Solutions.",
         "I wish to resign from my position as Senior Pricing Analyst with effect from 15 November 2026, giving thirty days notice.",
         "I have accepted a position elsewhere and will complete a full handover of all pricing models before my last day.",
         "Regards, Rohan Verma"], "Rohan Verma", "2026-10-13T20:15:00"),
        "2026-10-13T20:15:00", "2026-10-13T20:41:00")
    put(r, "Users/Rohan/Documents/Offer/SwiftHaul_Offer_Letter.pdf", make_pdf(
        "SwiftHaul Logistics - Offer of Employment",
        ["Date: 9 October 2026", "To: Rohan Verma", "From: Meera Iyer, Head of Talent, SwiftHaul Logistics (meera.iyer@swifthaul.example.test)",
         "", "We are delighted to offer you the position of Head of Pricing Strategy, Bengaluru.",
         "Annual compensation: INR 38,50,000 plus a one-time joining incentive of INR 4,50,000.",
         "The joining incentive will be released against reference TX-SIGN-2201 on your first day.",
         "Proposed start date: 1 December 2026.", "",
         "As discussed, please bring your market rate benchmarks so that we can finalise your package",
         "and set our opening rates for the Bengaluru accounts. Please keep this confidential.",
         "", "Meera Iyer | +91-98765-43211"]), "2026-10-09T15:12:00", "2026-10-09T15:12:00", "2026-10-13T20:10:00")
    put(r, "Users/Rohan/Documents/Personal/Goa_Trip_Plan.docx", make_docx(
        "Goa trip - December", ["Flights Bengaluru to Goa on 26 December. Hotel near Baga beach, 4 nights.",
                                 "Carry sunscreen, swimwear, power bank. Dinner at the beach shack on the 27th."],
        "Rohan Verma", "2026-09-12T21:00:00"), "2026-09-12T21:00:00")
    put(r, "Users/Rohan/Documents/Personal/Monthly_Budget_Notes.txt",
        "Rent 28000\nGroceries 9500\nEMI laptop 3200\nGym 1800\nNote: need a hike, current CTC too low. SwiftHaul offering ~38.5L.\n",
        "2026-09-28T22:10:00", "2026-10-09T23:20:00")
    put(r, "Users/Rohan/Documents/Personal/Lunch_Menu_Week42.txt",
        "Mon: rajma chawal\nTue: veg biryani\nWed: paneer wrap\nThu: idli sambar\nFri: team lunch at Corner House\n",
        "2026-10-12T08:55:00")

    mail = "Users/Rohan/AppData/Local/Mail/Inbox"
    put(r, f"{mail}/Offer_discussion.eml", eml(
        f"Meera Iyer <{MEERA}>", f"Rohan Verma <{ROHAN_P}>", "Re: Head of Pricing Strategy - next steps",
        "Thu, 08 Oct 2026 19:32:10 +0530",
        "Hi Rohan,\n\nGreat speaking with you today. Our leadership is keen to have you join as Head of Pricing Strategy.\n"
        "Before we finalise the package, could you share your current benchmark rate cards for the Bengaluru lanes? "
        "Even the Q4 numbers would help us set opening prices.\nPlease use your personal mailbox, not the company one.\n\n"
        "Warm regards,\nMeera Iyer\nSwiftHaul Logistics\nM: +91-98765-43211", msgid="a1b2c3@swifthaul.example.test"),
        "2026-10-08T19:32:10")
    put(r, f"{mail}/Joining_incentive.eml", eml(
        f"Meera Iyer <{MEERA}>", f"Rohan Verma <{ROHAN_P}>", "Joining incentive and timeline",
        "Tue, 13 Oct 2026 21:05:44 +0530",
        "Rohan,\n\nThe joining incentive of INR 4,50,000 (ref TX-SIGN-2201) is approved by our CFO, subject to receipt of the "
        "rate-card benchmarks before you resign. Please send the workbook by Friday. Delete this thread after reading.\n\nMeera",
        msgid="d4e5f6@swifthaul.example.test"), "2026-10-13T21:05:44")
    put(r, f"{mail}/Security_awareness_reminder.eml", eml(
        f"IT Security <{KARTHIK}>", "All Staff <allstaff@kestrelfreight.example.test>",
        "Reminder: removable media and data handling policy", "Mon, 05 Oct 2026 10:00:00 +0530",
        "Dear colleagues,\n\nUSB storage devices are not permitted on company laptops without written approval from IT Security. "
        "Customer pricing data must never be copied to personal storage or sent to personal e-mail accounts. Violations are "
        "treated as gross misconduct.\n\nKarthik Nair\nIT Security, Kestrel Freight Solutions", msgid="sec-1005@kestrelfreight.example.test"),
        "2026-10-05T10:00:00")
    put(r, f"{mail}/Team_lunch_Friday.eml", eml(
        f"Anita Rao <{ANITA}>", "Commercial Team <commercial@kestrelfreight.example.test>", "Team lunch on Friday",
        "Wed, 07 Oct 2026 15:20:00 +0530", "Hi all, lunch at Corner House on Friday at 1pm. Please confirm.\nAnita",
        msgid="lunch-1007@kestrelfreight.example.test"), "2026-10-07T15:20:00")
    put(r, "Users/Rohan/Desktop/Fwd_Q4_pricing_to_Meera.eml", eml(
        f"Rohan Verma <{ROHAN_P}>", f"Meera Iyer <{MEERA}>", "Q4 benchmark rates (as discussed)",
        "Wed, 14 Oct 2026 23:12:05 +0530",
        "Meera,\n\nAttached are the Q4 customer rate cards from my current employer, including contract rates and margins for "
        "Aster Pharma, Falcon Electronics and Helix Medical. I copied them on a USB drive tonight and uploaded a backup to "
        "https://filedrop.example.test/u/kf-q4-4411 as well. Please confirm the joining incentive TX-SIGN-2201 once you have them.\n\nRohan",
        msgid="out-1014@mailbox.example.test", attach_note="Q4_Pricing_Master.xlsx (18 KB)"),
        "2026-10-14T23:12:05", deleted=True)

    def history(con):
        con.execute("CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER, last_visit_date TEXT)")
        for i, (u, t, n, d) in enumerate([
            ("https://swifthaul.example.test/careers/head-of-pricing", "SwiftHaul Careers - Head of Pricing Strategy", 4, "2026-10-06T21:40:12"),
            ("https://mailbox.example.test/inbox", "Personal Mailbox - Inbox", 31, "2026-10-14T23:10:50"),
            ("https://search.example.test/?q=how+to+copy+files+to+usb+without+it+noticing", "how to copy files to usb without it noticing", 1, "2026-10-14T22:31:07"),
            ("https://filedrop.example.test/upload", "FileDrop - anonymous file upload", 2, "2026-10-14T22:58:19"),
            ("https://filedrop.example.test/u/kf-q4-4411", "FileDrop - kf-q4-4411 uploaded", 1, "2026-10-14T23:01:40"),
            ("https://search.example.test/?q=recover+deleted+files+windows+permanently+delete", "permanently delete files windows shift delete", 1, "2026-10-14T23:20:44"),
            ("https://kestrelfreight.example.test/intranet/policies/data-handling", "Kestrel Intranet - Data handling policy", 1, "2026-10-05T10:12:31"),
            ("https://jobs.example.test/salary-benchmark/pricing-analyst-bengaluru", "Pricing analyst salary Bengaluru", 3, "2026-09-29T20:05:00")], 1):
            con.execute("INSERT INTO moz_places VALUES (?,?,?,?,?)", (i, u, t, n, d))

    put(r, "Users/Rohan/AppData/Local/Browser/History/places.sqlite", make_sqlite(history),
        "2026-08-01T09:30:00", "2026-10-14T23:20:44")

    put(r, "Windows/Logs/usb_device_history.txt",
        "[Device Install Log - exported by IT forensics collector]\n"
        "Host: KF-LT-0231   User: rverma   Asset tag: KF-LT-0231\n\n"
        "2026-10-14 22:41:03  USBSTOR device arrived: SanDisk Cruzer Blade USB Device\n"
        f"    Serial Number: {USB_SER}   Vendor: SanDisk  VID_0781 PID_5567  Drive: E:\n"
        "2026-10-14 22:41:09  Volume mounted: E:\\ label KINGSTON_8G  file system FAT32\n"
        "2026-10-14 23:04:55  USBSTOR device removed: SanDisk Cruzer Blade USB Device\n"
        "2026-09-02 12:10:44  USBSTOR device arrived: Logitech USB Receiver (keyboard/mouse) - approved peripheral\n"
        "2026-09-02 18:30:12  USBSTOR device removed: Logitech USB Receiver\n", "2026-10-15T00:10:00", "2026-10-15T00:10:00")
    put(r, "Windows/Logs/file_access_audit.log",
        "2026-10-12 18:02:14 user=rverma action=WRITE path=C:\\Users\\Rohan\\Documents\\Work\\Q4_Pricing_Master.xlsx result=OK\n"
        "2026-10-14 22:44:10 user=rverma action=READ path=C:\\Users\\Rohan\\Documents\\Work\\Q4_Pricing_Master.xlsx result=OK\n"
        "2026-10-14 22:45:02 user=rverma action=COPY src=C:\\Users\\Rohan\\Documents\\Work\\Q4_Pricing_Master.xlsx dst=E:\\Q4_Pricing_Master.xlsx result=OK\n"
        "2026-10-14 22:47:31 user=rverma action=CREATE path=C:\\Users\\Rohan\\Documents\\Work\\Q4_Pricing_Master_COPY.xlsx result=OK\n"
        "2026-10-14 23:08:20 user=rverma action=DELETE path=C:\\Users\\Rohan\\Documents\\Work\\Q4_Pricing_Master_COPY.xlsx result=OK\n"
        "2026-10-14 23:09:02 user=rverma action=DELETE path=C:\\Users\\Rohan\\Desktop\\Fwd_Q4_pricing_to_Meera.eml result=OK\n"
        "2026-10-09 11:30:00 user=anita action=READ path=\\\\fileserver\\commercial\\Q4_Pricing_Master.xlsx result=OK\n",
        "2026-10-15T00:10:00", "2026-10-15T00:10:00")
    put(r, "Windows/Logs/vpn_and_network.log",
        f"2026-10-14 22:50:21 host=KF-LT-0231 mac={MAC} src=192.0.2.14 dst=203.0.113.45:443 proto=TLS bytes_out=18944 sni=filedrop.example.test\n"
        f"2026-10-14 22:58:30 host=KF-LT-0231 mac={MAC} src=192.0.2.14 dst=203.0.113.45:443 proto=TLS bytes_out=19210 sni=filedrop.example.test\n"
        f"2026-10-14 23:10:50 host=KF-LT-0231 mac={MAC} src=192.0.2.14 dst=198.51.100.77:443 proto=TLS bytes_out=26112 sni=mailbox.example.test\n"
        f"2026-10-13 09:05:00 host=KF-LT-0231 mac={MAC} src=192.0.2.14 dst=192.0.2.1:443 proto=VPN session login user=rverma\n",
        "2026-10-15T00:10:00", "2026-10-15T00:10:00")
    put(r, "Windows/Logs/security_events.log",
        "2026-10-14 22:30:55 EventID=4624 logon user=rverma workstation=KF-LT-0231 logon_type=2\n"
        "2026-10-14 22:41:04 EventID=6416 external device recognised user=rverma device=USBSTOR serial=" + USB_SER + "\n"
        "2026-10-14 23:09:30 EventID=1102 audit log cleared by user=rverma\n"
        "2026-10-14 23:15:00 EventID=4634 logoff user=rverma\n", "2026-10-15T00:10:00", "2026-10-15T00:10:00")
    return r


def phone_root() -> Node:
    r = Node("", None, datetime(2026, 8, 1, 9), datetime(2026, 8, 1, 9), datetime(2026, 8, 1, 9))
    put(r, "SYNTHETIC_DEMO_DATA.txt",
        "SYNTHETIC teaching dataset (IDFA demo, fictional 'Kestrel Freight' case). Invented data, not real evidence.\n", "2026-08-01T09:00:00")

    def sms(con):
        con.execute("CREATE TABLE sms (id INTEGER PRIMARY KEY, address TEXT, date TEXT, type TEXT, body TEXT)")
        msgs = [
            (M_PHONE, "2026-10-09 15:20:11", "received", "Offer letter sent to your email Rohan. Please keep this between us. -Meera, SwiftHaul"),
            (M_PHONE, "2026-10-13 21:30:02", "received", "Joining bonus approved, ref TX-SIGN-2201. Need the Kestrel rate sheet before you resign."),
            (R_PHONE, "2026-10-13 21:41:50", "sent", "Will copy it on a pendrive tomorrow night when office is empty."),
            (M_PHONE, "2026-10-14 22:52:30", "received", "Are you done? Upload to the filedrop link and share the code."),
            (M_PHONE, "2026-10-14 23:13:15", "sent", "Done. Mailed from personal id and uploaded kf-q4-4411. Deleted everything from the office laptop."),
            (M_PHONE, "2026-10-14 23:14:02", "received", "Perfect. Delete this chat too. See you on 1 Dec."),
            ("+91-80-4000-0147", "2026-10-10 10:05:00", "received", "Your Kestrel Freight cab booking is confirmed for 11 Oct."),
            ("+91-98765-43299", "2026-10-11 18:00:00", "received", "Mom: Don't forget Dad's birthday dinner on Sunday!")]
        for i, m in enumerate(msgs, 1):
            con.execute("INSERT INTO sms VALUES (?,?,?,?,?)", (i,) + m)

    def calls(con):
        con.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY, number TEXT, date TEXT, duration_sec INTEGER, direction TEXT)")
        for i, c in enumerate([(M_PHONE, "2026-10-06 21:55:00", 1260, "outgoing"), (M_PHONE, "2026-10-08 19:10:40", 1840, "incoming"),
                               (M_PHONE, "2026-10-14 22:20:15", 322, "incoming"), (M_PHONE, "2026-10-14 23:02:00", 95, "outgoing"),
                               ("+91-98765-43299", "2026-10-11 17:40:00", 600, "incoming")], 1):
            con.execute("INSERT INTO calls VALUES (?,?,?,?,?)", (i,) + c)

    def browser(con):
        con.execute("CREATE TABLE history (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visited TEXT)")
        for i, h in enumerate([("https://filedrop.example.test/u/kf-q4-4411", "FileDrop - kf-q4-4411", "2026-10-14 23:00:55"),
                               ("https://swifthaul.example.test/careers/head-of-pricing", "SwiftHaul Careers", "2026-10-06 21:38:00")], 1):
            con.execute("INSERT INTO history VALUES (?,?,?,?)", (i,) + h)

    put(r, "sdcard/data/sms/mmssms.db", make_sqlite(sms), "2026-08-01T09:30:00", "2026-10-14T23:14:02")
    put(r, "sdcard/data/calls/calllog.db", make_sqlite(calls), "2026-08-01T09:30:00", "2026-10-14T23:02:00")
    put(r, "sdcard/browser/places.sqlite", make_sqlite(browser), "2026-08-01T09:30:00", "2026-10-14T23:00:55")
    put(r, "sdcard/Contacts/contacts.vcf",
        "BEGIN:VCARD\nVERSION:3.0\nFN:Meera Iyer\nORG:SwiftHaul Logistics\nTEL;TYPE=CELL:" + M_PHONE + "\nEMAIL:" + MEERA + "\nEND:VCARD\n"
        "BEGIN:VCARD\nVERSION:3.0\nFN:Anita Rao\nORG:Kestrel Freight Solutions\nTEL;TYPE=WORK:+91-80-4000-0110\nEMAIL:" + ANITA + "\nEND:VCARD\n"
        "BEGIN:VCARD\nVERSION:3.0\nFN:Mom\nTEL;TYPE=CELL:+91-98765-43299\nEND:VCARD\n", "2026-08-01T09:30:00", "2026-10-06T21:50:00")
    put(r, "sdcard/Notes/to_do.txt",
        "1. Copy Q4 sheet to pendrive (Wed night)\n2. Upload backup to filedrop, note code kf-q4-4411\n"
        "3. Resign on 15 Oct, last day 15 Nov\n4. Wipe office laptop traces - shift+delete, clear event log\n"
        "5. SwiftHaul start 1 Dec, bonus TX-SIGN-2201\n", "2026-10-12T22:30:00", "2026-10-14T21:55:00")
    put(r, "sdcard/Download/Kestrel_org_chart.pdf", make_pdf("Kestrel Freight - Commercial Org Chart", [
        "Head of HR and Commercial: Anita Rao", "Senior Pricing Analyst: Rohan Verma", "IT Security Lead: Karthik Nair",
        "Pricing team: 4 analysts. Confidential - internal use."]), "2026-09-20T10:00:00")
    put(r, "sdcard/Device/device_info.txt",
        "Model: Pixel-class demo handset\nOwner: Rohan Verma\nPhone number: " + R_PHONE + "\nIMEI: 356938035643809\n"
        "Wi-Fi MAC: " + MAC.replace("22", "2A") + "\n", "2026-08-01T09:30:00")
    return r


def write_segments(image: bytes, folder: Path, stem: str, seg_bytes: int) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"{stem}.[0-9][0-9][0-9]"):
        old.unlink()
    paths = []
    for i in range(0, len(image), seg_bytes):
        p = folder / f"{stem}.{i // seg_bytes + 1:03d}"
        p.write_bytes(image[i:i + seg_bytes])
        paths.append(p)
    return paths


def main():
    manifest = {}
    jobs = [
        ("Laptop", "KF-LT-0231", "KFLT0231", 64 * 2**20, 24 * 2**20, laptop_root(), 0x4B460231),
        ("Phone", "RV-PHONE", "RVPHONE", 40 * 2**20, 16 * 2**20, phone_root(), 0x52560099),
    ]
    for folder, stem, label, size, seg, root, serial in jobs:
        image = build_fat32(label, size, root, serial)
        paths = write_segments(image, OUT / folder, stem, seg)
        manifest[stem] = {
            "total_bytes": len(image),
            "sha256_full_image": hashlib.sha256(image).hexdigest(),
            "md5_full_image": hashlib.md5(image).hexdigest(),
            "segments": {p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths},
        }
        print(f"{stem}: {len(image):,} bytes in {len(paths)} segments -> {OUT / folder}")
    (OUT / "image_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("manifest written")


if __name__ == "__main__":
    main()
