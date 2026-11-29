# Synthetic investigation walkthrough — draft

This is a fictional training case. Do not use real case data for the
demonstration. The steps below describe the intended workflow; the complete
desktop walkthrough has not yet been verified.

1. Double-click `START_IDFA.bat` in the repository root. Sign in using the
   administrator account configured on this computer; no default password is
   supplied.
2. Create a new synthetic case or reopen your existing synthetic case.
3. In Evidence, register `docs/demo/synthetic_investigation_note.txt`. Keep
   the source file unchanged. Review the recorded integrity and processing
   status, then examine and index the evidence using the available workflow.
4. In Artifacts & Search, search for `silver lantern rendezvous`. Select the
   actual result and use **Open original copy** where supported. This action
   extracts a temporary copy and requires an appropriate local viewer.
5. In AI Analysis, ask: **“What phrase, person, date and location are recorded
   in the note?”** Select a citation and use the inspection button to compare
   it with the source. The note says Maya Chen recorded “silver lantern
   rendezvous” on 2026-04-18 and names Riverside Library, Portland, Oregon.
   Its coordinates are explicitly labelled illustrative city-centre values,
   not the library's location. A generated answer must be grounded in the
   indexed evidence; do not present an unsupported answer as fact.
6. Use **Save as Draft Finding**, then open Findings, select the draft and
   review it. If local AI is unavailable, use **New Finding** instead, write
   a manual finding and link the relevant artifact; its origin is
   investigator-authored.
7. In Reports, generate a PDF including the reviewed finding and its evidence
   reference. Select the report and use Open; if a PDF viewer is unavailable,
   the warning shows the generated file location. The report's actual contents
   and this entire route still await your first desktop run.
8. Optionally open **Entities & Timeline → Coordinates**, choose **Scan case
   text for coordinates**, and select the result to inspect the source path
   and text offsets. This is an offline coordinate inspector, not a map.

Current limitations: local AI needs a running configured model; search and
extraction need the relevant local services. Source opening and PDF opening
depend on a local viewer; the extracted passage remains available in IDFA if
the external source viewer is unavailable. Automatic service shutdown is currently unavailable
because process ownership is not yet established safely; `STOP_IDFA.bat`
reports this rather than stopping uncertain processes.
