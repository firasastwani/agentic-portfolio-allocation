# Agentic Portfolio Allocation — Initial Plan

## 1. Product definition

Build a personal, chat-first portfolio-management tool that can research, analyze, recommend, and eventually execute portfolio changes through Webull. It supports both long-term strategic allocation and user-directed tactical analysis.

The product is deliberately **user-directed**: it may act only in response to a direct user instruction in the current interaction. It will not autonomously trade, rebalance, or act on alerts.

The initial interface is a terminal user interface (TUI). The assistant can also create local, user-requested artifacts—such as Markdown investment memos, allocation reports, and trade-plan files—for inspection outside the TUI.

## 2. Guiding principles

- **Agentic interpretation; deterministic finance.** Agents coordinate work, interpret requests, and synthesize research. Code—not an LLM—calculates portfolio analytics, optimization, limits, and orders.
- **Recommendation before execution.** All changes begin as a reviewable proposal. Live orders require explicit confirmation of the exact proposed trade plan.
- **Evidence and reproducibility.** Persist the market-data snapshot, research sources, assumptions, model parameters, constraints, and outputs supporting every proposal.
- **Broker independence.** The application interacts through a broker interface. A paper broker is the first implementation; Webull becomes one adapter when developer credentials are available.
- **Broad asset model, staged capability.** Model all Webull-tradable instruments generically, but only enable an asset class for recommendations/execution when its data, analytics, and risk rules are implemented.
- **Conservative public research.** Use public web/news sources with explicit source-selection, citation, recency, corroboration, and uncertainty rules. Treat unverified claims as hypotheses, never as facts.



## 3. Scope and non-goals

### In scope

- Holdings and cash analysis
- Strategic allocation and periodic-rebalance proposals
- User-view-driven tactical analysis (for example, a macro thesis)
- Stocks and ETFs as the first fully supported instruments
- A generic path to options, crypto, and other Webull-supported instruments
- Public-web/news research with source attribution
- Paper execution, then live execution through Webull
- Local Markdown/CSV/JSON report output at the user's request

### Out of scope for the first implementation

- Autonomous monitoring or trading
- A graphical web dashboard
- Tax-loss harvesting or tax-aware optimization (preserve tax-lot data architecture now)
- Claims of personalized regulated investment advice or performance guarantees
- Treating sentiment as a standalone trading signal without corroborating evidence



## 4. Target architecture

```text
TUI chat session
    |
    v
Intent router / orchestrator
    |
    +-- Portfolio service -------- positions, cash, lots, exposures
    +-- Market-data service ------- quotes, bars, reference data
    +-- Research service ---------- curated public-web/news retrieval
    +-- Quant engine ------------- risk, scenarios, optimization
    +-- Policy & risk service ----- constraints and pre-trade validation
    +-- Report service ------------ Markdown / CSV / JSON artifacts
    +-- Execution gateway --------- paper broker -> Webull adapter
    |
    v
PostgreSQL + append-only audit/event records
```



### Recommended implementation stack

- Python for the domain services, quantitative work, and Google ADK integration
- Google ADK for the root orchestrator and specialist-agent delegation
- PostgreSQL for durable state, proposals, approvals, and audit records
- A Python TUI framework (for example, Textual) for chat and proposal review
- Markdown as the default human-readable report format; JSON/CSV for machine-readable exports

The transport and UI should remain thin. Domain services must be independently callable and testable without an LLM, ADK, Webull, or a TUI.

## 5. Domain model

Core records:


| Record                             | Purpose                                                                                                    |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `investment_policy`                | Versioned objectives, risk limits, eligible assets, allocation bands, cash reserve, and rebalancing rules. |
| `instrument`                       | Symbol, exchange, asset class, currency, trading rules, and supported capabilities.                        |
| `account` / `position` / `tax_lot` | Brokerage state, quantities, cost basis, cash, and eventual tax-aware extension points.                    |
| `market_snapshot`                  | Time-stamped quotes, history, and metadata used by a calculation.                                          |
| `research_evidence`                | Sources, retrieval timestamps, summaries, claims, and confidence labels.                                   |
| `proposal`                         | Allocation recommendation, assumptions, model inputs/outputs, rationale, warnings, and status.             |
| `trade_plan`                       | Concrete orders, estimated costs, pre-trade checks, and approval state.                                    |
| `execution_event`                  | Broker request, idempotency key, broker order ID, fill/update, and reconciliation result.                  |
| `audit_event`                      | Immutable record of user instruction, tool calls, decisions, approvals, and failures.                      |




## 6. Asset-class capability model

Instruments have a common interface but asset-class-specific capabilities and controls.


| Asset class                  | First capability                     | Prerequisites before execution                                                                             |
| ---------------------------- | ------------------------------------ | ---------------------------------------------------------------------------------------------------------- |
| Stocks / ETFs                | Full support in first usable release | Prices, trading calendar, fractional-share rules, concentration/liquidity limits.                          |
| Options                      | Architecture only initially          | Contract metadata, greeks, expiry/exercise risk, strategy-level exposure, options-specific order controls. |
| Crypto                       | Architecture only initially          | 24/7 market handling, custody/transfer constraints, volatility and sizing controls.                        |
| Fixed income / funds / other | Architecture only initially          | Reliable reference data and asset-specific risk/valuation rules.                                           |


An unsupported instrument must result in a clear explanation and a no-trade outcome, not an approximation using stock logic.

## 7. Per-user conversational memory

Each user has a simple, human-readable `memory.md` in their user workspace folder. It provides the durable continuity of a single long-lived chat: stable goals and preferences do not need to be re-established in every session, while the full chat history can remain compact.

Suggested local layout:

```text
data/users/<user-id>/
    memory.md                 # editable conversational memory
    reports/                  # user-requested Markdown/CSV/JSON outputs
    conversations/            # raw conversation/event records
```

`memory.md` is intentionally readable and directly editable by the user. The agent may propose and apply focused updates after a relevant interaction, recording the source conversation/event identifier and update time in the document. It must preserve the user's content, avoid rewriting unrelated sections, and tell the user when it changes a durable preference, thesis, or decision summary.

### Memory contract

`memory.md` may contain:

- Stable investment goals, horizon, preferences, and communication style.
- Preferred strategies, instruments, watchlists, and research interests.
- Active user theses, including their status, review date, and linked reports.
- Open questions and concise summaries of decisions made in prior conversations.
- References to the active structured investment-policy version and generated artifacts.

`memory.md` must not be used as the authority for:

- Current holdings, cash, positions, prices, buying power, tax lots, or market status.
- Binding portfolio limits or policy rules.
- An approval to execute, an open order, a fill, or any broker status.
- Credentials, API keys, tokens, or other secrets.

Those facts always come from the authoritative portfolio, policy, market-data, and execution services at the time of analysis or execution.

### Context assembly

Before each agent turn, a `MemoryService` assembles a bounded context packet:

1. System safety rules and tool permissions.
2. Relevant excerpts from the user's `memory.md`.
3. The active policy identifier and a compact policy summary.
4. Recent messages plus a layered summary of older conversation when available.
5. The current user request.

The service selects relevant sections rather than blindly injecting the entire file. For a material recommendation or any trade plan, the workflow additionally fetches fresh structured portfolio and market data; it never relies on remembered values.

### Initial `memory.md` template

```md
# Investor Memory

## Stable preferences
- Objective:
- Investment horizon:
- Preferred strategy and instruments:
- Risk/communication preferences:

## Current policy reference
- Active policy version:
- Execution mode: direct instruction and explicit confirmation only

## Active theses and open questions
- Thesis:
  - Status:
  - Last reviewed:
  - Linked report:

## Recent decisions
- YYYY-MM-DD: Decision summary. Source: conversation/event ID.
```

The user can inspect or edit this file at any time through the filesystem; the TUI should additionally support `memory show`, `memory edit`, and `memory history` commands. The system must parse and preserve unrecognized user-authored sections.

## 8. Agent and tool design

Keep agents few, narrow, and accountable.

1. **Orchestrator**: identifies the user's intent, determines required specialists, asks for essential missing information, and assembles the final response. It cannot directly submit orders.
2. **Portfolio-data specialist**: retrieves holdings, cash, positions, exposures, and portfolio history.
3. **Research specialist**: gathers public evidence under a fixed research protocol; returns source-backed claims, counterevidence, dates, and confidence—not a trading decision.
4. **Quant specialist**: invokes deterministic analytics for return/risk estimates, scenario analysis, Black–Litterman views, optimization, and trade construction.
5. **Policy-and-risk specialist**: evaluates allocation and trade plans against the investment policy and execution constraints.
6. **Execution specialist**: presents an approved plan and invokes the execution gateway only after exact user confirmation and a fresh pre-trade validation.



### Tool permission tiers


| Tier    | Examples                                           | Permission                                                               |
| ------- | -------------------------------------------------- | ------------------------------------------------------------------------ |
| Read    | portfolio state, market data, web research         | Available when relevant to a user request.                               |
| Analyze | risk calculations, optimization, report generation | Available when relevant to a user request.                               |
| Propose | create allocation/trade plans                      | Allowed, but not executable.                                             |
| Execute | submit/cancel broker orders                        | Only after explicit confirmation of the exact plan and fresh validation. |




## 9. Investment workflows



### Strategic allocation

1. Obtain or confirm investment policy and current portfolio.
2. Establish capital-market assumptions and a baseline allocation.
3. Run constrained alternatives (for example, strategic target, risk parity, minimum variance, Black–Litterman).
4. Compare risk, drawdown proxies, turnover, diversification, and constraint compliance.
5. Create a proposal; only construct orders when directly requested.



### Tactical thesis

1. Parse the user's thesis into concrete, falsifiable views and confidence levels.
2. Research supporting and contradicting evidence using the research protocol.
3. Translate validated views into explicit model inputs (including Black–Litterman views where appropriate).
4. Quantify incremental portfolio impact and downside scenarios.
5. Recommend no action when evidence, confidence, liquidity, or risk budget is insufficient.



### Direct trade or rebalance

1. Retrieve a fresh portfolio and market snapshot.
2. Generate an exact draft trade plan.
3. Run policy, buying-power, liquidity, market-hours, and order-rule validation.
4. Display the plan, estimated impact/costs, warnings, and data timestamp.
5. Require exact confirmation.
6. Revalidate immediately before submission, execute through the broker gateway, and reconcile results.



## 10. Research protocol

Every web/news research task must:

- Prefer primary sources for company, economic, regulatory, and broker facts.
- Record source URL, publisher, publication date, retrieval timestamp, and the claim supported.
- Separate sourced facts from model inference and the user's stated opinion.
- Seek relevant counterevidence for material investment claims.
- Flag stale, conflicting, low-quality, or uncited inputs.
- Never treat social/news sentiment alone as sufficient grounds for execution.

The prompt and retrieval instructions implementing this protocol should be versioned and tested alongside the code.



## 11. Execution and safety controls

- No autonomous or scheduled trades.
- The execution tool accepts only a persisted, approved `trade_plan` ID—not free-form LLM-generated orders.
- Approval is bound to order details, expiry, portfolio snapshot, and proposal version.
- Pre-trade validation is repeated immediately before submission.
- Use idempotency keys for all broker order requests.
- Maintain configurable limits for order value, daily turnover, position concentration, cash buffer, and asset-class exposure.
- Add a global execution kill switch before enabling any live broker adapter.
- Keep broker credentials outside prompts, logs, and database plaintext; use environment/secret management.
- Reconcile submitted orders and fills into portfolio state; surface partial fills and failures clearly.



## 12. Delivery phases



### Phase 0 — Project foundation

- Establish Python project structure, configuration, local PostgreSQL setup, and test framework.
- Define domain models, service interfaces, error taxonomy, and audit-event format.
- Define a versioned investment-policy schema.
- Create the per-user workspace structure, `memory.md` template, and `MemoryService` context assembly.
- Implement focused, auditable memory updates and TUI commands to inspect/edit memory.
- Build an initial scripted TUI chat loop.

**Exit condition:** A local session can load a sample portfolio and policy, retrieve relevant durable user context from `memory.md`, log a user request, and persist state safely.

### Phase 1 — Portfolio intelligence without a broker

- Implement manual/sample portfolio imports and the generic instrument model.
- Implement market-data and paper-broker interfaces with deterministic fixtures.
- Implement equities/ETFs analytics: allocation/exposure, returns, volatility, correlations, and scenario analysis.
- Implement report artifacts (Markdown first; CSV/JSON as supporting formats).

**Exit condition:** The user can request a portfolio analysis and receive a source/data-timestamped local report.

### Phase 2 — Agentic research and allocation proposals

- Add ADK orchestration and the research, portfolio, quant, and risk-policy specialists.
- Implement the research protocol and citation persistence.
- Add constrained optimization, baseline strategies, Black–Litterman views, and trade-plan generation.
- Add evaluation fixtures for strategic and tactical user requests.

**Exit condition:** The system produces explainable, constraint-compliant proposals from natural-language requests without placing trades.

### Phase 3 — Execution-grade paper trading

- Implement approval workflow, pre-trade controls, idempotency, audit views, and kill switch.
- Complete paper-broker execution, fill simulation, and reconciliation.
- Test rejected, stale, duplicate, partially filled, and failed orders.

**Exit condition:** A user can explicitly approve a simulated plan and trace the complete lifecycle from request to reconciled fills.

### Phase 4 — Webull integration

- Obtain Webull developer credentials and verify available account, market-data, and trading environments.
- Implement Webull adapters for authentication, account state, market data, orders, and broker events.
- Test in the lowest-risk available environment with strict exposure limits.
- Enable live execution only after a deliberate configuration change and end-to-end reconciliation tests.

**Exit condition:** A direct user instruction can generate, approve, submit, and reconcile a bounded live order through Webull.

### Phase 5 — Expand asset support

- Add asset classes one at a time behind capability flags.
- Implement the requisite data models, analytics, risk limits, and test scenarios before recommendations or execution are enabled.



## 13. Testing and evaluation

- Unit-test all financial calculations, constraints, order construction, and state transitions.
- Use deterministic market-data fixtures for reproducible tests.
- Maintain scenario-based agent evaluations: ambiguous requests, conflicting evidence, stale data, constraint violations, unsupported assets, and execution failures.
- Backtest deterministic portfolio methodologies separately from LLM behavior.
- Require every proposal to pass structural checks: source attribution where research is used, data freshness, policy version, risk results, and warnings.



## 14. Decisions already made

- Personal-use tool.
- End-to-end architecture, delivered in safe phases.
- Chat-first TUI; optional local report-file output.
- Direct-instruction-only behavior; no autonomous trading or monitoring.
- Broad eventual support for Webull-tradable assets, with stocks/ETFs prioritized.
- Tax-lot data model now; tax optimization deferred.
- Public web/news research with explicit prompts and consistency controls.
- Per-user, folder-backed `memory.md` for editable conversational continuity; it is never authoritative portfolio or execution state.
- Google ADK, Python, PostgreSQL, and Webull are the current default technology choices.



## 15. Open decisions before implementation

1. Select the initial LLM provider/model configuration for ADK and define a cost/latency budget.
2. Choose the initial market-data source before Webull credentials are available (free source, delayed data acceptable, or another provider).
3. Define the first investment-policy defaults: benchmark, max single-stock allocation, cash reserve, maximum turnover, and allowed instruments.
4. Decide whether the first deployment is entirely local or local application plus a hosted database/secret manager.
5. Confirm whether imported portfolio data will initially be entered manually, uploaded from a CSV, or retrieved from an existing brokerage export.

