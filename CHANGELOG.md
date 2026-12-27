# Changelog

## 0.2.0 (2026-12-27)

- Verify can hold a procedure on each requirement: id, level, environment, prerequisites, ordered steps, pass criteria, evidence entries, and a Blocked status with a reason. The short evidence field is unchanged. Check and save keep those fields.
- The workbook has a Procedures sheet that imports back. Re-importing a VeriReq workbook reads the Requirements sheet and the Procedures sheet only, so Summary, Findings, and the other report sheets do not become extra rows.
- ReqIF writes the procedure as plain-text attributes and keeps other plain-text attributes. Xray JSON exports one step per procedure step. JUnit XML writes a Blocked requirement as `<skipped>` with the blocked reason, so a runner does not count it as passed.
- A JSON file of procedures can be imported or exported. `POST /api/procedures/import` applies matching rows and returns unmatched requirement ids plus warnings. The Verify page shows those ids.
- Suggested or imported evidence ids stay on the evidence entry. The short evidence field stays empty until a real evidence reference is recorded, so an unrun procedure stays open.
- Procedure import and project save refresh the closure summary immediately. Legacy nested `procedure` objects are flattened onto the first-class fields and then removed.
- Suggested evidence ids use `EV-<procedure>-<requirement>-<YYYYMMDD>`. Hyphens in the procedure id and the requirement id are kept, so `VP-04` becomes `EV-VP-04-SYS-010-20261204`.
- Profiles carry a starter procedure for each verification method.
- Import package is `verireq`. Use `python -m verireq`. If you imported the previous package name, switch those imports to `verireq`.
- `pip install .` ships the web UI, DemoSat data, standards profiles, and the reuse library, so a clean install can start with `python -m verireq`.
- pypdf is pinned to 7.4.2, which includes the fix for CVE-2026-150312.
