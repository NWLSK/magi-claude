# MAGI — Multi-Perspective Analysis Plugin for Claude Code

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Tests](https://img.shields.io/badge/tests-994%20passing-brightgreen.svg)](#running-tests)
[![Ruff](https://img.shields.io/badge/linter-ruff-orange.svg)](https://docs.astral.sh/ruff/)
[![License](https://img.shields.io/badge/license-MIT%20OR%20Apache--2.0-blue.svg)](#license)

A Claude Code plugin that implements a **multi-perspective analysis system** inspired by the [MAGI supercomputers](https://evangelion.fandom.com/wiki/Magi) from *Neon Genesis Evangelion*.

Three specialized AI agents independently analyze the same problem from complementary, and deliberately adversarial, perspectives, then synthesize their verdicts via weight-based majority vote.

---

## Why Three Adversarial Perspectives?

### The MAGI in Evangelion

In *Neon Genesis Evangelion* (1995, Hideaki Anno / Gainax), the MAGI are three supercomputers that govern Tokyo-3's critical decisions. Each embodies a different facet of their creator, Dr. Naoko Akagi: **Melchior** (the scientist), **Balthasar** (the mother), and **Caspar** (the woman). Decisions require consensus; no single perspective dominates.

This design reflects a profound insight: **complex decisions benefit from structured disagreement**. A single decision-maker, no matter how capable, carries blind spots. Three independent evaluators with different priorities surface risks, trade-offs, and opportunities that any one of them would miss.

### The Theory in Practice

The adversarial multi-perspective model addresses well-documented cognitive biases in software engineering:

| Bias | How MAGI Mitigates It |
|------|----------------------|
| **Confirmation bias** | Three agents with different evaluation criteria are unlikely to share the same blind spots |
| **Anchoring** | Agents analyze independently — no agent sees the others' output before forming its own verdict |
| **Groupthink** | Caspar (Critic) is designed to be adversarial; its role is to find fault, not agree |
| **Optimism bias** | The weight-based scoring penalizes reject (-1) more heavily than approve (+1), making negative signals harder to override |
| **Status quo bias** | Each agent evaluates from first principles against its own criteria, not against "how things are done" |

The key insight is that **disagreement between agents is a feature, not a failure**. When Melchior (Scientist) approves but Caspar (Critic) rejects, the dissent surfaces a genuine tension between technical correctness and risk tolerance. Unanimous agreement on non-trivial input may indicate insufficiently differentiated prompts, not actual consensus.

In practice, the system works best for decisions with:
- **Genuine uncertainty** — multiple valid approaches exist
- **Significant consequences** — the cost of a wrong decision is high
- **Hidden trade-offs** — benefits and risks are not immediately obvious

For trivial questions with one clear answer, the complexity gate skips the full system and responds directly.

---

## Documentation

For the full technical reference, see [`docs/MAGI-System-Documentation.md`](docs/MAGI-System-Documentation.md).

**New in v7.1.0: a general mode, web access, and a lightweight skill.** MAGI is no longer
only for code. The new `general` mode takes any request (a question, a decision, a plan,
research, writing) and seats the three mages as the original MAGI characters: Melchior the
scientist (logic, facts, evidence), Balthasar the guardian (protection, risk, ethics) and
Caspar the human (the person's values, intuition, the unconventional angle). In that mode
the mages can search and read the web, each returns its own full answer alongside its vote,
and Claude writes one reply from the three after the verdict banner. `--require unanimous`
adds a stricter threshold for actions that cannot be undone. The `code-review`, `design`
and `analysis` modes, their prompts and their output are unchanged. For Claude apps
without Claude Code there is also a single-file skill, [`magi-lite`](#magi-lite-skill),
that runs the council inside one reply.

**New in v7.0.0: `magi-rs` 0.24.1, and `.magi/` has to be regenerated (BREAKING).** The
pinned `magi-rs` moves from 0.21.0 to 0.24.1. Since `magi-rs` 0.23.0 a `.magi/magi.toml`
without a `[decision]` section no longer loads, so every `--ollama` run against a project
initialised with 6.x stops with `magi-rs`'s own message (`... has no [decision] section`).
To fix it, move `.magi` aside, run `--ollama-init` again, and copy your trio and
fallbacks into the new file. Flags, defaults and the report are unchanged. The steps, and
why the old memory database is not restored, are in
[`docs/ollama-backend.md`](docs/ollama-backend.md) (section 2).

**New in v6.0.0: the open-weight trio is executed by `magi-rs` (BREAKING).** `--ollama`
keeps its name and its meaning, three open-weight models against an Ollama endpoint, one
per mage, with no Claude call anywhere. The plugin no longer runs them itself, though. It
builds the payload as before and hands it to `magi-rs`, a pinned, sha256-verified binary
that the plugin downloads into its own `bin/` on first use and re-verifies on every run,
which runs the trio in one call and returns three structured verdicts. Configuration moved
with the execution: `.claude/magi-ollama.toml` is gone (an old copy is simply ignored), and
the trio, its fallbacks and its context guard now live in `.magi/magi.toml`, created by
`--ollama-init` through `magi-rs init`. Two things to know before you run it. `--timeout`
now also sets each mage's per-attempt budget (default 16820 on this path). And a bundle that
does not fit `magi-rs`'s 256 KiB input ceiling is split at section boundaries and evaluated
one segment at a time, with the gate approved only when every segment passes; it is never
truncated. Migration, the report's `magi_rs` block, the stderr warnings and the
troubleshooting table are in [`docs/ollama-backend.md`](docs/ollama-backend.md).

> **`--ollama` runs the gate Claude-free, end-to-end.** The consensus verdict and the
> output banner are produced by **deterministic local Python** (`consensus.determine_consensus`
> + `reporting.format_report`), not by any LLM, so with `--ollama` the *entire* cycle
> (three mages, synthesis, and report) runs without any Claude/Anthropic API call. It is
> runnable standalone as a CI gate: `python skills/magi/scripts/run_magi.py <mode> <file_or_text> --ollama`.

**New in v5.1.0 — the verdict sentinel (BREAKING, agent prompt contract):** MAGI no
longer *searches* an agent's raw output for something that looks like a verdict — it
*extracts* the JSON between two literal marker lines, `<MAGI_VERDICT>` /
`</MAGI_VERDICT>`, each alone on its own line. A response missing either marker, or
carrying more than one block, is rejected outright and retried with corrective feedback
instead of being scanned for a lookalike. This closes a long-standing residual where a
truncated or ambiguous response could cause the old parser to silently accept the
**worked example already sitting in the agent's own system prompt** as its verdict — a
fabricated `approve`, in the adversarial seat, indistinguishable from a real one. A new
installation-time guard also refuses to start if any of the three shipped agent prompts
has malformed markers or a complete example sitting *between* them (see
[`docs/faq-prompt-guard.md`](docs/faq-prompt-guard.md) for every `[FATAL]` message and how
to fix it). Full rationale, evidence, and the alternatives considered and rejected:
[`docs/adr/0001-no-runtime-heuristic-fallback.md`](docs/adr/0001-no-runtime-heuristic-fallback.md).

> **There is no runtime fallback to the old heuristic — read this before you need it.**
> If a model in your trio cannot reliably emit the marker lines, MAGI retries it with a
> cause-specific correction and, absent a fix, drops that mage to a degraded run rather
> than silently guessing (watch `extraction_failures` in `magi-report.json` — it is the
> counter that tells you if this is happening). There is intentionally no config flag or
> environment variable to re-enable the pre-5.1.0 heuristic: a flag like that would be a
> switch that restores silent fabrication of an `approve`, not a safety valve (the ADR
> above has the full argument, made after the proposal was raised and rejected seven
> times during design review).
>
> **The downgrade path is the only production safety net for this change**, so it is
> documented here instead of buried in a changelog — a net nobody knows about is not a
> net. Every release is tagged (`vX.Y.Z`, annotated), so reverting to the last pre-sentinel
> release is a normal local checkout, not an emergency patch:
> ```bash
> git clone https://github.com/BolivarTech/magi-claude.git
> cd magi-claude
> git checkout v5.0.3
> claude --plugin-dir "$(pwd)"
> ```
> If you installed via the marketplace (`/plugin install magi@bolivartech-plugins`), the
> checkout above (dev-mode `--plugin-dir`) is the reliable way to pin an older version,
> since the marketplace itself tracks whatever ref its source points to. Uninstall the
> marketplace copy first (`/plugin uninstall magi@bolivartech-plugins`) to avoid running
> two copies of the plugin at once.

#### What the sentinel does *not* protect you from

Stated plainly, because a guarantee you misunderstand is worse than one you don't have:

- **A mage that copies the prompt's worked example and edits a word.** The anti-echo canary
  matches that example's exact fingerprint, so a *verbatim* copy is rejected — a *modified*
  copy is not. This is deliberate: widening the fingerprint would shrink a false-positive
  rate already measured at 0 in 170 real verdicts while enlarging the evasion, and every
  past attempt in this codebase to "tighten" a check by widening an exclusion shipped a
  fail-open. The real protection is upstream: **between the markers the prompt shows a
  placeholder, never a valid verdict**, so there is nothing there worth copying. A mage that
  emits an altered copy of the example is not a parser failure — it is a **degraded seat**,
  indistinguishable from a mage that simply reasons badly, and no parser can catch that.
  Rotate the model; don't argue with it.
- **A verdict that is well-formed and worthless.** The sentinel guarantees the verdict came
  from *that mage, between its own markers*. It cannot tell you the reasoning behind it was
  any good.
- **Silence.** Watch `extraction_failures` in `magi-report.json`. If a seat's marker-omission
  rate climbs past ~10% of attempts, iterate that prompt or rotate that model — the answer is
  never to restore a heuristic that guesses. If a run dies before it can write a report, the
  same counts are printed to stderr, so the cause survives the run.

---

## Agents

| Agent | Codename | Lens | Personality |
|-------|----------|------|-------------|
| **Melchior** | Scientist | Technical rigor and correctness | Precise, evidence-based, favors proven solutions |
| **Balthasar** | Pragmatist | Practicality and maintainability | Grounded, trade-off oriented, advocates for the team |
| **Caspar** | Critic | Risk, edge cases, and failure modes | Adversarial by design, finds what others miss |

Those are the seats in the three code modes. In `general` mode the same three names take
the characters of the original MAGI, each with its own prompt in `skills/magi/agents/general/`:

| Agent | Codename | Lens | Personality |
|-------|----------|------|-------------|
| **Melchior** | Scientist | Logic, facts and evidence | What is true, how we know, how sure we can be |
| **Balthasar** | Guardian | Protection, risk and ethics | What could go wrong, who bears it, whether it can be undone |
| **Caspar** | Human | The person's values, intuition, the unconventional angle | The wildcard: argues for what the tidy answer leaves out |

---

## Installation

### From GitHub (for users)

```bash
# 1. Add this repo as a marketplace source
/plugin marketplace add BolivarTech/magi-claude

# 2. Install the plugin
/plugin install magi@bolivartech-plugins

# 3. Use it
/magi
```

To update after new versions are published:

```bash
/plugin marketplace update
```

### Local Development

```bash
# Option 1: Plugin flag
claude --plugin-dir /path/to/magi-claude

# Option 2: Symlink for auto-discovery (no flags needed)
mkdir -p .claude/skills
ln -s ../../skills/magi .claude/skills/magi
claude
```

Changes are picked up with `/reload-plugins` without restarting.

---

## Usage

Invoke with `/magi` or natural trigger phrases:

```
MAGI review this code
Give me three perspectives on this design
MAGI analysis of this problem
Ask the MAGI: should I take the job offer in Lisbon?
Call the MAGI (sonnet): is this refactor worth it?
```

**Choosing the model.** The mages run on Opus unless you name another model. Put it in
parentheses after MAGI, as in `call the MAGI (sonnet)` or `MAGI (haiku) review this`, or
say it in words ("use sonnet"). Claude then passes `--model sonnet` (or `haiku`, `opus`)
to the orchestrator, and the startup banner and the console's MODEL readout show which
model ran. Claude does not switch to a cheaper model on its own.

### Modes

| Mode | When to Use | Example |
|------|-------------|---------|
| `general` | Anything that is not about software: questions, decisions, plans, research, writing. Web access on by default | "Ask the MAGI whether I should lease or buy the car" |
| `code-review` | Reviewing code or diffs | "MAGI review this PR" |
| `design` | Evaluating architecture decisions | "MAGI analyze this migration plan" |
| `analysis` | Technical problem analysis, trade-offs | "MAGI should we use Redis or Postgres for this?" |

In `general` mode the reply is the verdict banner and its sections, followed by
`## Answer`: one reply written by Claude from the three mages' answers, with their
sources and with any dissent stated. Each mage's own full answer is in the script output
under `## Council Answers` and in `magi-report.json`.

**Web access and untrusted input.** A mage with web access is given WebSearch and WebFetch
and no other tool: it cannot read files or run commands. Web is off by default in the code
modes because a diff written by someone else can contain text that tries to steer a mage
into fetching things; turn it on there with `--web` only for input you trust.

### CLI (Direct Execution)

```bash
python skills/magi/scripts/run_magi.py <mode> <file_or_text> [--model opus] [--timeout 900] [--output-dir <dir>]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--model` | `opus` | LLM model for all agents (`opus`, `sonnet`, `haiku`) — Claude backend |
| `--ollama` | off | Run the open-weight trio through **`magi-rs`** (one model per mage, from `.magi/magi.toml`) instead of `claude -p`. Mutually exclusive with `--model`. See [`docs/ollama-backend.md`](docs/ollama-backend.md) |
| `--web` / `--no-web` | on in `general`, off elsewhere | Give the mages web search and page reading (and no other tool). Claude path only |
| `--brief` | — | What is already known about the person (file or text), sent only when you ask for it. Travels ahead of the request; the mages take it as true. See [Briefing the mages](#briefing-the-mages) |
| `--require` | `majority` | `unanimous` holds anything short of three plain approves as `HOLD -- VETO`; for actions that cannot be undone |
| `--ollama-init` | — | Initialise the project for `magi-rs` (`magi-rs init -w <cwd>`, creates `.magi/`) and exit |
| `--timeout` | `900` / `16820` | Per-agent timeout in seconds (`900` on the Claude path; `16820` with `--ollama`, where it also sets each mage's per-attempt budget) |
| `--output-dir` | auto | Directory for agent outputs (default: temp dir) |
| `--console` / `--no-console` | on (off with `MAGI_CONSOLE=0`, or under `CI`) | Open the [deliberation console](#deliberation-console) in the browser while the mages work |
| `-o`, `--out` | — | Redirect the human-readable verdict report to a file (suppressing it on stdout); on a write failure it warns and falls back to stdout so the verdict is never lost |

With `--ollama`, `general` runs as `analysis` with the original prompts and no web access
(the open-weight executor knows only the three original modes); the run says so on stderr
and records `requested_mode` in the report.

### Briefing the mages

The mages run as separate, headless processes. They see only the request, and they cannot
stop to ask a question while they work: nobody could answer, because the conversation
that launched them is waiting for the verdict. Without the facts, a mage fills the gap with
an assumption, and a wrong one can carry a whole verdict (for example, treating the
language of a country as a barrier for someone who is a native speaker).

So the facts can go in up front, when you ask for it. A brief is sent only on request:
add `(brief)` after MAGI (`call the MAGI (brief)`, or `call the MAGI (sonnet, brief)` with
a model), say "brief the MAGI", or tell Claude which facts to pass on. For a plain
`(brief)`, Claude writes what it already knows about you that could change the answer
(languages, country, job, skills, budget, choices already made); otherwise it sends what
you named. Without a request, no brief is sent. The brief travels ahead of the request
under the heading `KNOWN ABOUT THE PERSON`, and the general-mode mages are told to take it
as true.

Either way, when an answer depends on something nobody stated, a mage must name that
assumption and may not rate a finding that rests only on it above `warning`. After the
run, Claude checks the findings against what it knows about you, sets aside any that rest
on a false assumption, and offers to re-run with a brief that corrects it if those
findings drove the verdict.

### Deliberation console

Every run opens a live page on `127.0.0.1` drawn after the MAGI screen in the series:
BALTHASAR·2 above, CASPER·3 and MELCHIOR·1 below, joined by data links, with the appeal
(提訴) and resolution (決議) panels on either side.

- **Inside each unit:** its state (待機 standby, 審議中 deliberating, 再試行 retry, 回答
  answer received, 応答無 timeout, 障害 fault) and a run timer. While a mage works, the hex
  cells inside its unit show what it is actually doing, read live from the `claude` CLI's
  event stream. While it thinks, a light wanders across the cells and leaves a fading
  trail; while it writes, a light sweeps the cells row by row. A tool call grows a cyan
  cluster that pulses for as long as the tool really runs, then turns green when the
  result comes back. The tool's name shows on the unit's status line, with a running count.
- **Votes, as they land:** each mage's vote shows the moment its answer is validated: its
  verdict (承認 approve in green, 条件付 conditional in amber, 否定 reject in red), its
  confidence and its findings by severity. Click a unit to read its summary and findings.
- **Between the units:** the mages never see each other's work, so nothing travels between
  them: the links stay dark and read 隔離 ISOLATED. Once two votes are in, their link shows
  how that pair voted: 同調 CONCUR (same verdict), 部分同調 PARTIAL (both on the approve
  side), 相違 DISSENT (opposite sides) or 断線 SEVERED (one of them failed).
- **Tally and resolution:** when all votes are in, each unit hands its vote down a conduit
  to the MAGI seal (集計中 TALLYING), then the 決議 panel and a full-width banner show the
  outcome (承認, 条件付承認 or 否決), the consensus label and its confidence. The counting
  itself takes milliseconds; the tally animation lasts about two and a half seconds so the
  step can be seen.
- **Findings and log:** the findings panel lists every finding in full, worst first, and
  scrolls; click one to open its mage. An event log runs along the bottom.

The run also writes `magi-console.html` into the output directory. It is the same page
with the whole run embedded, and it replays the deliberation without a server, so you can
open it later or on another machine.

To see the console without running the mages (no agents, no cost), play the demo:

```bash
python skills/magi/scripts/magi_console.py --demo
```

The console is on by default. `--no-console` turns it off for one run and
`MAGI_CONSOLE=0` turns it off for every run. When a `CI` variable is set (as CI services
do), it stays off unless `MAGI_CONSOLE=1` or `--console` asks for it.
`MAGI_CONSOLE_NO_BROWSER=1` serves the page without opening a browser, and
`MAGI_CONSOLE_PORT` fixes the port. The console only displays the run: if it cannot
start, the run continues without it, and when no page is open the run does not wait
for one.

---

## magi-lite skill

The plugin launches three separate model calls, which is the point of it and also its
cost. [`standalone/magi-lite/SKILL.md`](standalone/magi-lite/SKILL.md) is a separate,
single-file skill for when that is too much, and for Claude apps that cannot run the
plugin's scripts. Claude takes the three positions inside one reply, shows them in a
short council block (120 words at most) and then answers normally. No sub-agents, no
scripts, no extra model calls.

Its cost is fixed: about 515 tokens for the skill file plus about 180 for the council
block. A reply therefore stays within twice the cost of a plain one whenever the plain
exchange would be about 695 tokens or more, roughly a 450-word answer; smaller requests
are the ones the skill's own gate answers without the council. Check the numbers with:

```bash
python tools/measure_lite_overhead.py
```

To install it, build the archive and upload it as a skill in the Claude app's settings,
or copy the folder into `~/.claude/skills/` for Claude Code:

```bash
make skill-zip   # writes dist/magi-lite.zip
```

The three positions come from one model in one pass, so they are less independent than
the plugin's three separate runs. Use the plugin when the decision matters.

**Using both.** A skill uploaded in the Claude app is also available in Claude Code, so
with the plugin installed both are loaded there. Their descriptions keep them apart: a
plain "MAGI" or "ask the MAGI" goes to the plugin, and only "MAGI lite" or "quick MAGI"
goes to the lite skill. Where the plugin is not installed, the lite skill answers to
those lite phrases or to `/magi-lite`. To choose explicitly, type `/magi:magi` for the
full council or `/magi-lite` for the single-reply one.

---

## How It Works

```
User input
  |
  v
SKILL.md (complexity gate + mode detection)
  |
  v
run_magi.py launches 3x claude -p (parallel, async)
  |               |               |
  v               v               v
Melchior        Balthasar       Caspar
(Scientist)     (Pragmatist)    (Critic)
  |               |               |
  v               v               v
parse_agent_output.py (extract the verdict: Claude envelope, or bare/fenced content)
  |               |               |
  v               v               v
validate.load_agent_output() (schema validation)
  |
  v
consensus.determine_consensus() (weight-based scoring)
  |
  v
reporting.format_report() (banner + markdown report)
```

### Step by Step

1. **Complexity gate** — Simple questions are answered directly without invoking three agents.
2. **Parallel dispatch** — Three sub-agents run concurrently via `asyncio` + `claude -p`, each with a distinct system prompt written to a temp file.
3. **Independent analysis** — Each agent evaluates the same input through its unique lens and produces a structured JSON verdict.
4. **Validation** — Each agent's output is parsed and validated against the [agent JSON schema](#agent-json-schema).
5. **Weight-based vote** — The consensus engine computes a weighted score, deduplicates findings, and generates a consensus report.

### Consensus Rules

Verdicts are weighted: `approve = 1`, `conditional = 0.5`, `reject = -1`.

```
score = sum(weight[verdict] for each agent) / num_agents
```

| Score | Consensus |
|-------|-----------|
| 1.0 (unanimous approve) | **STRONG GO** |
| -1.0 (unanimous reject) | **STRONG NO-GO** |
| > 0 with conditionals | **GO WITH CAVEATS** |
| > 0 without conditionals | **GO (N-M)** |
| <= 0 | **HOLD (N-M)** |

Labels are dynamic: `(N-M)` reflects the actual majority/minority split (e.g., `GO (2-1)` or `HOLD (1-1)` in degraded mode).

### Confidence Formula

```
weight_factor = (abs(score) + 1) / 2    # symmetric for approve and reject
base_confidence = sum(majority_confidence) / num_agents
confidence = base_confidence * weight_factor
```

Using `abs(score)` ensures that both unanimous approve and unanimous reject produce high confidence. At `score = 0` (exact tie), confidence is halved — appropriate for an undecided split.

### Output Example

```
+==================================================+
|          MAGI SYSTEM -- VERDICT                  |
+==================================================+
|  Melchior (Scientist):   APPROVE (90%)           |
|  Balthasar (Pragmatist): CONDITIONAL (85%)       |
|  Caspar (Critic):        REJECT (78%)            |
+==================================================+
|  CONSENSUS: GO WITH CAVEATS                      |
+==================================================+

## Key Findings
[!!!] **[CRITICAL]** SQL injection in query builder _(from melchior, caspar)_
[!!]  **[WARNING]**  Missing retry logic for API calls _(from balthasar)_
[i]   **[INFO]**     Consider adding request timeout _(from caspar)_

## Dissenting Opinion
**Caspar (Critic)**: Risk of data loss outweighs shipping speed...

## Conditions for Approval
- **Balthasar**: Add integration tests before merge

## Recommended Actions
- **Melchior** (Scientist): Fix SQL injection, add parameterized queries
- **Balthasar** (Pragmatist): Ship after adding integration tests
- **Caspar** (Critic): Rework query layer before proceeding
```

### Degraded Mode

When an agent fails (timeout, parse error, validation error):
- Warning printed to stderr identifying the failed agent and reason
- Synthesis proceeds if >= 2 agents succeeded
- Report flagged with `"degraded": true` and `"failed_agents": [...]`

### Fallback Mode

When `claude -p` is unavailable, the skill simulates all three perspectives sequentially within a single response, with **Caspar first** to reduce anchoring bias.

---

## Agent JSON Schema

All agents must produce output matching this schema:

```json
{
  "agent": "melchior | balthasar | caspar",
  "verdict": "approve | reject | conditional",
  "confidence": 0.0-1.0,
  "summary": "One-line verdict summary",
  "reasoning": "Detailed analysis (2-5 paragraphs)",
  "findings": [
    {
      "severity": "critical | warning | info",
      "title": "Short title (non-empty)",
      "detail": "Explanation"
    }
  ],
  "recommendation": "What this agent recommends"
}
```

---

## Project Structure

```
.claude-plugin/
  plugin.json                 -- Plugin manifest (name, version, author, repository)
  marketplace.json            -- Local marketplace config for development
skills/magi/
  SKILL.md                    -- Orchestrator (mode detection, model selection, workflow, fallback)
  agents/
    melchior.md               -- Scientist system prompt
    balthasar.md              -- Pragmatist system prompt
    caspar.md                 -- Critic system prompt (adversarial by design)
    general/                  -- General-mode prompts: Scientist, Guardian, Human
  console/
    index.html                -- Deliberation console page (live and replay)
  references/
    output-format.md          -- Report format rules, native and fallback paths
  scripts/
    __init__.py               -- Python package marker
    run_magi.py               -- Async orchestrator with --model flag
    synthesize.py             -- Facade: re-exports from validate, consensus, reporting
    validate.py               -- ValidationError + load_agent_output schema validation
    consensus.py              -- VERDICT_WEIGHT + determine_consensus (weight-based scoring)
    reporting.py              -- AGENT_TITLES + format_banner + format_report (ASCII)
    parse_agent_output.py     -- transport unwrap + verdict extraction between the markers
    magi_console.py           -- Deliberation console: localhost server, event stream, replay file
tests/
  test_synthesize.py          -- validation, consensus, confidence, dedup, labels
  test_verdict_markers.py     -- the sentinel: extraction, both marker predicates, hypothesis
  test_parse_agent_output.py  -- transport envelopes, the delimited block, fail-closed paths
  test_prompt_guard.py        -- the installation-time guard and its dry run
  test_run_magi.py            -- args, orchestration, retry feedback, telemetry
  test_general_mode.py        -- general mode, web tools, unanimity, the lite skill
standalone/
  magi-lite/SKILL.md          -- Single-file lightweight skill (not loaded by the plugin)
tools/
  measure_lite_overhead.py    -- Token budget check for magi-lite
docs/
  MAGI-System-Documentation.md  -- Full technical reference (Spanish)
pyproject.toml                -- Python >= 3.12, dual license, dev deps, tool config
conftest.py                   -- tdd-guard pytest plugin + sys.path setup
Makefile                      -- verify, test, lint, format, typecheck targets
```

### Module Architecture

The synthesis engine is split into focused, single-responsibility modules:

| Module | Responsibility | Key Exports |
|--------|---------------|-------------|
| `validate.py` | Schema validation | `ValidationError`, `load_agent_output` |
| `consensus.py` | Weight-based scoring | `VERDICT_WEIGHT`, `determine_consensus` |
| `reporting.py` | ASCII banner + markdown report | `format_banner`, `format_report` |
| `synthesize.py` | Facade (re-exports all above) | All public symbols |

**Import convention:** Always import from `synthesize` (the facade), not directly from sub-modules:

```python
from synthesize import load_agent_output, determine_consensus, format_report
```

---

## Running Tests

```bash
# All tests (994)
python -m pytest tests/ -v

# Full verification (tests + lint + format + types)
make verify

# Individual checks
make test        # pytest
make lint        # ruff check
make format      # ruff format --check
make typecheck   # mypy
```

---

## Requirements

| Component | Required | Notes |
|-----------|----------|-------|
| Claude Code CLI (`claude -p`) | For parallel mode | Fallback available without it |
| Python 3.12+ | Yes | Uses `asyncio`, `dict[str, Any]` syntax |
| [`uv`](https://docs.astral.sh/uv/) | **To develop** (not to use) | Every `make` target runs through `uv run`, so the toolchain comes from `uv.lock` instead of from whichever venv is active. Using the plugin needs none of this. |

### Dev Dependencies

```bash
uv sync          # installs the toolchain pinned in uv.lock
make verify      # lockcheck + tests + ruff check + ruff format --check + mypy
```

**`uv` is required for every `make` target** (each one runs through `uv run`). That is
deliberate: with a bare `pip install`, the toolchain you get depends on which venv is
active, and two unpinned toolchains gave *opposite verdicts on the same code* — `mypy`
1.x reports a `no-any-return` that 2.x does not. A gate that answers differently
depending on which shell you are in is not a gate. `uv sync` also brings in `hypothesis`,
which the property-based tests need.

---

## License

Dual licensed under [MIT](LICENSE) OR [Apache-2.0](LICENSE-APACHE), at your option.

---

## Credits

The MAGI concept originates from [*Neon Genesis Evangelion*](https://en.wikipedia.org/wiki/Neon_Genesis_Evangelion) (1995) by Hideaki Anno / Gainax. The three supercomputers — Melchior, Balthasar, and Caspar — govern critical decisions through structured consensus, each embodying a different facet of their creator Dr. Naoko Akagi.

This plugin is a creative adaptation of that multi-perspective decision-making philosophy for software engineering, where the three "facets" become three analytical lenses: technical rigor, pragmatism, and adversarial risk assessment.
