# Author: Julian Bolivar
# Version: 1.0.0
# Date: 2026-12-14
"""Live graphic console for a MAGI run, in the style of the MAGI deliberation screen.

The console is a single HTML page served from ``127.0.0.1`` while the three mages
work. The orchestrator pushes events into it (each mage's state changes, then the
verdicts and the consensus) and the page receives them over Server-Sent Events.
The page draws the three units, the links between them, the appeal (提訴) and
resolution (決議) panels and an event log.

At the end of the run the console also writes ``magi-console.html`` into the run's
output directory: the same page with the whole event log embedded, which replays
the deliberation without a server. That file is what to open when the run was on a
machine without a browser.

The console is decoration, like the status tree: no method of :class:`MagiConsole`
raises, and a failure of any kind turns the console off for the rest of the run.

Uses only the Python standard library.
"""

from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
import webbrowser
from collections import Counter
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

#: The page template, shipped next to the scripts.
TEMPLATE_PATH: Path = Path(__file__).resolve().parent.parent / "console" / "index.html"

#: The marker the replay file's event log replaces. The page reads ``null`` as "live".
REPLAY_MARKER: str = "/*__MAGI_REPLAY__*/null"

#: File name of the replay written into the output directory.
REPLAY_FILENAME: str = "magi-console.html"

#: Fewest seconds between two think/write activity events for one mage. Tool
#: calls always go through. Keeps a long run's event log (and replay) small.
_ACTIVITY_INTERVAL: float = 0.25

#: Seconds the server stays up after the verdict, so an open page receives it.
DEFAULT_LINGER: float = 3.0

#: Most findings titles sent to the page per mage.
_MAX_FINDINGS: int = 6

#: Longest text sent to the page for one summary or title.
_MAX_TEXT: int = 400

#: Environment switches. The console is on by default; ``MAGI_CONSOLE=0`` turns it off,
#: and so does a ``CI`` variable unless ``MAGI_CONSOLE=1`` says otherwise.
#: ``MAGI_CONSOLE_NO_BROWSER=1`` keeps the server but does not open a browser.
ENV_ENABLE: str = "MAGI_CONSOLE"
ENV_NO_BROWSER: str = "MAGI_CONSOLE_NO_BROWSER"
ENV_PORT: str = "MAGI_CONSOLE_PORT"


_TRUE: frozenset[str] = frozenset({"1", "true", "yes", "on"})
_FALSE: frozenset[str] = frozenset({"0", "false", "no", "off"})


def env_enabled() -> bool:
    """Return whether the console is on when no flag says otherwise.

    On by default. ``MAGI_CONSOLE`` decides when it is set to a yes or no value;
    otherwise a ``CI`` variable (set by CI services) turns it off, since no one is
    there to watch.
    """
    value = os.environ.get(ENV_ENABLE, "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return os.environ.get("CI", "").strip().lower() in _FALSE | {""}


def _clip(value: Any, limit: int = _MAX_TEXT) -> str:
    """Return ``value`` as a string no longer than ``limit`` characters."""
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def summarize_agent(agent: Mapping[str, Any]) -> dict[str, Any]:
    """Reduce one mage's verdict to what the page draws.

    Args:
        agent: One entry of the report's ``agents`` list.

    Returns:
        The mage's name, verdict, confidence, summary, a count of findings per
        severity and the first few finding titles.
    """
    findings = agent.get("findings") or []
    severities = Counter(str(f.get("severity", "info")) for f in findings if isinstance(f, Mapping))
    try:
        confidence = float(agent.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "agent": str(agent.get("agent", "")),
        "verdict": str(agent.get("verdict", "")),
        "confidence": max(0.0, min(1.0, confidence)),
        "summary": _clip(agent.get("summary")),
        "severities": dict(severities),
        "findings": [
            {"severity": str(f.get("severity", "info")), "title": _clip(f.get("title"), 160)}
            for f in findings[:_MAX_FINDINGS]
            if isinstance(f, Mapping)
        ],
    }


def summarize_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """Reduce a run report to the verdict event the page draws.

    Args:
        report: The report ``run_magi.main`` builds (``agents``, ``consensus``, ...).

    Returns:
        The verdict event's payload.
    """
    consensus = report.get("consensus") or {}
    try:
        confidence = float(consensus.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "agents": [summarize_agent(a) for a in report.get("agents", []) if isinstance(a, Mapping)],
        "consensus": {
            "label": _clip(consensus.get("consensus"), 80),
            "verdict": str(consensus.get("consensus_verdict", "")),
            "confidence": max(0.0, min(1.0, confidence)),
            "votes": {str(k): str(v) for k, v in (consensus.get("votes") or {}).items()},
            "dissent": [str(d.get("agent", "")) for d in consensus.get("dissent") or []],
            "veto": [str(v) for v in consensus.get("veto") or []],
        },
        "failed": [str(a) for a in report.get("failed_agents", [])],
        "degraded": bool(report.get("degraded", False)),
    }


def render_page(events: list[dict[str, Any]] | None) -> str:
    """Return the page; with ``events``, the self-contained replay.

    Args:
        events: The event log to embed, or ``None`` for the live page.

    Returns:
        The HTML text.
    """
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    if events is None:
        return template
    # ``</`` is escaped so no string in the log can close the script element.
    payload = json.dumps(events, ensure_ascii=False).replace("</", "<\\/")
    return template.replace(REPLAY_MARKER, payload, 1)


class MagiConsole:
    """A live MAGI deliberation page, served on localhost for one run.

    Usage::

        console = MagiConsole(["caspar", "melchior", "balthasar"], meta={...})
        console.start()
        console.state("melchior", "running")
        ...
        console.verdict(report)
        console.close(output_dir)

    No method raises. After any internal failure the console stays silent.
    """

    def __init__(
        self,
        agents: list[str],
        *,
        meta: Mapping[str, Any] | None = None,
        open_browser: bool | None = None,
        port: int | None = None,
        linger: float = DEFAULT_LINGER,
    ) -> None:
        """Prepare a console; nothing is served until :meth:`start`.

        Args:
            agents: The mages, by name.
            meta: Run facts the page shows in its readout (mode, web, ...).
            open_browser: Open the page in the default browser. ``None`` means
                yes, unless ``MAGI_CONSOLE_NO_BROWSER`` is set.
            port: Port to bind; ``None`` reads ``MAGI_CONSOLE_PORT``, else any free port.
            linger: Seconds :meth:`close` keeps serving after the verdict.
        """
        self._agents = list(agents)
        self._t0 = time.monotonic()
        self._events: list[dict[str, Any]] = []
        self._cond = threading.Condition()
        self._closed = False
        self._broken = False
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._linger = linger
        self._viewers = 0
        self._last_activity: dict[str, float] = {}
        self.url: str | None = None
        if open_browser is None:
            open_browser = os.environ.get(ENV_NO_BROWSER, "").strip() == ""
        self._open_browser = open_browser
        if port is None:
            try:
                port = int(os.environ.get(ENV_PORT, "0"))
            except ValueError:
                port = 0
        self._port = port
        self._push({"type": "meta", "agents": self._agents, **dict(meta or {})})

    # -- events -------------------------------------------------------------

    def _push(self, event: dict[str, Any]) -> None:
        """Append ``event`` with its timestamp and wake every open stream."""
        event = {"t": round(time.monotonic() - self._t0, 3), **event}
        with self._cond:
            self._events.append(event)
            self._cond.notify_all()

    def state(self, agent: str, state: str) -> None:
        """Record that ``agent`` entered ``state`` (pending, running, success, ...)."""
        if self._broken:
            return
        try:
            self._push({"type": "state", "agent": agent, "state": state})
        except Exception:  # noqa: BLE001 — the console must never fail the run
            self._broken = True

    def log(self, text: str, level: str = "info") -> None:
        """Add a line to the page's event log."""
        if self._broken:
            return
        try:
            self._push({"type": "log", "text": _clip(text, 200), "level": level})
        except Exception:  # noqa: BLE001
            self._broken = True

    def activity(self, agent: str, kind: str, detail: str = "") -> None:
        """Record that ``agent`` is working: ``think``, ``write``, ``tool`` or ``tool_result``.

        Thinking and writing are thinned to one event per mage every
        ``_ACTIVITY_INTERVAL`` seconds; tool calls and results always go through.
        """
        if self._broken:
            return
        try:
            now = time.monotonic()
            if kind in ("think", "write"):
                if now - self._last_activity.get(agent, 0.0) < _ACTIVITY_INTERVAL:
                    return
            self._last_activity[agent] = now
            self._push(
                {"type": "activity", "agent": agent, "kind": kind, "detail": _clip(detail, 40)}
            )
        except Exception:  # noqa: BLE001
            self._broken = True

    def vote(self, agent: Mapping[str, Any]) -> None:
        """Show one mage's vote as soon as its answer is validated."""
        if self._broken:
            return
        try:
            self._push({"type": "vote", **summarize_agent(agent)})
        except Exception:  # noqa: BLE001
            self._broken = True

    def observer(self, output_dir: str) -> Callable[[str, str], None]:
        """Return a state callback that also sends each mage's vote when it lands.

        A mage reports ``success`` after its verdict was validated and written to
        ``<output_dir>/<agent>.json``; that file is read and sent as a ``vote``.
        Without the file (another transport), the vote arrives with the verdict.
        """

        def observe(agent: str, state: str) -> None:
            self.state(agent, state)
            if state != "success":
                return
            try:
                with open(os.path.join(output_dir, f"{agent}.json"), encoding="utf-8") as handle:
                    data = json.load(handle)
            except (OSError, ValueError):
                return
            if isinstance(data, Mapping):
                self.vote(data)

        return observe

    def verdict(self, report: Mapping[str, Any]) -> None:
        """Send the mages' verdicts and the consensus to the page."""
        if self._broken:
            return
        try:
            self._push({"type": "verdict", **summarize_report(report)})
        except Exception:  # noqa: BLE001
            self._broken = True

    def events(self) -> list[dict[str, Any]]:
        """Return a copy of the event log so far."""
        with self._cond:
            return list(self._events)

    # -- server -------------------------------------------------------------

    def start(self) -> str | None:
        """Serve the page and, unless told not to, open it in a browser.

        Returns:
            The page's URL, or ``None`` when the server could not start.
        """
        try:
            page = render_page(None).encode("utf-8")
            console = self

            class Handler(BaseHTTPRequestHandler):
                """Serves ``/`` (the page) and ``/events`` (the stream)."""

                def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                    """Keep the server quiet: stderr belongs to the run."""

                def do_GET(self) -> None:  # noqa: N802 — the stdlib's name
                    """Answer one GET."""
                    if self.path.split("?", 1)[0] == "/events":
                        console._stream(self)
                        return
                    if self.path.split("?", 1)[0] not in {"/", "/index.html"}:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(page)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(page)

            self._server = ThreadingHTTPServer(("127.0.0.1", self._port), Handler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(
                target=self._server.serve_forever, name="magi-console", daemon=True
            )
            self._thread.start()
            self.url = f"http://127.0.0.1:{self._server.server_port}/"
        except Exception as exc:  # noqa: BLE001
            self._broken = True
            print(f"[!] WARNING: MAGI console failed to start ({exc})", file=sys.stderr)
            return None
        print(f"[MAGI] console: {self.url}", file=sys.stderr)
        if self._open_browser:
            try:
                webbrowser.open(self.url, new=2)
            except Exception:  # noqa: BLE001 — no browser is not an error
                pass
        return self.url

    def _stream(self, handler: BaseHTTPRequestHandler) -> None:
        """Send every event so far, then each new one, until the console closes."""
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
            with self._cond:
                self._viewers += 1
            # One stream per connection: when the console closes, so does the socket.
            handler.close_connection = True
            sent = 0
            while True:
                with self._cond:
                    if sent >= len(self._events) and not self._closed:
                        self._cond.wait(timeout=10.0)
                    batch = self._events[sent:]
                    closed = self._closed
                if batch:
                    for event in batch:
                        data = json.dumps(event, ensure_ascii=False)
                        handler.wfile.write(f"data: {data}\n\n".encode())
                    sent += len(batch)
                elif not closed:
                    handler.wfile.write(b": keep-alive\n\n")
                handler.wfile.flush()
                if closed and sent >= len(self.events()):
                    return
        except (OSError, ValueError):
            return  # the page went away

    def close(self, output_dir: str | None = None) -> str | None:
        """Write the replay file, let open pages receive the end, stop serving.

        Args:
            output_dir: Where to write ``magi-console.html``; ``None`` writes nothing.

        Returns:
            The replay file's path, or ``None``.
        """
        replay: str | None = None
        try:
            self._push({"type": "end"})
            if output_dir:
                replay = os.path.join(output_dir, REPLAY_FILENAME)
                with open(replay, "w", encoding="utf-8") as handle:
                    handle.write(render_page(self.events()))
        except Exception as exc:  # noqa: BLE001
            print(f"[!] WARNING: MAGI console replay not written ({exc})", file=sys.stderr)
            replay = None
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        if self._server is not None:
            try:
                # Wait only when a page is watching, so it receives the verdict;
                # a run nobody opened does not pay for the delay.
                if self._linger > 0 and self._viewers:
                    time.sleep(self._linger)
                self._server.shutdown()
                self._server.server_close()
            except Exception:  # noqa: BLE001
                pass
            self._server = None
        if replay:
            print(f"[MAGI] console replay: {replay}", file=sys.stderr)
        return replay


# -- demo -------------------------------------------------------------------

#: A canned council for ``--demo``: a split vote, so every colour and link state shows.
_DEMO_REPORT: dict[str, Any] = {
    "agents": [
        {
            "agent": "melchior",
            "verdict": "conditional",
            "confidence": 0.82,
            "summary": "The rewrite can pay off, but only after the slow paths are measured.",
            "findings": [
                {"severity": "warning", "title": "No profiling data behind the speed claim"},
                {"severity": "info", "title": "Hot paths can move to Rust one at a time"},
            ],
        },
        {
            "agent": "balthasar",
            "verdict": "approve",
            "confidence": 0.74,
            "summary": "Acceptable if the old system keeps running until the new one is proven.",
            "findings": [{"severity": "info", "title": "Keep the monolith as a fallback"}],
        },
        {
            "agent": "caspar",
            "verdict": "reject",
            "confidence": 0.88,
            "summary": "Six months without new features is a risk a three-person team cannot carry.",
            "findings": [
                {"severity": "critical", "title": "Roadmap frozen for six months"},
                {"severity": "warning", "title": "One engineer holds all the Rust knowledge"},
            ],
        },
    ],
    "consensus": {
        "consensus": "GO WITH CAVEATS (2-1)",
        "consensus_verdict": "conditional",
        "confidence": 0.71,
        "votes": {"melchior": "conditional", "balthasar": "approve", "caspar": "reject"},
        "dissent": [{"agent": "caspar"}],
    },
}

#: The demo's timeline: (seconds to wait, mage, state).
_DEMO_PLAN: tuple[tuple[float, str, str], ...] = (
    (2.0, "melchior", "running"),
    (0.3, "balthasar", "running"),
    (0.3, "caspar", "running"),
    (4.0, "caspar", "retrying"),
    (1.0, "caspar", "running"),
    (3.0, "melchior", "success"),
    (2.0, "balthasar", "success"),
    (3.0, "caspar", "success"),
)


def run_demo(
    output_dir: str | None = None, *, open_browser: bool | None = None, speed: float = 1.0
) -> str | None:
    """Play a simulated deliberation in the console; no agent runs, nothing is spent.

    Args:
        output_dir: Where to write the replay; ``None`` writes none.
        open_browser: As for :class:`MagiConsole`.
        speed: Plays the timeline this many times faster (tests use a large value).

    Returns:
        The console's URL, or ``None`` when it could not start.
    """
    console = MagiConsole(
        ["caspar", "melchior", "balthasar"],
        meta={
            "mode": "general",
            "web": False,
            "require": "majority",
            "model": "demo",
            "input_chars": 214,
            "code": "000",
        },
        open_browser=open_browser,
        linger=8.0 / speed,
    )
    url = console.start()
    if url is None:
        return None
    console.log("DEMO RUN — SIMULATED DATA, NO AGENTS LAUNCHED", "warn")
    rng = random.Random(7)
    working: set[str] = set()
    tool_due: dict[str, int] = {}
    votes = {a["agent"]: a for a in _DEMO_REPORT["agents"]}
    for delay, agent, state in _DEMO_PLAN:
        # simulated work while the mages that are running think, write and call tools
        for _ in range(max(1, round(delay / 0.15))):
            time.sleep(0.15 / speed)
            for busy in sorted(working):
                if busy in tool_due:
                    # a tool is running: it answers after its own run time
                    tool_due[busy] -= 1
                    if tool_due[busy] <= 0:
                        del tool_due[busy]
                        console.activity(busy, "tool_result")
                    continue
                roll = rng.random()
                if roll < 0.04:
                    console.activity(busy, "tool", rng.choice(["WebSearch", "WebFetch"]))
                    tool_due[busy] = rng.randint(8, 22)
                else:
                    # long stretches of thinking, then writing
                    phase = "write" if rng.random() < 0.3 else "think"
                    console.activity(busy, phase)
        console.state(agent, state)
        if state in ("running", "retrying"):
            working.add(agent)
        else:
            working.discard(agent)
        if state == "success":
            console.vote(votes[agent])
    time.sleep(1.0 / speed)
    console.verdict(_DEMO_REPORT)
    time.sleep(6.0 / speed)
    console.close(output_dir)
    return url


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="MAGI deliberation console")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Play a simulated deliberation in the browser (no agents, no cost).",
    )
    parser.add_argument("--output-dir", help="Also write the replay file here.")
    cli = parser.parse_args()
    if not cli.demo:
        parser.error("nothing to do: pass --demo")
    sys.exit(0 if run_demo(cli.output_dir) else 1)
