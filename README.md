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

```sh
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
```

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
