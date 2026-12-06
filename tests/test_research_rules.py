"""The research rules: thresholds stated once, the findings lessons parsed, and the endpoint."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kestrel.api.app import create_app
from kestrel.validation import rules

REPO = Path(__file__).resolve().parents[1]

FINDINGS = """# Findings

## What the evidence says

1. **Trend limits losses.** It cut drawdowns
   by half, but holding less does too.
2. **Patterns failed.** None beat its control.

3. **A long title that wraps
   onto a second line (a study).** Its text
   wraps too.

## Every hypothesis

1. **Not a lesson.** Outside the section.
"""


def test_the_scorecard_states_its_thresholds_from_the_constants() -> None:
    rules_text = " ".join(t.rule for t in rules.SCORECARD)
    assert len(rules.SCORECARD) == 9  # test 9, random entry, added 2026-11-15
    assert "95%" in rules_text
    assert "50%" in rules_text
    assert "30 trades" in rules_text
    assert "2x" in rules_text
    assert str(rules.MAX_COINS) in rules.ACCOUNT


def test_lessons_join_wrapped_lines_and_stop_at_the_next_section() -> None:
    found = rules.lessons(FINDINGS)
    assert [x.title for x in found] == [
        "Trend limits losses.",
        "Patterns failed.",
        "A long title that wraps onto a second line (a study).",
    ]
    assert found[0].text == "It cut drawdowns by half, but holding less does too."
    assert found[2].text == "Its text wraps too."
    with pytest.raises(ValueError, match="no bold title"):
        rules.lessons("## What the evidence says\n\n1. Plain text, no title.\n")
    with pytest.raises(ValueError, match="What the evidence says"):
        rules.lessons("# Findings\n")


def test_the_repos_findings_parse() -> None:
    found = rules.lessons((REPO / "research" / "findings.md").read_text())
    assert len(found) >= 21
    assert all(len(x.text) < 3000 for x in found)  # no lesson swallowed the next


def test_the_endpoint(tmp_path: Path) -> None:
    research = tmp_path / "research"
    research.mkdir()
    client = TestClient(create_app(tmp_path, static_dir=None, research_dir=research))
    body = client.get("/api/rules").json()
    assert body["reviewed"] == "2026-11-14"
    assert [t["name"] for t in body["scorecard"]][:2] == ["Edge", "Luck"]
    assert body["lessons"] == []  # no findings file yet
    (research / "findings.md").write_text(FINDINGS)
    assert client.get("/api/rules").json()["lessons"][1]["title"] == "Patterns failed."
    (research / "findings.md").write_text("# Findings\n")
    assert client.get("/api/rules").status_code == 503


def test_the_research_summary_is_served_from_docs(tmp_path: Path) -> None:
    research = tmp_path / "research"
    research.mkdir()
    client = TestClient(create_app(tmp_path, static_dir=None, research_dir=research))
    assert client.get("/api/summary").status_code == 404  # none written yet
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "research-summary.md").write_text("# Summary\n\nNothing passes.\n")
    assert client.get("/api/summary").json() == {"markdown": "# Summary\n\nNothing passes.\n"}


def test_the_repos_summary_exists() -> None:
    assert (REPO / "docs" / "research-summary.md").read_text().startswith("# ")


def test_the_entry_bar_states_the_revival_rule_and_findings_hold_the_family_record() -> None:
    revival = [line for line in rules.ENTRY_BAR if "rejected family" in line]
    assert len(revival) == 1
    assert "failure mode" in revival[0]
    assert "one revival per failure mode" in revival[0]
    assert not any("Not a variant of a rejected family" in line for line in rules.ENTRY_BAR)
    findings = (REPO / "research" / "findings.md").read_text()
    assert "## Rejected families" in findings
    assert "Rejected families" in (REPO / "docs" / "rules.md").read_text()


def test_the_entry_bar_asks_for_a_published_backtest_to_be_reproduced_first() -> None:
    line = next(x for x in rules.ENTRY_BAR if "backtest on data we hold" in x)
    assert "reproduce its headline number" in line
    assert "after it was published" in line
    assert "count as trials" in line
    assert "Published backtests" in (REPO / "docs" / "rules.md").read_text()
