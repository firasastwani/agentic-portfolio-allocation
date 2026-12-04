# agentic-portfolio-allocation

Agentic trading thesis system: state an investment thesis in plain language and get back a
reviewed, risk-limited trade ticket. See [`plan.md`](plan.md) for the design.

The system checks execution quality, not whether the thesis is right.

## Setup

```sh
uv sync
cp .env.example .env   # fill in Webull and LLM provider keys
uv run webull-check    # read-only: authenticates and counts accounts
uv run thesis          # Textual TUI
```

Models are chosen per agent in `config/app.toml` as LangChain `"provider:model"` strings.
Hard risk limits and the execution switch live in `config/risk.toml`.

The structured thesis parser extracts and validates the ticker universe before collection. The
current market-data collector supports one ticker per run; an ambiguous or multi-ticker thesis
fails closed with a clarification request.

## Development

Run the worker integration offline with
`THESIS_TEST_DOCKER=1 uv run --offline pytest -q tests/test_generalization_worker.py`.
It uses a simulated author and a temporary registry. An explicit maintenance invocation
with `thesis --generalize-once WORKSPACE` uses the configured author and processes at most
one eligible job. Independent reference cases must already exist for the specialized tool
and its deterministic foundation ID in `quant_tools/reference_cases/`.

`thesis --monitor-price WORKSPACE OBSERVATION.json` checks one local price observation.
Provide the reviewed `ticket_id`, its `ticket_hash`, a timezone-aware `opened_at` and
`position_state: "manual_open"`. Submit this once to record the manual opening. Include
`entry.price` (actual per-unit premium) and `entry.iv` (decimal volatility) at opening
when the ticket has premium-loss or IV-change rules. Subsequent calls for that opening
may omit `entry`. Supply a normalized `snapshot` to evaluate it. Close by sending the
same identifiers with `position_state: "closed"` and an explicit `closed_at`. A new
opening after that time gets its own rule notices.

The JSON result includes status, reasons and newly triggered notices. Target, invalidation
and scale-out compare the instrument bid inclusively. Premium loss uses a fraction of
the paid premium. IV change is the absolute difference in decimal IV (0.10 means ten
volatility points). Expiry and earnings windows use calendar days, including day zero.
For earnings rules provide `next_earnings` and `earnings_as_of` verified during the
current regular session. SQLite records health and first triggers per opening and level.
Later checks repair missing notice files in `journal/reviews/` from those records.

Batch review reads all explicitly open positions from SQLite. Enter `review` in the TUI or
run `thesis --review-open WORKSPACE`. For a scheduler invocation, use
`thesis --monitor-tick WORKSPACE`. Each call checks whether the current regular XNYS session
has an unprocessed 15-minute window. The first call within that window runs the review.

Supply `WORKSPACE/monitor-inputs/<ticket_hash>.json` for each open position. The envelope
contains the normalized `snapshot` and optional `earnings` with `ticker`, ISO `event_date`,
timezone-aware `as_of`, and `source_url`. Supply the URL of the source that reported the
date. The monitor checks input provenance and freshness locally. Health records appear in
`journal/monitor/`, and individual exit notices in `journal/reviews/`. A missing or stale
input gets a per-ticket health result. Use `--review-open` to retry immediately after updating it.

To check a previously reviewed recommendation for dated invalidation conditions, enter
`review due` in the TUI, or run `uv run --offline thesis --review-due .replay-workspace`
against an existing replay workspace. Each new reminder is recorded locally in the audit
log and under `journal/reviews/`. The standalone command does not open a broker connection.

Run a synthetic case with the normal interactive shell and a separate local journal:

```sh
uv run --offline thesis --replay tests/fixtures/replay/thin_chain.json
```

Press Enter on the prefilled thesis, enter `confirm` after checking the claim, and enter
`approve` or `reject` to record the review. The fixture includes a zero-open-interest option
and contradictory earnings evidence. The expected outcome is wait. Replay writes its records
under `.replay-workspace/` and uses local substitutes for the model and provider clients.

For the positive control, use `tests/fixtures/replay/supported_shares.json` with the same
command. Its primary-source evidence and comparison are **synthetic recorded responses**.
The expected draft is five DEMO shares, with a limit of 100 and a policy loss of 151
including fees. Approval ends in `not_placed`. A separate Docker integration test exercises
actual tool execution and promotion using a nonfinancial fixture:

```sh
THESIS_TEST_DOCKER=1 uv run --offline pytest -q tests/test_quant_lifecycle.py
```

```sh
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
```

## Reviewing a vertical debit spread

A vertical draft specifies one purchased contract and one written contract per unit,
with the same underlying, right, expiry and multiplier. The net debit limit uses the
long ask less the short bid. Risk policy v4 reserves a configurable USD 1 per leg per
unit for fees. Calibrate this allowance to the applicable charges before live use.
The maximum modeled expiration loss is the package debit times the multiplier and
reviewed units, plus those fees. Both legs must pass liquidity and freshness checks.
Approval expires at the earlier quote deadline or session close and records
`not_placed`. The position monitor currently supports shares and single long options.

Verticals require a comparison tool with a local promotion receipt covering independent
call and put vertical holdouts. A legacy receipt requires a newly gated promotion to
qualify. The offline Docker replay uses synthetic quotes and a simulated author.

## Layout

```text
config/risk.toml          versioned hard risk limits and execution switch
config/app.toml           Webull region, per-agent model tiers
src/thesis_system/
  brokers/webull.py       official Webull SDK clients and credentials
  models.py               provider-agnostic chat models per agent
  domain/                 thesis/claim schema, ticket, objections, decision
  agents/                 one LangGraph node per agent
  graph/                  run state and graph wiring
  quant/                  tool registry, Docker sandbox, testing gate (infrastructure only)
  risk.py                 hard limits (orchestrator only)
  storage.py              SQLite: records, tickets, approvals, append-only audit log
  workspace.py            private workspace and memory.md
  tui.py                  chat shell
quant_tools/              agent-built tool library, index, and reference cases
workspace/                personal data (gitignored; its own private repo)
```

### Thesis chats

Enter a thesis in the composer. When a clarification question appears, answer it directly.
The parser accepts up to six rounds per revision and 4,000 characters per reply. Review the
assembled thesis and its claims, then enter `confirm` or use `/edit` to load the draft into the composer.
The active response streams the wording of clarification questions and the assembled draft.
A group of questions accepts one reply addressing all requested details.
Escape or `/cancel` stops the draft at the next provider event. Use `/retry` to restart an
unfinished parse. Structured work shows the current stage.

Use Ctrl+N or `/new` for a fresh chat. Ctrl+R, `/switch`, or `/resume` opens saved chats.
Type in the picker to filter by title or transcript, then use Down and Enter to select one.
Unsent drafts now persist across restarts. Use `/rename TITLE`, `/archive`, or `/delete` to
manage the active chat. Ctrl+B forks the latest resumable graph state into a new branch; the
original chat and its audit history remain unchanged. You can switch and compose while another chat
is running. One turn runs at a time. Replay tickets retain their existing
`resume <thesis-id>` validation step. The status line shows provider-reported token
totals for the selected chat. Partial totals show the number of reporting requests, and
`/status` prints the full breakdown in narrow terminals. F1 or `/help` lists controls.
