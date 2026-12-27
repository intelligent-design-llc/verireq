# VeriReq

[![CI](https://github.com/intelligent-design-llc/verireq/actions/workflows/ci.yml/badge.svg)](https://github.com/intelligent-design-llc/verireq/actions/workflows/ci.yml) [![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

**Engineering Intelligence.** Intelligence behind every requirement.

A product of Intelligent Design LLC. Product site: [verireq.intelligent-design.us](https://verireq.intelligent-design.us).

VeriReq is a browser-based workbench for space-project requirements. Verification is the center of the product: each requirement is drafted to a method from the selected standards profile, then tracked until status and evidence close it. Quality checks, trace links, and a review dashboard sit beside that.

The product name, taglines, and module names live in [`verireq/brand.py`](verireq/brand.py). Source: [github.com/intelligent-design-llc/verireq](https://github.com/intelligent-design-llc/verireq).

> **Status:** v0.2.2. Expect false positives. The product name may still change after a trademark check. This is a research workbench, not a certified verification system.

## Export control and data handling

The checker runs fully on the machine you start. With the model pass left unconfigured, the local embedding model left unconfigured, and the Jira connector left unconfigured, requirement text is not sent to a model provider or to Jira. Saved projects stay in a local SQLite file on that machine. That is the mode to use when the text is ITAR/EAR-controlled or otherwise export-controlled: nothing in the rule engine, the verification draft, the spreadsheet, the ReqIF file, the Xray file, or the project database calls out. The embedding model, when you turn it on, runs locally. It downloads only if you set `VERIREQ_EMBEDDINGS_DOWNLOAD` or build the image with `--build-arg VERIREQ_EMBEDDINGS=1`.

Confirm both connectors are off before you load controlled data:

- Do not set `LLM_BASE_URL` or `LLM_MODEL`.
- Do not set `JIRA_BASE_URL`, `JIRA_API_TOKEN`, or `JIRA_PROJECT_KEY`.
- The banner in the web UI says the model pass is off, and Verify says the Jira connector is off.
- `GET /api/config` reports `llm.enabled: false` and `jira.enabled: false`.

Xray and ReqIF interchange are files you download or upload. They do not contact Jira, Xray, DOORS, or Polarion. If you turn the model pass or the Jira connector on, requirement text is sent to the endpoint you configured. Do that only when the endpoint is allowed to receive the data.

## Modules

| Module | What it does |
|---|---|
| Spec | Author, edit, and import requirements. CSV, Excel, DOCX, PDF (text layer), and ReqIF. Reuse suggestions come from the local library in [`verireq/library/examples.csv`](verireq/library/examples.csv). |
| Analyze | Shared quality rules plus near-duplicate and contradiction checks. The rule wording follows the selected profile. A model rewrite is optional and off by default. |
| Trace | Parent and dependency links, a trace matrix, orphan and broken-link findings, and a dependency graph. |
| Verify | The primary module. Profile methods, a verification procedure (steps, level, environment, evidence entries), a step runner, status, and closure. A requirement closes only when status is Passed or Waived and an evidence reference is recorded. Blocked is its own state and needs a reason. Workbook, ReqIF, Xray JSON, JUnit XML, and procedures JSON export from here. |
| Insight | Quality and closure metrics, prefix hotspots, and two-reviewer priority with a disagreement flag for a named review such as SRR or PDR. |

## Standards profiles

Profiles are YAML under [`verireq/profiles/`](verireq/profiles/). The shared checks stay in code. Terminology, verification methods, review names, identifier conventions, document types, and extra rules are data. Add a profile by dropping in a file and restarting; the API and the profile picker both read the directory.

| Profile | Id | Role |
|---|---|---|
| NASA systems engineering | `nasa` | **Default.** shall / should / will, TAID methods, SRR / MDR / PDR / CDR. Paraphrases public NASA practice. |
| DoD / Space Force (MIL-STD style) | `dod` | shall / should / may / will, Inspection / Analysis / Demonstration / Test, paragraph or prefixed ids. |
| CCSDS space-link and operations | `ccsds` | Flags telemetry, telecommand, packet, space-link, ground-segment, or mission-operations statements that do not name a CCSDS recommendation. |
| ISO space systems | `iso` | ISO/IEC modal practice. Flags debris, disposal, or passivation statements that do not cite ISO 24113. |
| ECSS technical requirements | `ecss` | The previous behaviour: Test, Analysis, Review of design, Inspection. |

References in each file are a document number and title only. Rule text is original. No standard text is included. NASA handbook material is public domain and is still paraphrased.

`POST /api/analyze` accepts a form field or JSON field `profile` (omit it for `nasa`). The JSON result, the web UI, and the workbook name the profile that was used. Fields on a requirement that the checker does not own, including its procedure, are returned unchanged.

### Verification procedures

Each requirement can carry a procedure:

- `procedure_id`, `verification_level`, `environment`, `prerequisites`, `pass_criteria`, `blocked_reason`
- `steps`: `{number, action, expected_result, actual_result, status, note}`. Step status is Not run, Pass, Fail, Blocked, or N/A.
- `evidence_entries`: `{evidence_id, description, link, date}`. `link` may be a URL or a file path. The existing `evidence` string, capped at 500 characters, still decides closure together with Passed or Waived.

A suggested evidence id is `EV-<procedure>-<requirement>-<YYYYMMDD>`. Letters, digits, and hyphens in the procedure id and the requirement id are kept, so `VP-04` and `SYS-010` become `EV-VP-04-SYS-010-20261204`. Other characters become a hyphen. The compact form `EV-VP04-...` is not used.

The suggested id belongs on the evidence entry. Importing a procedure, or clicking **Use suggested id**, does not fill the short `evidence` field. That field stays empty until a report or record is actually recorded. Closure still needs Passed or Waived plus that short field.

`POST /api/procedures/import` merges a set onto requirement rows, or onto a saved project when `project_id` is set. Matching rows are updated. Unknown `applies_to` or `requirement_id` values are returned in `unmatched` and `warnings`. The closure summary is refreshed on that import and on the next save. A nested legacy `procedure` object is copied onto the first-class fields and then removed.

```json
{
  "requirements": [{"id": "SYS-010", "text": "The bus shall provide 28 V."}],
  "procedures": [{
    "procedure_id": "VP-04",
    "applies_to": ["SYS-010"],
    "verification_level": "System",
    "environment": "Bench",
    "prerequisites": "The supply is connected.",
    "pass_criteria": "Every step is Pass or N/A.",
    "steps": [{"number": 1, "action": "Measure the bus.", "expected_result": "28 V within 0.5 V.", "actual_result": "", "status": "Not run", "note": ""}],
    "evidence_entries": [{"evidence_id": "EV-VP-04-SYS-010-20261204", "description": "Bus log", "link": "", "date": "2026-12-04"}]
  }]
}
```

Profiles include a `procedure_templates` map keyed by method name. In Verify, **Use profile template** copies that starter onto the selected requirement.

## Integrations

These are interchange paths, not certified connections. **Jira, Xray, IBM DOORS, DOORS Next, and Siemens Polarion are trademarks of their owners. VeriReq is not affiliated with, endorsed by, or sponsored by those owners.**

| Path | How it works | Default |
|---|---|---|
| ReqIF 1.1 | Import and export a requirements file with parent and depends-on relations. This is the interchange format tools such as DOORS, DOORS Next, and Polarion can exchange. | Local file. No account. |
| Jira | Cloud (REST v3, email and API token) or Server/Data Center (REST v2, bearer token). Push creates or updates issues and can link parent and depends-on. Pull reads status in batches. | **Off** until `JIRA_BASE_URL`, `JIRA_API_TOKEN`, and `JIRA_PROJECT_KEY` are set. See [docs/jira-setup.md](docs/jira-setup.md). |
| Xray | Export a JSON execution document (Manual `testInfo`, Cloud status names) and a JUnit file using the property names in Xray's JUnit extension (`test_key`, `requirements`). A Blocked requirement is a skipped JUnit case whose message starts with `Blocked:` and the blocked reason. Import either shape, or the Server/DC status names `PASS` / `FAIL`, to update verification status. | Local file. No Xray account and no network call. |

There is no live Xray subscription in this build, and no claim that a vendor has certified any mapping.

### Planned, not shipped

A direct IBM DOORS / DOORS Next connector and MBSE links (Dassault Cameo / MagicDraw, Eclipse Capella, and a generic SysML v2 API) are roadmap items only. This build does not talk to those products. The ReqIF file is the interchange path you can use with them today. See [ROADMAP.md](ROADMAP.md) and the plan in [docs/connectors-plan.md](docs/connectors-plan.md). Cameo, MagicDraw, Capella, DOORS, and SysML names belong to their owners.

## Install

Requires Python 3.11 or later for a local install. Docker does not need a local Python.

**Docker** (published image):

```bash
docker run -p 8000:8000 ghcr.io/intelligent-design-llc/verireq:latest
```

**PyPI** (v0.2.2 release):

```bash
pip install verireq
python -m verireq
```

**Git tag** or a source checkout:

```bash
pip install git+https://github.com/intelligent-design-llc/verireq.git@v0.2.2
python -m verireq
```

```bash
git clone https://github.com/intelligent-design-llc/verireq.git
cd verireq
./run.sh                      # creates .venv on first run, then serves http://127.0.0.1:8000
```

Manual source alternative:

```bash
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/python -m verireq
```

Open http://127.0.0.1:8000 and choose **Load demo project**. That loads DemoSat, a fictional small-satellite set stored in the app, and opens Verify. A click-by-click script is in [DEMO.md](DEMO.md). No model endpoint and no Jira configuration are required.

![Spec, with the DemoSat requirements table](docs/images/requirements.png)

![Analyze, with DemoSat quality findings and the mass contradiction](docs/images/analyze.png)

![Trace, with the DemoSat dependency graph](docs/images/trace.png)

![Verify, with the DemoSat power-bus procedure](docs/images/verify.png)

Other synthetic sets live in [`samples/`](samples/).

### Docker details

Keep saved projects across container restarts, and bind the port to localhost:

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v verireq-data:/data ghcr.io/intelligent-design-llc/verireq:latest
```

Build the same image from this tree:

```bash
docker build -t verireq .
docker run --rm -p 127.0.0.1:8000:8000 -v verireq-data:/data verireq
```

Saved projects are written to `VERIREQ_DATA_DIR` (inside the image that path is `/data`). The volume keeps them across container restarts. Outside Docker the default directory is `.verireq` in the working directory.

The app has **no authentication**. Keep it bound to localhost, or put it behind an authenticating reverse proxy if you expose it on a network.

## Model pass (optional)

Without these variables the app is rule-based only and nothing leaves the machine.

| Variable | Example | Notes |
|---|---|---|
| `LLM_BASE_URL` | `http://localhost:11434/v1` | Any OpenAI-compatible Chat Completions base URL |
| `LLM_API_KEY` | `...` | Optional for local servers |
| `LLM_MODEL` | `llama3.1:70b` | Model name as the endpoint expects it |

If a call fails, the rule-based result is kept. Only requirements with quality findings are sent, and only after you confirm in the UI.

### Local embeddings (optional)

Near-duplicates normally use shared wording. Set `VERIREQ_EMBEDDINGS=1` to also compare meaning with `all-MiniLM-L6-v2`, a small sentence-transformers model of about 100 MB. Install it with `pip install -e ".[semantic]"`. The weights are fetched only when `VERIREQ_EMBEDDINGS_DOWNLOAD=1`, or when the image is built with `--build-arg VERIREQ_EMBEDDINGS=1`. After that, comparison stays on this machine. If the library or the weights are missing, the wording check is used and the page says semantic comparison is off.

The model card declares Apache-2.0. Its training mix includes MS MARCO, whose own terms are non-commercial research. See [NOTICE](NOTICE). Contradiction checks still use the rule cues: shall / shall not, numeric bounds (with unit conversion such as g and kg), and mismatched units.

## Rule catalogue

Shared checks, with modal wording taken from the selected profile:

| ID | Check | Severity |
|---|---|---|
| RQ-01 | Missing binding verb | High |
| RQ-02 | Multiple binding verbs in one statement | High |
| RQ-03 | Vague or subjective term | High (Low for mild terms) |
| RQ-04 | Open item: TBD / TBC / TBS | High |
| RQ-05 | Escape clause | High |
| RQ-06 | Unverifiable absolute | High |
| RQ-07 | Weak or mixed modal verb | Medium |
| RQ-08 | Missing subject / passive voice without an agent | High / Low |
| RQ-09 | "and/or" or an ambiguous slash | High / Low |
| RQ-10 | Number without a unit | Medium |
| RQ-11 | Open-ended list | Medium |
| RQ-12 | Negative requirement | Low |
| RQ-13 | Statement too long | Low |
| RQ-14 | Ambiguous pronoun | Low |
| RQ-15 | Design solution stated as a requirement | Low |
| DOC-01 | Duplicate requirement ID | High |
| DOC-02 | Duplicate requirement text | Medium |
| DOC-03 | Missing requirement ID | Medium |
| DOC-04 | Identifier outside the profile convention | Low |
| CON-01 | Near-duplicate statement | Medium |
| CON-02 | Contradictory bounds | High |
| CON-03 | Contradictory obligation | High |
| CON-04 | Inconsistent units on two similar statements | Medium |
| TRACE-01 | Broken parent link | High |
| TRACE-02 | Broken dependency | High |
| TRACE-03 | Orphan requirement (only when the set uses links) | Medium |

Profile-only checks: `STD-DOD-01`, `STD-CCSDS-01`, `STD-ISO-01`. Descriptions are in the profile files.

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

```
verireq/                 Python package. brand.py is the product-name source.
verireq/profiles/        standards profiles and verification cue sets
verireq/library/         local reuse examples
tests/                   pytest
samples/                 synthetic requirement sets
```

## Limitations

- Heuristic and English-only. Expect false positives and missed contradictions.
- PDFs need a text layer. ReqIF reads and writes string, XHTML, enumeration, integer, real, boolean, and date attributes, plus reviewer ballots. It does not cover every vendor extension. Markup is kept only for a small set of text tags; script is dropped.
- Re-importing a VeriReq workbook reads the Requirements sheet and attaches the Procedures sheet. Other sheets in that workbook are report views, not extra requirements.
- Jira prefers the issue type `Requirement`, then Story, then Task, unless `JIRA_ISSUE_TYPE` names a type the project actually has. Status pull maps common Jira status names; it is not a workflow sync. See [docs/jira-setup.md](docs/jira-setup.md).
- Xray `requirementKeys` in the export are requirement ids from this tool until you link them to Jira issue keys.
- No accounts. Projects you save are stored in local SQLite (`VERIREQ_DATA_DIR`, or `.verireq` by default). The browser also holds the working set until you save.
- Profiles are not a certification of compliance to the named standard.

## Roadmap

See [ROADMAP.md](ROADMAP.md).

## License

Apache License 2.0, © 2026 Intelligent Design LLC. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
