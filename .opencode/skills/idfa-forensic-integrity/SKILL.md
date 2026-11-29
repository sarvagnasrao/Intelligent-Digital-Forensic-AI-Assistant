---
name: IDFA forensic integrity
description: Use for evidence registration, hashing, segmented or split images, examination, extraction, and chain of custody. Traces the read-only source through the managed copy or derived artifact and verifies against an independent expected value.
---

## Procedure
1. Trace the source path: original evidence is read-only; managed/reference copy and derived artifacts are distinct; never write to the source.
2. Check hash computation and comparison, segment order/completeness, and provenance/custody rows for every item.
3. Verify with a synthetic fixture and an independently computed expected value (outside the app's own helper).
4. Include one interruption, missing-segment or modified-file case; confirm explicit partial results and no silent skip.
5. Use synthetic evidence only. Never touch a real case or original evidence.

## Entry points
`app/evidence/service.py` (`register_evidence`, `verify_integrity`, `bulk_register`), `app/examination/`, `app/artifacts/service.py`, `app/ui/pages/evidence_page.py`, `tests/test_evidence_copy_integrity_isolated.py`, `tests/test_bulk_intake.py`.

## Cheapest verification
```powershell
$env:QT_QPA_PLATFORM='offscreen'
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m pytest -p no:cacheprovider -q tests/test_evidence_copy_integrity_isolated.py
# Independent check on a synthetic fixture:
certutil -hashfile <synthetic.bin> SHA256
```

## Stay unloaded when
The symptom is a UI click that does not fire — use `idfa-desktop-qa`.
