# organ-app-prompts-proposal

A **pure organ** that selects and renders the right proposal-pipeline prompts for
DataFlow Advisory's proposal generation / revision / amendment flow.

**Extracted** from `discovery-engine/app/prompts/proposal.py` (Stream 38/39),
following the same shape as the sibling
`organ-app-prompts-autonomous-session-v2` (which models the autonomous-session
prompt module as a `decide()` organ). The prompt text is kept verbatim; the
harness adds JSON samples, a contract checker, and a CI workflow.

## What it does

Given a pipeline `stage` and the inputs that stage needs, the organ returns the
appropriate `system` + `user` prompts:

- **`grounded_proposal`** (default) — Stage 2 proposal generation. Renders
  `GROUNDED_PROPOSAL_PROMPT` (system) + a discovery-artifact user message.
- **`board_summary`** — one-page board brief. Renders `BOARD_SUMMARY_PROMPT`
  (system) + a proposal-condensation user message.
- **`revision`** — apply a structured change list. Renders
  `PROPOSAL_REVISION_PROMPT` (system) + a change-list user message.
- **`amendment`** — minimal viewer-feedback amendment. Renders
  `PROPOSAL_AMEND_PROMPT` (system) + a feedback user message.

## Interface (orchestrator CONTRACT.md)

```python
def decide(state: dict, context: dict | None = None) -> dict:
    """
    state keys (all optional — safe defaults apply):
        - stage:                grounded_proposal | board_summary | revision | amendment
                                (default grounded_proposal)
        - discovery_artifact:   dict — grounded_proposal, board_summary
        - proposal_text:        str  — board_summary
        - current_html:         str  — revision
        - change_list:          list — revision
        - feedback_text:        str  — amendment
        - section_key:          str  — amendment
        - section_current_text: str  — amendment
        - tenant_key_facts:     list — amendment

    Returns:
        {
          "output": {"prompts": {...}, "stage": str | None},
          "rationale": str,
          "self_metric": {"confidence": float in [0.0, 1.0]},
        }
    """
```

## Key properties

- **Pure / deterministic** — same input, same output; no I/O, no model calls.
- **Fail-safe** — unknown stages and malformed state never raise; they return an
  empty prompt set with low confidence. A defensive `except` makes even a bug
  fail to `confidence: 0.0` rather than crash.
- **Stdlib-only** — no third-party imports.

## Samples

`samples/*.json` carry `{"state": ..., "context": ...}` payloads, one per stage.

```bash
ORGAN_INPUT=samples/revision.json python3 organ.py | python3 -m json.tool
cat samples/board_summary.json | python3 organ.py
```

## Testing

```bash
python3 check_contract.py          # contract shape on every sample + empty state
python -m pip install pytest && python -m pytest -q
```

CI (`.github/workflows/conformance.yml`) runs both on every push/PR.
