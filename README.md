# revit-qa-mcp

An MCP server that checks a Revit model against accessibility rules and lets Claude propose fixes that **a person has to approve**.

[Português](README.pt-BR.md)

![Report: coverage per rule, a failing ramp, a door and an approval card](docs/img/demo.gif)

It covers four items of the Brazilian accessibility standard, NBR 9050:2020, plus general model QA (rooms, tags, revisions, overlaps, sheet numbers, Revit warnings). Every checked element ends in one of three states: **pass**, **fail** or **could not be verified**. Missing data in the model is never counted as approved.

> A review aid, not a compliance report. Check the standard before changing a project.

## Try it without Revit

```
git clone <this repository>
cd revit-qa-mcp
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
revit-qa-mcp demo
```

`demo` opens the report in the browser with fictional data. `revit-qa-mcp demo --save report.html` writes a single file instead.

## Rules

| Item | What it measures | Limit |
|---|---|---|
| 6.11.2.2 | Free space beside the door handle | 0.60 m on the opening side, 0.30 m on the other |
| 6.11.2.4 | Door leaf width | 0.80 m, 20 mm tolerance |
| 4.3.4 | Largest circle that fits in the room | Ø 1.50 m |
| 6.6.2.1 | Slope of each ramp segment, by rise | 8.33% up to 0.80 m, 6.25% up to 1.00 m, 5% up to 1.50 m |

Each rule is a `Rule` record in [`nbr9050.py`](src/revit_qa_mcp/nbr9050.py): standard, item, what it measures, limit, message and a measuring function. The engine in [`normcheck.py`](src/revit_qa_mcp/normcheck.py) knows nothing about any specific rule, so a new one does not touch the rest of the code. Limits live in [`example_rules.json`](src/revit_qa_mcp/data/example_rules.json).

Not covered in 6.6.2: ramp width, landings, handrails, the maximum number of segments, curved ramps, and the exceptions for renovations.

## How it works

```mermaid
flowchart LR
    C[Claude] <-->|MCP, stdio| S[revit-qa-mcp]
    S <-->|HTTP on localhost, token| R[Revit + pyRevit]
    S --> P[Report in the browser]
    U([Person]) -->|Apply / Cancel| P
    U -->|Apply / Cancel| C
```

- Revit only exports a read-only JSON snapshot. All analysis runs outside Revit, in pure functions, which is why the tests need no Revit.
- **Claude can only propose.** Changing a script, running it on the model or marking a drawing creates a proposal. It is applied when a person clicks **Aplicar** on the card. The tool behind that button is declared as visible only to the card, not to the model; that separation depends on the MCP client honouring it.
- A proposal stores a hash of its content. If the content changed after it was proposed, it is not applied.
- Scripts can be tested first in a dry run that is rolled back.
- The local report server binds to `127.0.0.1`, checks Host and Origin, accepts JSON only and requires a per-session token.

## What has been tested

| Part | Status |
|---|---|
| Rules, engine, proposals, report, demo | Automated tests, including clicks in a real browser |
| Talking to Revit | Automated tests against a fake Revit |
| Door and room reading, selecting elements, marks on sheets | Used in Revit 2025 |
| **Ramp reading from the model** (`_collect_ramps`) | **Not run in Revit yet** |
| Writing project information | Not run in Revit yet |

```
pytest
```

## Connect to Claude Desktop

Settings → Developer → Edit Config:

```json
{
  "mcpServers": {
    "revit-qa-mcp": {
      "command": "C:\\path\\to\\revit-qa-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-m", "revit_qa_mcp"],
      "env": { "REVIT_QA_BRIDGE": "mock" }
    }
  }
}
```

For a real model:

1. Add the `revit_side` folder to pyRevit's custom extension directories, so it finds `RevitQA.extension`.
2. pyRevit → Settings → Routes → enable, then Reload.
3. `http://localhost:48884/revit_qa/status` must answer JSON.
4. Set `REVIT_QA_BRIDGE` to `http://localhost:48884/revit_qa`.

| Variable | Use |
|---|---|
| `REVIT_QA_BRIDGE` | `mock` or the address above |
| `REVIT_QA_RULES` | Your own copy of `example_rules.json` |
| `REVIT_QA_LIBRARY` | Folder with your pyRevit scripts (`verified/`, `drafts/`, `reference/`) |
| `REVIT_QA_BUTTONS` | Where approved scripts are published as pyRevit buttons |

## Known limits

- Door directions depend on the family. Check one known door first and adjust `DOOR_LATCH_SIGN` / `DOOR_SWING_SIGN` in `rqa_snapshot.py` if needed.
- Furniture and linked models are not considered in the door and turning checks.
- Ramps modelled as floors are not read.
- The interface is in Portuguese.

## About

Built by an architect who writes Revit tools, starting from a hackathon project. The code was written with Claude. The text and figures of the standard belong to ABNT and are not included.
