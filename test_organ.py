#!/usr/bin/env python3
"""Tests for the app-prompts-proposal organ. Vanilla pytest, stdlib only."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from organ import (
    decide,
    run_organ,
    build_grounded_proposal_user_message,
    build_board_summary_user_message,
    build_revision_user_message,
    build_proposal_amend_message,
    GROUNDED_PROPOSAL_PROMPT,
    BOARD_SUMMARY_PROMPT,
    PROPOSAL_REVISION_PROMPT,
    PROPOSAL_AMEND_PROMPT,
    _VALID_STAGES,
)

HERE = Path(__file__).parent


# --------------------------------------------------------------------------- #
# Contract shape
# --------------------------------------------------------------------------- #
def _assert_envelope(r):
    assert isinstance(r, dict)
    assert set(r.keys()) >= {"output", "rationale", "self_metric"}
    assert isinstance(r["output"], dict)
    assert isinstance(r["rationale"], str) and r["rationale"]
    assert isinstance(r["self_metric"], dict)
    c = r["self_metric"]["confidence"]
    assert isinstance(c, float)
    assert 0.0 <= c <= 1.0


def test_contract_shape_on_every_branch():
    for st in (*_VALID_STAGES, "garbage"):
        _assert_envelope(decide({"stage": st}))


def test_empty_state_defaults_to_grounded_proposal():
    r = decide({})
    _assert_envelope(r)
    assert r["output"]["stage"] == "grounded_proposal"
    assert "system" in r["output"]["prompts"]
    assert "user" in r["output"]["prompts"]
    assert r["self_metric"]["confidence"] == 1.0


def test_none_state_is_safe():
    r = decide(None)
    _assert_envelope(r)
    assert r["output"]["stage"] == "grounded_proposal"


# --------------------------------------------------------------------------- #
# Output port invariant — prompts + stage on EVERY branch
# --------------------------------------------------------------------------- #
def test_output_keys_are_exactly_prompts_and_stage():
    for st in (*_VALID_STAGES, "__nope__"):
        out = decide({"stage": st})["output"]
        assert set(out.keys()) == {"prompts", "stage"}


def test_fail_safe_stage_low_confidence():
    r = decide({"stage": "__nope__"})
    assert r["output"]["prompts"] == {}
    assert r["self_metric"]["confidence"] == pytest.approx(0.2)


# --------------------------------------------------------------------------- #
# Per-stage prompt selection
# --------------------------------------------------------------------------- #
def test_grounded_proposal_uses_grounded_system_prompt():
    r = decide({"stage": "grounded_proposal", "discovery_artifact": {"prospect_name": "AV Dawson"}})
    assert r["output"]["prompts"]["system"] == GROUNDED_PROPOSAL_PROMPT
    assert "AV Dawson" in r["output"]["prompts"]["user"]


def test_board_summary_uses_board_system_prompt():
    r = decide({"stage": "board_summary", "proposal_text": "<h1>P</h1>"})
    assert r["output"]["prompts"]["system"] == BOARD_SUMMARY_PROMPT
    assert "<h1>P</h1>" in r["output"]["prompts"]["user"]


def test_revision_uses_revision_system_prompt():
    r = decide({
        "stage": "revision",
        "current_html": "<p>old</p>",
        "change_list": [{"section": "ROI", "change": "quantify", "reason": "board"}],
    })
    assert r["output"]["prompts"]["system"] == PROPOSAL_REVISION_PROMPT
    assert "quantify" in r["output"]["prompts"]["user"]


def test_amendment_uses_amend_system_prompt():
    r = decide({
        "stage": "amendment",
        "feedback_text": "wrong number",
        "section_key": "roi_case",
        "section_current_text": "four hours",
    })
    assert r["output"]["prompts"]["system"] == PROPOSAL_AMEND_PROMPT
    assert "wrong number" in r["output"]["prompts"]["user"]
    assert "roi_case" in r["output"]["prompts"]["user"]


# --------------------------------------------------------------------------- #
# Builders are pure + degrade gracefully
# --------------------------------------------------------------------------- #
def test_grounded_builder_handles_empty_artifact():
    msg = build_grounded_proposal_user_message({})
    assert "the prospect" in msg
    assert "(no transcript excerpts provided)" in msg


def test_board_builder_handles_no_artifact():
    msg = build_board_summary_user_message("PROPOSAL BODY", None)
    assert "PROPOSAL BODY" in msg


def test_revision_builder_handles_empty_change_list():
    msg = build_revision_user_message("<p>x</p>", [])
    assert "no changes" in msg


def test_amend_builder_handles_whole_document():
    msg = build_proposal_amend_message("feedback", None, "text", None)
    assert "entire proposal" in msg


# --------------------------------------------------------------------------- #
# Samples round-trip through the CLI harness
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sample", sorted((HERE / "samples").glob("*.json")))
def test_samples_conform(sample):
    payload = json.loads(sample.read_text(encoding="utf-8"))
    _assert_envelope(run_organ(payload))


def test_cli_harness_runs():
    sample = HERE / "samples" / "revision.json"
    result = subprocess.run(
        [sys.executable, "organ.py"],
        cwd=HERE,
        env={"ORGAN_INPUT": str(sample), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["output"]["stage"] == "revision"


# --------------------------------------------------------------------------- #
# Ports contract — invoke check_ports.py as the conformance job does
# --------------------------------------------------------------------------- #
def test_check_ports_passes():
    result = subprocess.run(
        [sys.executable, "check_ports.py"],
        cwd=HERE,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
