# Kestrel Freight: a complete insider-leak case (synthetic)

**Entirely fictional. Not real evidence.** People, companies, numbers and events are invented;
e-mail domains are the reserved `example.test` space and IPs are TEST-NET. Everything is built by
a deterministic script, so the bytes are identical on every machine.

The case is two **split raw disk images** (`.001`, `.002`, `.003`), the format an acquisition tool
produces for a large disk. IDFA joins the segments automatically: select any one of them.

| Item | Segments | Size | Full-image SHA-256 |
|---|---|---|---|
| Laptop KF-LT-0231 | `evidence/Laptop/KF-LT-0231.001 .002 .003` | 64 MB | `b93d1034cc64c90c9ed29328e399439562c787e4636035f8bb65cb786a0a7452` |
| Phone RV-PHONE | `evidence/Phone/RV-PHONE.001 .002 .003` | 40 MB | `910ad8342475d758f11a99d525c2b99a22b12072300812c0e804d51b05752d28` |

Contents are realistic: folders, long file names, `.docx`, `.xlsx`, `.pdf` and `.eml` files, browser
history and SMS SQLite databases, USB / file-access / network / event logs, contacts, and
**deleted files** (recovered as metadata only), mixed with decoys (Goa trip, budget, lunch menu).
`evidence/image_manifest.json` lists every segment's hash.

## Quick start (about 3 minutes, no clicking)

1. Install and start the services once: `SETUP_IDFA.bat`, then `START_IDFA.bat -NoGui`
   (the worker must be running; Ollama is only needed for Ask AI and `--index`).
2. Load the case into your IDFA database (asks for your IDFA password; the GUI should be closed):

```powershell
.venv\Scripts\python.exe scripts\prepare_kestrel_demo.py --create --username admin
```

   Add `--index` to build the semantic index too (needs Ollama with `all-minilm`, and Qdrant).
   `--case-id` creates a second copy; `--check` only verifies the bundled segments.
3. Start IDFA (`START_IDFA.bat`) and open **KFS-2026-014**. It already contains both items
   registered and integrity-verified, a Deep examination of each, entities / relationships /
   timeline, and a verified finding **F001**. Nothing is hidden: every step is the same service the
   GUI calls.

Prefer to do it by hand, as an investigator would? Use the click path below on a new case.

## The story (answer key)

Rohan Verma, senior pricing analyst at Kestrel Freight, is recruited by competitor SwiftHaul (Meera Iyer).
On **14 Oct 2026**:
- 22:41 USB stick (SanDisk, serial 4C530001230814115423) plugged in, E:
- 22:45 `Q4_Pricing_Master.xlsx` copied to E:
- 22:47 `Q4_Pricing_Master_COPY.xlsx` created, **deleted 23:08** (recovered as metadata only)
- 22:50 and 22:58 uploads to `filedrop.example.test` (203.0.113.45), code `kf-q4-4411`
- 23:09 draft e-mail to Meera **deleted**; Security event log **cleared**
- Incentive reference **TX-SIGN-2201** (INR 4,50,000) appears in the offer PDF, an e-mail and the phone notes.
- Phone: SMS with Meera (+91-98765-43211), call log, contacts, notes "wipe office laptop traces".
- Decoys: Goa trip, budget, lunch menu, team lunch e-mail, org chart.

## Click path (about 8 minutes, tested end to end)

1. **New Case**: `KFS-2026-014`, priority high (use another id if the loader already made it).
2. **Evidence > Register Evidence**: browse to `KF-LT-0231.001` (any segment works), paste the
   SHA-256. Show: "Raw disk image", 3 segments, "SHA256 reference MATCH". Repeat for the phone.
3. **Verify integrity** on each (SHA256 PASS, MD5 PASS). Required before examining.
4. **Examine > Choose examination**: Full Examination, **Deep (full pass)** preset (needed to read
   the SQLite databases: browser history and SMS). Run for both.
5. **Files**: search `filedrop`, `TX-SIGN-2201`, `kf-q4-4411`, `Q4_Pricing_Master`. Point out hits on
   both devices, highlighting, and the deleted copy ("Deleted entry, metadata only").
6. **Add to finding** on the deleted copy and `file_access_audit.log`.
7. **Files > Semantic indexing > Index for Semantic Search**, then **Ask AI** and set the mode to
   **Search evidence** (not Auto). Ask: "What happened to the Q4 pricing workbook on 14 October
   2026?" About 3 minutes on CPU; show the cited sources and the "AI-generated, unverified" label.
8. **Board**: relationship map (Meera's phone number appears in 5 files across both devices); full
   map: Entities, Relationships, Timeline.
9. **Findings**: edit description / conclusion, Mark under review, Mark verified ("Chain of proof").
10. **Report > Generate Report**: an 18-page court-oriented PDF with hashes, custody events, audit log, limitations.

## Rebuild or verify the images

```powershell
.venv\Scripts\python.exe tests\demo_case\kestrel_case\build_case.py
.venv\Scripts\python.exe scripts\prepare_kestrel_demo.py --check
.venv\Scripts\python.exe -m pytest tests\test_kestrel_case.py -q
```

## Known quirks to avoid or explain on stage

- **Ask AI "Auto" mode** can still treat a vague question as general chat, with no evidence. **Search evidence** never does.
- Default (Balanced) examination does **not** read SQLite files; use **Deep**.
- Local phi3:mini answers are slow (about 3 min) and can blend details; that is why every claim is marked unverified.
  Pre-run the question before the demo so the answer is cached in the chat.
- Message-ID fragments (e.g. `a1b2c3@swifthaul.example.test`) show up as e-mail entities (noise in the graph).
- A folder named `History` is classified as a browser-history artifact.
- Deleted files are recovered as metadata only (no content), by design.
