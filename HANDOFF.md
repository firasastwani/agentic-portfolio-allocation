# Development handoff

## Purpose and source of truth

This repository is a thesis-to-trade system: the user supplies an investment thesis and the system
collects current evidence, compares eligible instruments, criticizes the proposal, and produces a
human-approved ticket. It must be opinionated when current evidence supports a conclusion, but it
never guarantees returns or autonomously places a trade.

Read these first:

1. [`plan.md`](plan.md) is the complete product and safety design. It is the source of truth when
   implementation questions arise.
2. [`prompts.md`](prompts.md) contains versioned LLM-role templates and boundaries.
3. This file records the implemented state and the recommended next work.

## Non-negotiable design decisions

- LangGraph is a deterministic orchestration layer. The graph—not an LLM prompt—defines the node
  order, parallelism, human gate, and execution path.
- Prompts provide role, evidence, freshness, and output rules. They do **not** repeat graph routing
  or tool inventories. Actual tool schemas are bound by host code at invocation time.
- Current market facts must come from a timestamped source retrieved during the run; model training
  knowledge is never evidence for prices, corporate status, earnings, macro conditions, news, or
  holdings.
- Risk limits, market-data validation, approvals, order placement, audit writes, and execution
  controls remain human-written code. No model output can override them.
- Execution stays disabled. Approval is persisted in SQLite and bound to ticket content, never
  inferred from LangGraph state or an interrupt resume.
- Quantitative formulas are not hand-written. The quant agent creates and gates every saved quant
  tool. Human-written code provides only the registry, gate, sandbox, and related infrastructure.

## What is complete

### Application foundation

- Python/uv project with pytest, Ruff, mypy, LangGraph/LangChain, SQLite store, Textual shell,
  hard-risk configuration, and graph skeleton.
- Per-agent OpenAI model tiers are configured in [`config/app.toml`](config/app.toml). Model use is
  still not wired into the agent nodes.
- The graph shape is in [`src/thesis_system/graph/build.py`](src/thesis_system/graph/build.py):
  parse → parallel read-only nodes → quant → critic → decision → ticket → human gate → execution.

### Prompt architecture

- [`prompts.md`](prompts.md) contains shared freshness/provenance rules and role prompts for all
  agents.
- The quant prompt supports two modes:
  - normal analysis: selected metadata/contracts and structured tool results only;
  - tool construction/repair: bounded source for explicitly selected, direct dependencies.

### Market-data foundation

- The official Webull SDK adapter lives in
  [`src/thesis_system/market_data/webull.py`](src/thesis_system/market_data/webull.py).
- Real account access was smoke-tested read-only:
  - live stock snapshot works;
  - historical daily bars work;
  - option contract discovery works;
  - live option snapshots contain `imp_vol`, delta, gamma, theta, and vega.
- Normalized types and provenance are in
  [`src/thesis_system/domain/market.py`](src/thesis_system/domain/market.py).
- Historical requests are cache-first via DuckDB plus Parquet export in
  [`src/thesis_system/market_data/cache.py`](src/thesis_system/market_data/cache.py). Partial
  coverage is handled: if 2025 is cached and 2024–2025 is requested, only the uncovered 2024 range
  is fetched.
- Live snapshots are immutable JSON archives in `workspace/snapshots/market/` via
  [`src/thesis_system/market_data/snapshots.py`](src/thesis_system/market_data/snapshots.py).
- The deterministic validation gate is in
  [`src/thesis_system/market_data/validation.py`](src/thesis_system/market_data/validation.py).
  It detects stale pricing data, locked/crossed or zero bids, low/missing OI, excessive option
  spreads, and second-source mismatch.
- At the last live check, market-closed AAPL data passed *analysis* validation with the expected
  `market_closed` warning. Eighteen of twenty sampled options passed; stale/locked contracts were
  excluded. Market-closed data correctly fails *pricing* validation.

Important current market-data limitations:

- The graph's `market_data` node is still a stub. The adapter and validator are not yet wired into
  a LangGraph run.
- The adapter accepts an explicit option-symbol list. Full-chain discovery, liquidity filtering,
  and candidate selection are still needed.
- The second price source is undecided. `require_secondary_confirmation = false` is a temporary
  setting in [`config/app.toml`](config/app.toml). Re-enable it before data can feed a live
  recommendation.
- Market-hours/calendar detection is not yet implemented. The validator takes `market_is_open` as
  an explicit input.

### Quant-library infrastructure

- Library tiers exist at `quant_tools/library/general/` and
  `quant_tools/library/specialized/`; generated candidates use the gitignored
  `quant_tools/scratch/` area.
- [`src/thesis_system/quant/registry.py`](src/thesis_system/quant/registry.py) reads TOML metadata
  from a saved tool's module docstring without importing the module. It computes a content hash,
  searches metadata, and can regenerate [`quant_tools/INDEX.md`](quant_tools/INDEX.md).
- The registry emits a minimal `ToolContextPacket` for normal analysis. It never provides an entire
  library or tool source by default.
- For authoring/repair, `build_context_packet()` supplies source for up to three explicitly selected
  dependencies (24,000 total characters), checks their content hashes, rejects demoted tools, and
  confines paths to the declared suite. The sandbox must mount those selected dependencies read-only.
- General tools are a validated starting point, not a cap on specialized analysis. A specialized
  tool may add the full problem-specific methodology required by the current case.
- `plan_specialization()` searches for a general foundation. If none matches, it returns
  `specialize_then_generalize`: build, gate, and use the specialized tool for the immediate
  request, mark it `pending_generalization`, then develop the reusable foundation afterward.
- [`src/thesis_system/quant/generalization.py`](src/thesis_system/quant/generalization.py) provides
  a durable SQLite-backed follow-up task (`generalization_task`) and audit event. The future quant
  coordinator must call `enqueue_after_use()` only after persisting the first specialized result.

Important current quant limitations:

- [`src/thesis_system/agents/quant.py`](src/thesis_system/agents/quant.py) is still a stub.
- The Docker sandbox runner and testing gate are deliberately still `NotImplemented` in
  [`sandbox.py`](src/thesis_system/quant/sandbox.py) and [`gate.py`](src/thesis_system/quant/gate.py).
- There are no saved quantitative tools yet, by design. Do not add human-written Black–Scholes,
  Greeks, volatility, sizing, or payoff implementations.
- There is no background generalization worker yet; only the durable queue and protocol exist.

## Recommended implementation order

### 1. Finish the market-data boundary

This is the immediate next task. Do not feed market data to quant or LLM reasoning before this is
done.

1. Implement US market-calendar/session detection and pass `market_is_open` plus request purpose
   (`analysis` or `pricing`) to the validation gate.
2. Build full option-chain discovery from Webull contracts, batch live option snapshots in groups
   of 20, then apply deterministic liquidity filters before passing candidates downstream.
3. Create a provider-neutral second-price-source interface. Select and add the actual free source,
   then set `require_secondary_confirmation = true`.
4. Persist a validation report and rejected-contract reasons with every market snapshot.
5. Replace the stub market-data graph node with this adapter → validation → persistence pipeline.
6. Add frozen fixtures for stale chains, underlying/chain disagreement, crossed markets, and thin
   chains. A stale or inconsistent pricing snapshot must halt the run with an explanation.

### 2. Build the quant execution infrastructure

1. Implement the Docker sandbox: no network, no credentials, non-root, read-only root and inputs,
   controlled scratch output, resource limits, and schema-validated JSON output.
2. Implement the mandatory gate: reference cases, property tests, external cross-check hooks,
   canonical agreement, mutation/coverage, determinism, static allowlist checks, and provenance.
3. Implement the save/promote operation: scratch candidate → gate → correct tier → generated index
   → `unreviewed` status → canonical replacement audit.
4. Implement the quant coordinator node: registry search → small context packet → structured tool
   invocation; for construction use bounded selected dependency source; persist tool-run results.
5. Have the agent create and gate the bootstrap tools in the plan's order: Black–Scholes/
   Greeks, IV solver, realized volatility, payoff/break-even, instrument comparison, then a
   binomial tree. The agent, not a human, writes these tools.
6. After a pending specialized tool is used, enqueue its generalization task. Add a worker that
   builds/gates the general foundation and refactors/retests the specialized tool afterward.

### 3. Implement evidence and context agents

1. Wire the thesis parser to an LLM with structured `Thesis` output and claim-edit flow.
2. Implement research on primary sources (SEC/earnings/Form 4) with traceable `ResearchEvidence`.
3. Implement macro (FRED/current sources) and read-only portfolio context.
4. Ensure all agent inputs are typed IDs/records, not unbounded message history or raw provider
   payloads.

### 4. Implement decision workflow and ticket

1. Critic creates the full objection ledger.
2. Decision disposes of every objection with citations and deterministic fatal/material hooks.
3. Render/persist the full ticket, comparison table, provenance, and journal entry.
4. Add planted-flaw, direction-flip, and rubber-stamp evaluations before recommend-only use.

### 5. Only later: execution

Keep execution disabled until the recommend-only rollout, journal, alert monitor, approval binding,
gateway, idempotency, kill switch, limit walk, and fill reconciliation are all tested.

## Working conventions

- Never place credentials, broker tokens, account values, or raw personal data in prompts, logs,
  tests, source control, or agent-written sandbox inputs.
- Use `apply_patch` for repository edits. Preserve unrelated user changes in the dirty tree.
- Use `uv run pytest`, `uv run ruff check .`, and `uv run mypy src tests` before handoff.
- `workspace/` is private and gitignored. It now contains genuine archived AAPL market snapshots
  and the historical cache from smoke tests; do not commit it.
- Keep all Webull calls read-only unless and until Phase 7 execution work is explicitly requested.
- Update this document and the relevant plan/prompt version whenever an architectural decision
  changes.

## Current verification baseline

At this handoff, the full local suite passes:

```sh
uv run pytest          # 42 tests
uv run ruff check .
uv run mypy src tests
```
