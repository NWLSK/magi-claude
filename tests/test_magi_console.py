"""Tests for the MAGI deliberation console (``magi_console``)."""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from magi_console import (
    REPLAY_FILENAME,
    REPLAY_MARKER,
    TEMPLATE_PATH,
    MagiConsole,
    env_enabled,
    render_page,
    summarize_report,
)
from run_magi import parse_args

AGENTS = ["caspar", "melchior", "balthasar"]


def _report() -> dict[str, Any]:
    return {
        "agents": [
            {
                "agent": "melchior",
                "verdict": "approve",
                "confidence": 0.9,
                "summary": "fine",
                "findings": [{"severity": "info", "title": "a note"}],
            },
            {
                "agent": "caspar",
                "verdict": "reject",
                "confidence": 1.7,  # out of range: clamped
                "summary": "</script><script>alert(1)</script>",
                "findings": [
                    {"severity": "critical", "title": "bad"},
                    {"severity": "critical", "title": "worse"},
                ],
            },
        ],
        "consensus": {
            "consensus": "HOLD (1-1)",
            "consensus_verdict": "reject",
            "confidence": 0.5,
            "votes": {"melchior": "approve", "caspar": "reject"},
            "dissent": [{"agent": "melchior", "summary": "", "reasoning": ""}],
        },
        "degraded": True,
        "failed_agents": ["balthasar"],
    }


def _console(**kw: Any) -> MagiConsole:
    return MagiConsole(AGENTS, meta={"mode": "general"}, open_browser=False, linger=0, **kw)


class TestTemplate:
    def test_template_ships_with_the_replay_marker(self) -> None:
        assert TEMPLATE_PATH.is_file()
        assert TEMPLATE_PATH.read_text(encoding="utf-8").count(REPLAY_MARKER) == 1

    def test_live_page_keeps_the_marker(self) -> None:
        assert REPLAY_MARKER in render_page(None)

    def test_replay_embeds_events_and_cannot_close_the_script(self) -> None:
        events = [{"t": 0, "type": "log", "text": "</script><b>x</b>"}]
        page = render_page(events)
        assert REPLAY_MARKER not in page
        assert "<\\/script><b>x<\\/b>" in page
        assert page.count("</script>") == 1


class TestSummaries:
    def test_report_summary_counts_and_clamps(self) -> None:
        out = summarize_report(_report())
        caspar = next(a for a in out["agents"] if a["agent"] == "caspar")
        assert caspar["confidence"] == 1.0
        assert caspar["severities"] == {"critical": 2}
        assert out["consensus"]["verdict"] == "reject"
        assert out["consensus"]["dissent"] == ["melchior"]
        assert out["failed"] == ["balthasar"]
        assert out["degraded"] is True

    def test_summary_tolerates_missing_fields(self) -> None:
        out = summarize_report({"agents": [{"agent": "melchior"}], "consensus": {}})
        assert out["agents"][0]["confidence"] == 0.0
        assert out["consensus"]["votes"] == {}


class TestConsole:
    def test_events_are_recorded_in_order(self) -> None:
        console = _console()
        console.state("melchior", "running")
        console.verdict(_report())
        kinds = [e["type"] for e in console.events()]
        assert kinds == ["meta", "state", "verdict"]
        assert console.events()[0]["agents"] == AGENTS

    def test_close_without_start_writes_the_replay(self, tmp_path: Path) -> None:
        console = _console()
        console.state("caspar", "running")
        replay = console.close(str(tmp_path))
        assert replay == str(tmp_path / REPLAY_FILENAME)
        page = Path(replay).read_text(encoding="utf-8")
        assert '"type": "end"' in page and '"agent": "caspar"' in page

    def test_close_reports_an_unwritable_dir_without_raising(self, tmp_path: Path) -> None:
        assert _console().close(str(tmp_path / "missing" / "dir")) is None

    def test_server_serves_page_and_streams_events(self) -> None:
        console = _console()
        url = console.start()
        assert url is not None and url.startswith("http://127.0.0.1:")
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                assert b"MAGI" in resp.read()
            console.state("melchior", "running")
            console.verdict(_report())
            received: list[dict[str, Any]] = []

            def read_stream() -> None:
                with urllib.request.urlopen(url + "events", timeout=10) as resp:
                    for raw in resp:
                        line = raw.decode().strip()
                        if line.startswith("data: "):
                            received.append(json.loads(line[6:]))

            reader = threading.Thread(target=read_stream)
            reader.start()
            deadline = time.monotonic() + 10
            while len(received) < 3 and time.monotonic() < deadline:
                time.sleep(0.02)
            console.close(None)
            reader.join(timeout=10)
            assert not reader.is_alive()
            assert [e["type"] for e in received] == ["meta", "state", "verdict", "end"]
        finally:
            console.close(None)

    def test_unknown_path_is_404(self) -> None:
        console = _console()
        url = console.start()
        assert url is not None
        try:
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(url + "nope", timeout=5)
            assert err.value.code == 404
            err.value.close()
        finally:
            console.close(None)

    def test_a_broken_console_goes_silent(self) -> None:
        console = _console()
        console._push = None  # type: ignore[assignment]  # every push now fails
        console.state("melchior", "running")
        console.verdict(_report())
        assert console._broken


class TestCli:
    def test_console_is_on_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MAGI_CONSOLE", raising=False)
        monkeypatch.delenv("CI", raising=False)
        assert env_enabled()
        assert parse_args(["general", "x"]).console is True
        assert parse_args(["general", "x", "--no-console"]).console is False

    @pytest.mark.parametrize(
        ("magi_console", "ci", "expected"),
        [
            ("0", None, False),
            ("off", None, False),
            ("1", None, True),
            (None, "true", False),
            (None, "false", True),
            ("1", "true", True),
        ],
    )
    def test_env_decides_the_default(
        self,
        monkeypatch: pytest.MonkeyPatch,
        magi_console: str | None,
        ci: str | None,
        expected: bool,
    ) -> None:
        for name, value in (("MAGI_CONSOLE", magi_console), ("CI", ci)):
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        assert env_enabled() is expected
        assert parse_args(["general", "x"]).console is expected

    def test_flag_overrides_an_off_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAGI_CONSOLE", "0")
        assert parse_args(["general", "x", "--console"]).console is True


class TestLinger:
    def test_close_does_not_wait_when_no_page_is_watching(self) -> None:
        console = MagiConsole(AGENTS, open_browser=False, linger=5)
        assert console.start() is not None
        started = time.monotonic()
        console.close(None)
        assert time.monotonic() - started < 2


class TestOrchestratorObserver:
    def test_run_orchestrator_feeds_every_state_to_the_observer(self, tmp_path: Path) -> None:
        import asyncio

        from run_magi import _default_agents_dir, run_orchestrator

        verdicts = {
            name: {
                "agent": name,
                "verdict": "approve",
                "confidence": 0.8,
                "summary": "ok",
                "reasoning": "ok",
                "findings": [],
                "recommendation": "ship",
            }
            for name in AGENTS
        }

        class Trio:
            async def run_trio(self, *args: Any, on_state: Any = None, **kw: Any) -> Any:
                for name in AGENTS:
                    on_state(name, "running")
                    on_state(name, "success")
                return verdicts

        seen: list[tuple[str, str]] = []

        def observer(name: str, state: str) -> None:
            seen.append((name, state))
            raise RuntimeError("an observer failure must not reach the run")

        report = asyncio.run(
            run_orchestrator(
                _default_agents_dir("analysis"),
                "prompt",
                str(tmp_path),
                60,
                executor=Trio(),  # type: ignore[arg-type]
                show_status=False,
                observer=observer,
            )
        )
        assert report["consensus"]["consensus_verdict"] == "approve"
        assert len(seen) == 6 and seen[0] == ("caspar", "running")


class TestDemo:
    def test_demo_plays_a_full_council_and_writes_a_replay(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        import magi_console

        url = magi_console.run_demo(str(tmp_path), open_browser=False, speed=1000)
        assert url is not None
        page = (tmp_path / REPLAY_FILENAME).read_text(encoding="utf-8")
        assert '"type": "verdict"' in page and '"GO WITH CAVEATS (2-1)"' in page
        assert '"type": "activity"' in page and '"type": "vote"' in page


class TestActivityAndVotes:
    def test_think_and_write_are_thinned_but_tools_always_pass(self) -> None:
        console = _console()
        for _ in range(20):
            console.activity("melchior", "think")
        console.activity("melchior", "tool", "WebSearch")
        console.activity("melchior", "tool", "WebFetch")
        acts = [e for e in console.events() if e["type"] == "activity"]
        assert [e["kind"] for e in acts] == ["think", "tool", "tool"]
        assert acts[1]["detail"] == "WebSearch"

    def test_observer_sends_the_vote_from_the_mages_file(self, tmp_path: Path) -> None:
        verdict = _report()["agents"][0]
        (tmp_path / "melchior.json").write_text(json.dumps(verdict), encoding="utf-8")
        console = _console()
        observe = console.observer(str(tmp_path))
        observe("melchior", "running")
        observe("melchior", "success")
        observe("caspar", "success")  # no file: no vote, no error
        kinds = [(e["type"], e.get("agent")) for e in console.events()[1:]]
        assert kinds == [
            ("state", "melchior"),
            ("state", "melchior"),
            ("vote", "melchior"),
            ("state", "caspar"),
        ]
        vote = console.events()[3]
        assert vote["verdict"] == "approve" and vote["severities"] == {"info": 1}
