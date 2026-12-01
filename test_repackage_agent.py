"""Offline tests for repackage_agent.py. Run: python -m pytest test_repackage_agent.py"""
import json
from types import SimpleNamespace

import repackage_agent as ra

URL = "https://webflow.com/customers/arkose-labs"


def test_voice_check_catches_house_style():
    issues = ra.voice_check("This is not just fast — it is robust; truly!")
    text = " ".join(issues)
    assert "Em dash" in text and "robust" in text and "Semicolon" in text
    assert "Exclamation" in text and "Antithesis" in text


def test_percentage_needs_count():
    assert any("Percentage" in i for i in ra.voice_check("Traffic rose 40%. [AR-09]"))
    assert not any("Percentage" in i for i in ra.voice_check("Traffic rose in 4 of 10 weeks (40%). [AR-09]"))


def test_uncited_number_is_flagged():
    assert any("without a fact ID" in i for i in ra.voice_check("Page creation took 15 minutes."))
    assert not any("without a fact ID" in i for i in ra.voice_check("Page creation took 15 minutes. [AR-07]"))


def test_channel_limits():
    assert any("Subject" in i for i in ra.channel_check("email", "No subject here " + URL, URL))
    long_hook = "x" * 150 + "\n" + "y " * 400 + URL
    assert any("Hook" in i for i in ra.channel_check("linkedin", long_hook, URL))
    social = "1. one [AR-01]\n2. two [AR-07]"
    assert any("three" in i for i in ra.channel_check("social", social, URL))


def test_mock_run_finishes_and_gate_holds(tmp_path):
    args = SimpleNamespace(facts=str(ra.Path(ra.__file__).parent / "content" / "arkose_facts.csv"),
                           voice=str(ra.Path(ra.__file__).parent / "content" / "voice.md"),
                           story_url=URL, out=str(tmp_path), writer_model="w", checker_model="c", max_turns=40)
    agent = ra.Agent(args, ra.MockClient())
    assert "error" in agent.dispatch("finish_for_review", {"summary": "too early"})
    agent2 = ra.Agent(args, ra.MockClient())
    assert agent2.run() is True
    package = (tmp_path / "package.md").read_text(encoding="utf-8")
    assert "[AR-" not in package and "## answer" in package
    assert "NEEDS HUMAN REVIEW" in (tmp_path / "review_packet.md").read_text(encoding="utf-8")


def test_unknown_tool_is_refused(tmp_path):
    args = SimpleNamespace(facts=str(ra.Path(ra.__file__).parent / "content" / "arkose_facts.csv"),
                           voice=str(ra.Path(ra.__file__).parent / "content" / "voice.md"),
                           story_url=URL, out=str(tmp_path), writer_model="w", checker_model="c", max_turns=5)
    assert "error" in ra.Agent(args, ra.MockClient()).dispatch("publish", {})
