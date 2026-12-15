"""The streamed transport: live activity from ``claude -p --output-format stream-json``."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from trio_executor import ClaudeTrio, StreamActivity

RESULT = {"type": "result", "subtype": "success", "result": "the answer", "total_cost_usd": 0.01}


def _line(obj: dict[str, Any]) -> bytes:
    return (json.dumps(obj) + "\n").encode()


def _block_start(kind: str, **extra: Any) -> bytes:
    block = {"type": kind, **extra}
    return _line(
        {"type": "stream_event", "event": {"type": "content_block_start", "content_block": block}}
    )


def _delta(kind: str) -> bytes:
    return _line(
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": kind}}}
    )


STREAM = [
    _line({"type": "system", "subtype": "init"}),
    _block_start("thinking"),
    _delta("thinking_delta"),
    _block_start("tool_use", name="WebSearch"),
    _line({"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}}),
    _block_start("text"),
    _delta("text_delta"),
    b"not json at all\n",
    _line(RESULT),
]


class TestStreamActivity:
    def test_reports_each_kind_and_keeps_the_result_line(self) -> None:
        seen: list[tuple[str, str]] = []
        activity = StreamActivity(lambda kind, detail: seen.append((kind, detail)))
        for line in STREAM:
            activity.feed(line)
        assert seen == [("think", ""), ("tool", "WebSearch"), ("tool_result", ""), ("write", "")]
        assert activity.result_line is not None
        assert json.loads(activity.result_line) == RESULT

    def test_a_failing_reporter_is_ignored(self) -> None:
        def boom(kind: str, detail: str) -> None:
            raise RuntimeError("display failure")

        activity = StreamActivity(boom)
        for line in STREAM:
            activity.feed(line)
        assert activity.result_line is not None


class _FakeStreamingProc:
    """A ``claude`` process whose stdout and stderr are real StreamReaders."""

    def __init__(self, lines: list[bytes], returncode: int = 0) -> None:
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        for line in lines:
            self.stdout.feed_data(line)
        self.stdout.feed_eof()
        self.stderr.feed_data(b"some warning\n")
        self.stderr.feed_eof()
        self.stdin = _FakeStdin()
        self.returncode = returncode
        self.pid = 4242

    async def wait(self) -> int:
        return self.returncode


class _FakeStdin:
    def __init__(self) -> None:
        self.data = b""
        self.closed = False

    def write(self, data: bytes) -> None:
        self.data += data

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


def _run_one(trio: ClaudeTrio, tmp_path: Path) -> bytes:
    return asyncio.run(
        trio._run_one(
            "melchior", str(tmp_path / "melchior.md"), "the prompt", "opus", 30, str(tmp_path)
        )
    )


class TestStreamedTransport:
    def test_streams_reports_activity_and_returns_the_result_envelope(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        launched: dict[str, Any] = {}
        proc: dict[str, _FakeStreamingProc] = {}

        async def fake_exec(*argv: str, **kwargs: Any) -> _FakeStreamingProc:
            launched["argv"], launched["kwargs"] = argv, kwargs
            proc["p"] = _FakeStreamingProc(STREAM)
            return proc["p"]

        monkeypatch.setattr("trio_executor.asyncio.create_subprocess_exec", fake_exec)
        seen: list[tuple[str, str, str]] = []
        trio = ClaudeTrio(on_activity=lambda *a: seen.append(a))
        stdout = _run_one(trio, tmp_path)

        assert json.loads(stdout) == RESULT
        argv = launched["argv"]
        assert argv[argv.index("--output-format") + 1 : argv.index("--output-format") + 3] == (
            "stream-json",
            "--verbose",
        )
        assert launched["kwargs"]["limit"] >= 1024 * 1024
        assert proc["p"].stdin.data == b"the prompt" and proc["p"].stdin.closed
        assert ("melchior", "tool", "WebSearch") in seen
        assert (tmp_path / "melchior.stderr.log").read_bytes() == b"some warning\n"

    def test_without_a_result_line_the_whole_stream_reaches_the_parser(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        async def fake_exec(*argv: str, **kwargs: Any) -> _FakeStreamingProc:
            return _FakeStreamingProc(STREAM[:-1])

        monkeypatch.setattr("trio_executor.asyncio.create_subprocess_exec", fake_exec)
        stdout = _run_one(ClaudeTrio(on_activity=lambda *a: None), tmp_path)
        assert stdout == b"".join(STREAM[:-1])

    def test_a_nonzero_exit_still_raises(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        async def fake_exec(*argv: str, **kwargs: Any) -> _FakeStreamingProc:
            return _FakeStreamingProc(STREAM, returncode=3)

        monkeypatch.setattr("trio_executor.asyncio.create_subprocess_exec", fake_exec)
        with pytest.raises(RuntimeError, match="exited with code 3"):
            _run_one(ClaudeTrio(on_activity=lambda *a: None), tmp_path)

    def test_without_on_activity_the_plain_json_transport_is_unchanged(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        launched: dict[str, Any] = {}

        class Plain:
            returncode = 0

            async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:
                return json.dumps(RESULT).encode(), b""

        async def fake_exec(*argv: str, **kwargs: Any) -> Plain:
            launched["argv"], launched["kwargs"] = argv, kwargs
            return Plain()

        monkeypatch.setattr("trio_executor.asyncio.create_subprocess_exec", fake_exec)
        _run_one(ClaudeTrio(), tmp_path)
        argv = launched["argv"]
        assert argv[argv.index("--output-format") + 1] == "json"
        assert "--verbose" not in argv and "limit" not in launched["kwargs"]


def test_run_orchestrator_hands_the_activity_callback_to_the_claude_trio(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import run_magi

    captured: dict[str, Any] = {}

    class Recorder:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

        async def run_trio(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("stop here")

    monkeypatch.setattr(run_magi, "ClaudeTrio", Recorder)

    def activity(agent: str, kind: str, detail: str) -> None:
        return None

    with pytest.raises(RuntimeError, match="stop here"):
        asyncio.run(
            run_magi.run_orchestrator(
                run_magi._default_agents_dir("analysis"),
                "p",
                str(tmp_path),
                60,
                show_status=False,
                activity=activity,
            )
        )
    assert captured["on_activity"] is activity
