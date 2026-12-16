"""The orchestrator's brief: what is already known about the person, for the mages."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import run_magi
from run_magi import BRIEF_HEADING, REQUEST_HEADING, parse_args, with_brief
from sanitize import build_user_prompt

REPO = Path(__file__).resolve().parent.parent


class TestWithBrief:
    def test_a_blank_brief_leaves_the_request_untouched(self) -> None:
        assert with_brief("the request", "") == "the request"
        assert with_brief("the request", "  \n ") == "the request"

    def test_the_brief_comes_first_under_its_heading(self) -> None:
        out = with_brief("Should I move to Milan?", "- Native Italian speaker\n")
        assert out == (
            f"{BRIEF_HEADING}\n- Native Italian speaker\n\n{REQUEST_HEADING}\nShould I move to Milan?"
        )

    def test_it_travels_inside_the_context_envelope(self) -> None:
        prompt = build_user_prompt("general", with_brief("the request", "- a fact"))
        lines = prompt.splitlines()
        assert lines[0] == "MODE: general"
        assert lines[1].startswith("---BEGIN USER CONTEXT ")
        assert lines[2] == BRIEF_HEADING
        assert lines[-1].startswith("---END USER CONTEXT ")


class TestCli:
    def test_the_flag_is_optional(self) -> None:
        assert parse_args(["general", "x"]).brief is None
        assert parse_args(["general", "x", "--brief", "- a fact"]).brief == "- a fact"

    @pytest.mark.parametrize("as_file", [False, True])
    def test_main_puts_the_brief_into_the_prompt(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, as_file: bool
    ) -> None:
        brief = "- Native Italian speaker\n- Lives in Turin"
        value = brief
        if as_file:
            (tmp_path / "brief.md").write_text(brief, encoding="utf-8")
            value = str(tmp_path / "brief.md")
        seen: dict[str, str] = {}

        def capture(mode: str, content: str) -> str:
            seen["content"] = content
            raise RuntimeError("stop before any mage runs")

        monkeypatch.setattr(run_magi, "build_user_prompt", capture)
        monkeypatch.setattr(
            sys, "argv", ["run_magi.py", "general", "Should I move?", "--brief", value, "--no-web"]
        )
        with pytest.raises(RuntimeError, match="stop before"):
            run_magi.main()
        assert seen["content"] == with_brief("Should I move?", brief)


class TestPromptsAndSkill:
    def test_the_general_prompts_tell_the_mages_to_use_the_brief(self) -> None:
        heading = BRIEF_HEADING.split(" (")[0]
        for mage in ("melchior", "balthasar", "caspar"):
            text = (REPO / "skills" / "magi" / "agents" / "general" / f"{mage}.md").read_text(
                encoding="utf-8"
            )
            assert f"`{heading}`" in text
            assert "Take those\nfacts as true" in text or "Take those facts as true" in text
            assert "above `warning`" in text

    def test_the_skill_sends_a_brief_only_on_request(self) -> None:
        text = (REPO / "skills" / "magi" / "SKILL.md").read_text(encoding="utf-8")
        description = text.split("---", 2)[1]
        assert '"call the MAGI (sonnet, brief)"' in description
        assert '--brief "<lines>"` only when the user asks for it' in text
        assert "Without such a request, send no brief." in text
        assert "ask the user one short question" not in text
        assert "rests on a false assumption" in text
