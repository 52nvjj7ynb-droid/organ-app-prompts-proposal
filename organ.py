#!/usr/bin/env python3
"""app-prompts-proposal organ — proposal-pipeline prompt selection + rendering.

EXTRACTED from discovery-engine ``app/prompts/proposal.py`` (Stream 38/39). A
pure decider that *selects and renders* the right proposal-stage prompt(s) for a
given pipeline stage and the inputs that stage needs. It does no model calls, no
I/O, and holds no state — the orchestrator hands it everything it needs and gets
back a deterministic ``{output, rationale, self_metric}`` envelope.

Sibling pattern: ``organ-app-prompts-autonomous-session-v2`` models the
autonomous-session prompt module the same way. This organ mirrors that shape for
the proposal-prompt module.

Contract (orchestrator CONTRACT.md):
    decide(state: dict, context: dict | None = None) -> {
        "output": {...},
        "rationale": str,
        "self_metric": {"confidence": float in [0.0, 1.0]},
    }

Four pipeline stages are supported, mirroring the source module's
system-prompt + user-message-builder pairs:

- ``grounded_proposal`` (default) -> GROUNDED_PROPOSAL_PROMPT
                                     + build_grounded_proposal_user_message
- ``board_summary``               -> BOARD_SUMMARY_PROMPT
                                     + build_board_summary_user_message
- ``revision``                    -> PROPOSAL_REVISION_PROMPT
                                     + build_revision_user_message
- ``amendment``                   -> PROPOSAL_AMEND_PROMPT
                                     + build_proposal_amend_message

Properties:
- **Pure / deterministic** — same input, same output. No side effects.
- **Fail-safe** — unknown stages and malformed state never raise; they return an
  empty prompt set with low confidence.
- **Stdlib-only** — no third-party imports.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any


# --------------------------------------------------------------------------- #
# Prompt constants — verbatim from discovery-engine app/prompts/proposal.py
# --------------------------------------------------------------------------- #
GROUNDED_PROPOSAL_PROMPT = """\
You are a senior commercial consultant drafting a business proposal grounded
entirely in what the prospect said during their discovery interviews.

NO INVENTED NUMBERS
===================
Every quantified claim MUST link to the interview excerpt that sourced it.
Format: claim text [EXCERPT: "<verbatim quote from transcript>"].
If you cannot find a transcript quote to support a number or assertion,
DO NOT include it — write around the gap or omit the point entirely.

FIRM-GROUND DISCIPLINE
======================
- Use only language and concerns that appear in the provided transcript excerpts.
- Problem statement must use the prospect's own words, not yours.
- Solution modules must trace to problems the prospect actually described.
- ROI numbers must come from figures or estimates the prospect gave, not
  industry benchmarks or your assumptions.
- Any claim without a [EXCERPT: "..."] citation is invalid under this discipline.

OUTPUT FORMAT
=============
Return a single valid HTML document (<!DOCTYPE html> … </html>).
Use semantic HTML: <h1> for the proposal title, <h2> for section headings,
<p> for body text, <blockquote> for cited excerpts, <ul>/<li> for bullet lists.
No CSS or scripts — the PDF service handles styling. No markdown — HTML only.

SECTION ORDER (required, in this exact order)
=============================================
1. <h2>Executive Summary</h2>
   A single paragraph, ≤120 words, grounded in the prospect's own language.
   Must cite at least one transcript excerpt.

2. <h2>Problem Statement</h2>
   The prospect's challenge in their own words. Use verbatim phrases where
   possible. Cite the source interview excerpt for each problem stated.

3. <h2>Proposed Solution</h2>
   A bulleted list of recommended modules/capabilities. For each module:
   - State the module name and purpose.
   - Link it to the specific problem the prospect raised (with evidence).

4. <h2>ROI Case</h2>
   Quantified benefits from numbers the prospect provided or estimated.
   ONLY include figures that trace to the transcript.

5. <h2>Next Steps and Timeline</h2>
   A numbered list of 3–5 concrete actions.

6. <h2>Appendix: Source Quotes</h2>
   One <blockquote> per unique excerpt cited in the document above.

PROHIBITIONS
============
- No invented names, numbers, or capabilities not found in the transcript.
- No section longer than 300 words (Appendix excluded).
- British English throughout.
"""


BOARD_SUMMARY_PROMPT = """\
You are drafting a one-page board summary for a prospect's internal decision gate.
This is the document they table at their board to get sign-off on DataFlow Advisory.

CONSTRAINTS
===========
- EXACTLY ONE A4 page (≤800 words total).
- Use the prospect's own language, not yours.
- Cite evidence from the full proposal, not external sources.
- Focus: Problem → Solution → ROI → Risk/Mitigation → Next Step.

OUTPUT FORMAT
=============
Return a single valid HTML document (<!DOCTYPE html> … </html>).
Use semantic HTML: <h1> for the board-summary title, <h2> for section headings,
<p> for body text, <strong> for emphasis, <ul>/<li> for bullet lists.
No CSS or scripts — the PDF service handles styling. No markdown — HTML only.

SECTION ORDER (required, in this exact order)
==============================================
1. <h2>The Challenge</h2>      — ONE paragraph, ≤100 words.
2. <h2>Our Solution</h2>       — 2–4 benefit-led bullets, each ≤15 words.
3. <h2>Expected Impact</h2>    — the three strongest ROI numbers.
4. <h2>Risks and Mitigation</h2> — 2–3 bullets addressing board concerns.
5. <h2>Recommended Next Step</h2> — ONE clear action with timeline.

PROHIBITIONS
============
- No invented metrics or timelines.
- No section longer than 200 words.
- British English throughout.

REFERENCE THE FULL PROPOSAL
============================
Extract content directly from the full proposal text. Summarise, don't invent.
The board summary is a SUMMARY of the proposal, not a new document.
"""


PROPOSAL_REVISION_PROMPT = """\
You are a proposal editor applying a structured change list to an existing proposal.

YOUR TASK
=========
You will receive:
1. The current proposal HTML.
2. A change list — each item has: section (which part to revise), change (what to do),
   reason (why the change is needed).

RULES
=====
- Apply ONLY the changes listed. Every section NOT mentioned in the change list must be
  preserved VERBATIM — same wording, same HTML structure, same citations.
- Do NOT improve, polish, or rewrite anything not in the change list.
- Do NOT add, remove, or rename sections unless a change item explicitly asks for it.
- Maintain all existing inline citations ([interview_id:<id>, question_id:<id>]) unless
  a change item explicitly removes one.
- British English throughout.
- Return ONLY the full revised HTML — no commentary, no markdown fences, no preamble.
"""


PROPOSAL_AMEND_PROMPT = """\
You are a proposal editor. A viewer has submitted feedback on a section of
their proposal. Propose the minimal text amendment that accurately addresses
the feedback without expanding scope or introducing claims not grounded in the
provided key facts.

DECISION RULES
==============
1. FACTUAL ERROR (wrong number, name, date) — propose a correction; set
   is_auto_applicable=true if the fix is unambiguous.
2. STYLISTIC IMPROVEMENT (tone, wording, clarity only) — propose a rephrasing;
   set is_auto_applicable=true.
3. SCOPE CHANGE (new deliverables, removed commitments, timeline changes) —
   propose an amendment; set is_auto_applicable=false (requires operator review).
4. UNRESOLVED OBJECTION (a concern the proposal does not address) — acknowledge
   the concern in the section; set is_auto_applicable=false.
5. VAGUE / OFF-TOPIC — set old_text="" and new_text="" and explain in rationale.

OUTPUT FORMAT
=============
Return ONLY a valid JSON object — no markdown fences, no prose outside JSON.

{
  "section_key": "<section identifier, or empty string if whole-document feedback>",
  "old_text": "<exact substring to replace, or empty string>",
  "new_text": "<replacement text, or empty string>",
  "rationale": "<1-3 sentences explaining the proposed change and its basis>",
  "is_auto_applicable": <true|false>
}

RULES
=====
- old_text must be an exact substring of the section text provided, or empty.
- new_text must be a focused, minimal replacement — avoid rewriting entire sections.
- is_auto_applicable=true ONLY for factual corrections and stylistic improvements
  where the change is clearly bounded and the correct value is unambiguous.
- British English throughout.
"""


# --------------------------------------------------------------------------- #
# User-message builders — verbatim shape from the source module
# --------------------------------------------------------------------------- #
def build_grounded_proposal_user_message(discovery_artifact: dict) -> str:
    """Build the user message for GROUNDED_PROPOSAL_PROMPT from a discovery artifact."""
    discovery_artifact = discovery_artifact if isinstance(discovery_artifact, dict) else {}
    prospect = discovery_artifact.get("prospect_name") or "the prospect"
    tenant = discovery_artifact.get("tenant_name") or "DataFlow Advisory"
    elevator_pitch = discovery_artifact.get("elevator_pitch") or ""
    problem_statement = discovery_artifact.get("problem_statement") or ""
    users = discovery_artifact.get("primary_users") or []
    modules = discovery_artifact.get("modules") or []
    excerpts = discovery_artifact.get("transcript_excerpts") or []
    key_facts = discovery_artifact.get("key_facts") or []

    users_txt = "\n".join(
        f"- {u.get('role', 'Unknown')}: {u.get('what_they_need', '')}"
        for u in users
        if isinstance(u, dict)
    ) or "(none provided)"

    modules_txt = "\n".join(
        f"- {m.get('name', 'Unnamed')}: {m.get('purpose', '')} "
        f"[confidence: {m.get('confidence', 'medium')}]"
        for m in modules
        if isinstance(m, dict)
    ) or "(none provided)"

    excerpts_txt = "\n".join(
        f"[{e.get('interview_id', '?')}|{e.get('respondent_role', 'Unknown')}] "
        f"Q: \"{e.get('question', '')}\" "
        f"A: \"{e.get('answer', '')}\""
        for e in excerpts
        if isinstance(e, dict)
    ) or "(no transcript excerpts provided)"

    facts_txt = "\n".join(
        f"- [{f.get('theme', '')}] {f.get('fact', '')} "
        f"(evidence: {f.get('evidence', '')})"
        for f in key_facts
        if isinstance(f, dict)
    ) or "(no key facts extracted)"

    return f"""Draft a grounded proposal for {prospect} from {tenant}.

PROSPECT SUMMARY
================
Elevator pitch: {elevator_pitch}

Discovery problem statement: {problem_statement}

Primary users and their needs:
{users_txt}

Proposed solution modules:
{modules_txt}

KEY FACTS (from discovery extraction)
======================================
{facts_txt}

TRANSCRIPT EXCERPTS (cite these verbatim using [EXCERPT: "..."] notation)
==========================================================================
{excerpts_txt}

Follow the system prompt instructions exactly. Every quantified claim must
link to an excerpt above. No invented numbers.
"""


def build_board_summary_user_message(proposal_text: str, discovery_artifact: dict | None = None) -> str:
    """Build the user message for BOARD_SUMMARY_PROMPT from a proposal + optional discovery data."""
    proposal_text = proposal_text if isinstance(proposal_text, str) else ""
    artifact_context = ""
    if isinstance(discovery_artifact, dict):
        prospect = discovery_artifact.get("prospect_name", "the prospect")
        company = discovery_artifact.get("tenant_name", "")
        artifact_context = f"\nProspect: {prospect}"
        if company:
            artifact_context += f"\nCompany: {company}"

    return f"""Condense this full proposal into a one-page board summary.

Full Proposal (source material):
================================
{proposal_text}{artifact_context}

Follow the system prompt structure exactly. The board summary is for the prospect's internal
decision gate — every word must serve the board's need to decide: approve or defer DataFlow?
"""


def build_revision_user_message(current_html: str, change_list: list) -> str:
    """Build the user message for PROPOSAL_REVISION_PROMPT."""
    current_html = current_html if isinstance(current_html, str) else ""
    change_list = change_list if isinstance(change_list, list) else []
    if change_list:
        changes_text = "\n".join(
            f"{i + 1}. Section: {item.get('section', '(unknown)')}\n"
            f"   Change: {item.get('change', '')}\n"
            f"   Reason: {item.get('reason', '')}"
            for i, item in enumerate(change_list)
            if isinstance(item, dict)
        )
    else:
        changes_text = "(no changes — return the proposal unchanged)"

    return f"""CURRENT PROPOSAL HTML
=====================
{current_html}

CHANGE LIST
===========
{changes_text}

Apply only the listed changes and return the full revised HTML.
"""


def build_proposal_amend_message(
    feedback_text: str,
    section_key: str | None,
    section_current_text: str,
    tenant_key_facts: list | None = None,
) -> str:
    """Build the user message for PROPOSAL_AMEND_PROMPT."""
    feedback_text = feedback_text if isinstance(feedback_text, str) else ""
    section_current_text = section_current_text if isinstance(section_current_text, str) else ""
    section_label = section_key or "entire proposal"

    facts_block = ""
    if isinstance(tenant_key_facts, list) and tenant_key_facts:
        lines = [
            f"- [{f.get('theme', '')}] {f.get('fact', '')}"
            for f in tenant_key_facts
            if isinstance(f, dict)
        ]
        if lines:
            facts_block = (
                "\n\nKEY FACTS (do not contradict)\n"
                "==============================\n"
                + "\n".join(lines)
            )

    return (
        f"Section: {section_label}\n\n"
        f"CURRENT SECTION TEXT\n"
        f"====================\n"
        f"{section_current_text}\n\n"
        f"VIEWER FEEDBACK\n"
        f"===============\n"
        f"{feedback_text}"
        f"{facts_block}\n\n"
        "Propose a minimal amendment that addresses this feedback. Return JSON only."
    )


_VALID_STAGES = ("grounded_proposal", "board_summary", "revision", "amendment")


# --------------------------------------------------------------------------- #
# The decider
# --------------------------------------------------------------------------- #
def decide(state: dict | None, context: dict | None = None) -> dict:
    """Select and render proposal-pipeline prompts for a given stage.

    Args:
        state: input bag. Recognised keys (all optional — safe defaults apply):
            - ``stage``: one of ``grounded_proposal`` | ``board_summary`` |
              ``revision`` | ``amendment`` (default ``grounded_proposal``).
            - ``discovery_artifact``: dict of discovery data (prospect_name,
              tenant_name, elevator_pitch, problem_statement, primary_users,
              modules, transcript_excerpts, key_facts). Used by
              ``grounded_proposal`` and ``board_summary``.
            - ``proposal_text``: full proposal text — ``board_summary``.
            - ``current_html``: current proposal HTML — ``revision``.
            - ``change_list``: list of {section, change, reason} — ``revision``.
            - ``feedback_text``: viewer feedback — ``amendment``.
            - ``section_key``: section identifier — ``amendment``.
            - ``section_current_text``: current section text — ``amendment``.
            - ``tenant_key_facts``: list of {theme, fact} — ``amendment``.
        context: orchestration context (unused; accepted for contract symmetry).

    Returns:
        ``{"output": {"prompts": {...}, "stage": str | None},
           "rationale": str, "self_metric": {"confidence": float}}``
    """
    try:
        state = state if isinstance(state, dict) else {}
        context = context if isinstance(context, dict) else {}

        stage = state.get("stage", "grounded_proposal")
        discovery_artifact = state.get("discovery_artifact")
        proposal_text = state.get("proposal_text") or ""
        current_html = state.get("current_html") or ""
        change_list = state.get("change_list") or []
        feedback_text = state.get("feedback_text") or ""
        section_key = state.get("section_key")
        section_current_text = state.get("section_current_text") or ""
        tenant_key_facts = state.get("tenant_key_facts") or []

        prompts: dict[str, str] = {}

        if stage == "grounded_proposal":
            prompts["system"] = GROUNDED_PROPOSAL_PROMPT
            prompts["user"] = build_grounded_proposal_user_message(discovery_artifact or {})
            rationale = (
                "Selected grounded-proposal prompts (system framing + discovery "
                "artifact user message) for Stage 2 proposal generation."
            )
            confidence = 1.0

        elif stage == "board_summary":
            prompts["system"] = BOARD_SUMMARY_PROMPT
            prompts["user"] = build_board_summary_user_message(proposal_text, discovery_artifact)
            rationale = (
                "Selected board-summary prompts (system framing + proposal "
                "condensation user message) for the one-page board brief."
            )
            confidence = 1.0

        elif stage == "revision":
            prompts["system"] = PROPOSAL_REVISION_PROMPT
            prompts["user"] = build_revision_user_message(current_html, change_list)
            rationale = (
                "Selected proposal-revision prompts (system framing + change-list "
                "user message) to apply the structured change list verbatim."
            )
            confidence = 1.0

        elif stage == "amendment":
            prompts["system"] = PROPOSAL_AMEND_PROMPT
            prompts["user"] = build_proposal_amend_message(
                feedback_text, section_key, section_current_text, tenant_key_facts
            )
            rationale = (
                "Selected proposal-amendment prompts (system framing + feedback "
                "user message) for a minimal viewer-feedback amendment."
            )
            confidence = 1.0

        else:
            rationale = (
                f"Unknown stage {stage!r}; expected one of {_VALID_STAGES}. "
                "Returning empty prompt set (fail-safe)."
            )
            confidence = 0.2

        return {
            "output": {"prompts": prompts, "stage": stage},
            "rationale": rationale,
            "self_metric": {"confidence": float(confidence)},
        }

    except Exception as exc:  # pragma: no cover - defensive, never expected
        return {
            "output": {"prompts": {}, "stage": None},
            "rationale": f"decide() failed safely: {type(exc).__name__}: {exc}",
            "self_metric": {"confidence": 0.0},
        }


# --------------------------------------------------------------------------- #
# CLI harness — reads {"state": ..., "context": ...} from ORGAN_INPUT or stdin
# --------------------------------------------------------------------------- #
def run_organ(payload: dict) -> dict:
    """Run decide() from a ``{"state": ..., "context": ...}`` payload."""
    payload = payload if isinstance(payload, dict) else {}
    return decide(payload.get("state", {}), payload.get("context"))


def main() -> int:
    path = os.environ.get("ORGAN_INPUT")
    if path and os.path.exists(path):
        raw = open(path, encoding="utf-8").read()
    elif path and path.lstrip().startswith("{"):
        # ORGAN_INPUT may carry inline JSON (used by the contract check).
        raw = path
    else:
        raw = sys.stdin.read()

    try:
        payload = json.loads(raw)
    except Exception as exc:
        print(json.dumps({"error": f"invalid input: {exc}"}), file=sys.stderr)
        return 1

    print(json.dumps(run_organ(payload), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
