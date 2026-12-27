# Changelog

## 0.2.2 (2026-12-27)

- Public DemoSat sandbox mode (PR #14). Set `VERIREQ_SANDBOX=1` to start with a fresh temporary database seeded only with the built-in DemoSat project. The page shows a sandbox banner, and outbound model and Jira connectors are refused while the sandbox is on. Default local mode is unchanged.
- The web UI uses self-hosted Funnel Display (weight 600) for headings and Host Grotesk (weight 400) for body text (PR #15). Font files and their licences ship in the package and the Docker image. The page does not load fonts from Google Fonts.
- The DemoSat screenshots in the README are refreshed with the new typography.
- The sandbox banner separates its metadata with commas instead of middle dots.

## 0.2.1 (2026-12-27)

- Product site links now use https://verireq.intelligent-design.us (PR #12). Package metadata, Docker labels, README, ROADMAP, and NOTICE point at that host.
- Tag and manual release workflow: push the image to `ghcr.io/intelligent-design-llc/verireq` (`latest`, `vX.Y.Z`, `X.Y`, `sha-...`), attach the wheel and sdist to the GitHub Release, and publish to PyPI with Trusted Publishing. GHCR and GitHub Release assets run as separate jobs from PyPI.
- README lists one-command installs (`docker run`, `pip install verireq`, and the `v0.2.1` git tag) and shows DemoSat workbench screenshots.
- The web UI uses self-hosted Funnel Display for headings and Host Grotesk for body text. Font files ship in the package and the Docker image.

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
