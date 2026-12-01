# agentic-portfolio-allocation

Agentic trading thesis system: state an investment thesis in plain language and get back a
reviewed, risk-limited trade ticket. See [`plan.md`](plan.md) for the design.

The system checks execution quality, not whether the thesis is right.

## Setup

```sh
uv sync
uv run thesis          # Textual TUI
```

## Development

```sh
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
```

## Layout

```text
config/risk.toml          versioned hard risk limits and execution switch
src/thesis_system/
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
