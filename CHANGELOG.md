# Changelog

## Unreleased

- Verify can hold a procedure on each requirement: id, level, environment, prerequisites, ordered steps, pass criteria, evidence entries, and a Blocked status with a reason. The short evidence field is unchanged. Check and save keep those fields, and any other field on the row.
- The workbook has a Procedures sheet that imports back. ReqIF writes the procedure as plain-text attributes and keeps other plain-text attributes. Xray JSON exports one step per procedure step. A JSON file of procedures can be imported onto the open project.
- Profiles carry a starter procedure for each verification method.

## 0.2.0

- Import package is `verireq`. Use `python -m verireq`. If you imported the previous package name, switch those imports to `verireq`.
