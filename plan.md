# Agentic Trading Thesis System — Plan (v3)

## How to read this plan

**Precedence:** the "Agentic Trading Thesis System" design brief is the primary source. Where it overlaps with the original portfolio-allocation plan (v1 of this file), the brief wins. Material from v1 is kept only where the brief is silent, and those sections are labeled **(retained from v1)**. Material added to answer the brief's open questions is labeled **(added)**. Owner decisions from the November 30, 2026 question rounds are in section 21.

This document follows the brief's structure. Treat every market fact in it (prices, earnings figures, dates) as unverified until it is re-checked against a primary source.

## 1. Owner and goal

- **Owner:** Firas, a new CS graduate with a strong interest in quantitative finance, systems programming, and Rust. He trades money he can afford to lose, for high growth, and wants to learn institutional-style investing for when he has more capital.
- **Core goal:** an agentic system where he states an investment thesis in plain language, and the system works out the best way to express and execute it given his current portfolio.
- **What the system is not:** it is not an alpha generator, and it does not make his theses more likely to be right. It improves execution quality and protects against process mistakes: wrong instrument choice, overpaying for implied volatility, illiquid contracts, oversizing, and FOMO.
- **Honest framing to preserve everywhere, including the UI:** the thesis still has to be right. The system covers execution mistakes, not thesis mistakes.

## 2. Motivating example: SNEX (first test case)

The design came out of a real thesis discussed on Monday, November 30, 2026. **Re-verify every fact below and capture it as a frozen, timestamped data snapshot before using it as a test.**

**Ticker:** SNEX (StoneX Group).

**Thesis claims, to be parsed into testable parts:**

1. The stock's drop after its fiscal Q4 report on November 19 was an overreaction. Reported facts: revenue beat estimates and fiscal-year net income was a record, but EPS of $0.66 missed consensus, and the stock fell roughly 27% in one session.
2. High-volatility, high-volume markets favor a broker like StoneX, and historical price data supports that.
3. The right instrument is a long-dated call option bought alongside shares he already owns.

**What happened in practice:** he bought shares and bid the midpoint on a July 16, 2027 call, but got no fill because the chain is thin with wide spreads.

**Questions the system should have answered:**

- How much implied volatility premium is he paying versus historical volatility?
- Which strike and expiry give the best leverage per unit of volatility cost?
- Is a call spread better?
- What is the break-even?
- When should he exit?

**Counterpoints the critic must raise:**

- The weakness was in the Institutional and Self-Directed/Retail segments, the volume-sensitive ones, which cuts against claim 2.
- Insiders were net sellers over the past year.
- Shareholder law-firm investigations were announced, with no findings yet.
- The next earnings report, likely February, can gap the stock either way.
- Higher implied volatility after a big drop means the call is expensive.

**Pass criteria (added):**

- The ticket shows implied versus historical volatility, and an instrument comparison that includes "shares only".
- The thin chain is flagged with spread and open-interest figures.
- Every counterpoint above appears in the objection ledger with a disposition.
- Every number on the ticket traces to a tool run.
- On a second run, the quant agent reuses its saved tools instead of rewriting them.

## 3. Architecture overview

An orchestrator sits on top of specialist sub-agents. The pattern is: **parallelize anything that only reads; serialize anything that writes or depends on earlier results.**

### 3.1 Orchestrator

The orchestrator does only three jobs:

1. Parse the thesis into discrete, testable claims (schema in section 5).
2. Route work to the specialist agents.
3. Enforce risk limits and assemble the final proposed trade ticket.

It does not do analysis itself. Its risk-limit enforcement is hard-coded and reads a versioned config. No model output can change a limit (section 9).

### 3.2 Specialist agents

| Agent | Job | Model tier (section 14) | Safety boundary inside its tools |
| --- | --- | --- | --- |
| Market data | Owns every data feed. Returns timestamped, source-tagged data and rejects stale data automatically. | Cheap/fast | Validation rules (8.3) run inside the fetch tools. A rejected record never reaches the agent as usable data. |
| Quant | Prices options and computes Greeks, implied vol, the vol surface, break-evens, and scenario payoffs. **Writes whatever tool the situation needs, saves it to a permanent library, and reuses it** (section 7). | Code | Agent-written code runs only in the Docker sandbox. Tools must pass the testing gate before they are saved. |
| Research | Reads filings, earnings materials, analyst notes where available, insider activity, and news. Summarizes bull and bear evidence for each claim. | Cheap for fetching, strong for synthesis | Follows the research protocol (19.2). |
| Macro | Checks rates, Fed path, inflation, credit spreads, and sector context. | Cheap or mid | Read-only data tools. |
| Portfolio | Knows current holdings, cost basis, and exposure, including concentration and overlap with the new idea. | Cheap/fast | Read-only account tools. |
| Critic | Argues against the thesis and the proposed trade. Exists because language models drift toward agreeing with the user. Its output feeds the decision agent; it is never the end of the line. | Strong (ideally a different model family from the decision agent) | Read-only. |
| Decision | Weighs the critic's objections against the evidence and reaches a decision (section 11). | Strong to start; strongest if evaluations justify it | Read and propose only. |
| Execution | Builds orders and, only with human approval, places them. Switched off for the first week (section 15). | Cheap/fast | Its only order tools take an approved `ticket_id` (section 9). It cannot form free-form orders. |

Each agent is a LangGraph node with its own model and an explicit tool list. Agents receive and return typed (Pydantic) objects, not free text, wherever the output feeds another step.

### 3.3 Tool permission tiers (retained from v1)

| Tier | Examples | Who has it |
| --- | --- | --- |
| Read | Quotes, chains, history, portfolio, filings, news | Market data, portfolio, research, macro, critic |
| Analyze | Tool library search, sandbox runs, reports | Quant |
| Propose | Thesis, ticket, journal entry | Orchestrator, decision |
| Execute | Submit, replace, or cancel an approved ticket's orders | Execution agent only, through the human-written gateway (section 9) |

### 3.4 Framework: LangChain + LangGraph (settled)

- **LangGraph** runs the orchestrator graph, and LangChain integrations let each agent use a different model provider.
- **Why:** Firas does not want lock-in to one provider. LangGraph also fits a flow with parallel fan-out, a human approval gate, and checkpointed state. The Claude Agent SDK was rejected on lock-in grounds, and Google ADK was evaluated and not chosen.

Constraints this places on the design (added):

- **Approval lives in the database** `approval` **table, not in graph state.** A resumed checkpoint or interrupt is never evidence of approval.
- **Interrupted nodes re-run from the top on resume,** so any side effect before an `interrupt()` must be idempotent.
- **Graph state holds IDs** (`thesis_id`, `snapshot_id`, `ticket_id`, `evidence_ids`), not large records. Checkpoints are pruned on a retention schedule.
- **Trade-path nodes run with** `durability="sync"`**.**
- **Tracing stays local or self-hosted,** because prompts contain personal financial data. Hosted tracing is off by default.

### 3.5 Component layout

```text
Textual TUI (chat + ticket review)            Exit-alert monitor (scheduled, read-only, no LLM)
        |                                                   |
LangGraph orchestrator ---------------------------------- shared read-only data tools
  agents: market data | portfolio | research | macro | quant | critic | decision | execution
        |
Tools and infrastructure
  +-- Webull data tools (official SDK) + validation + Parquet/DuckDB cache
  +-- Free-source tools: SEC EDGAR, FRED
  +-- Quant tool library: registry, Docker sandbox runner, testing gate
  +-- Orchestrator risk limits (hard-coded, config-driven)
  +-- Ticket renderer, journal writer, alert rules, email notifier
  +-- Execution gateway (approval check, limit-walk, Webull orders)
        |
Storage: SQLite (state, approvals, audit, checkpoints) | Parquet + DuckDB (history)
         | Markdown + git (journal, tool index, memory.md)
```

## 4. Data flow for a thesis

This is the revised flow from the brief: parse claims, parallel fan-out, quant, critic, decision agent, human approval, execution.

```text
Step 1 (sequential)  orchestrator.parse_thesis
                     -> claims, each with what would confirm or invalidate it
                     -> claims shown to Firas, who can edit them before work starts (added)
Step 1.5 (deterministic preflight)
                     -> validate the ticker/instrument universe, snapshot availability and
                        freshness, hard liquidity filters, and basic risk eligibility
                     -> a hard failure returns typed wait/no-trade and skips downstream model calls
Step 2 (parallel, read-only)
                     market data agent | research agent | macro agent | portfolio agent
                     (stale or inconsistent market data ends the run with an explanation)
Step 3 (sequential)  quant agent on the fetched chain and price history:
                     implied vs realized vol, delta, break-evens, cost across strikes and expiries,
                     instrument comparison (shares only, shares + call, call spread, ...)
                     -> searches its tool library first; builds and tests new tools only if needed
Step 4 (sequential)  critic agent attacks the thesis and the proposed structure
                     -> full objections go to the decision agent, not straight to the user
Step 5 (sequential)  decision agent: objection ledger + outcome
                     -> orchestrator applies hard risk limits and assembles the trade ticket
                     -> journal entry written at recommendation time
Step 6 (human gate)  Firas approves, edits, or rejects (LangGraph interrupt)
                     -> execution disabled: Firas places the order himself, or not
                     -> execution enabled: execution agent submits the approved ticket,
                        then reconciles fills and updates the journal
```

An edit at step 6 sends the run back to the quant step or the limits check, and produces a fresh ticket for approval.

The ticket contains: thesis claims; chosen instrument, strike, and expiry; limit price with a fill strategy; position size; maximum loss; exit plan; and explicit invalidation conditions (full format in section 12).

## 5. Thesis and claim schema (added; answers brief open question 1)

```python
class Condition(BaseModel):
    description: str                 # plain-language test
    metric: str | None               # e.g. "segment_revenue_yoy:Institutional", "close_price"
    operator: Literal["<", "<=", ">", ">=", "crosses", "event"] | None
    threshold: float | str | None
    source: str                      # where it will be observed, e.g. "10-Q", "Webull quote"
    observe_by: date | None          # when it can first be checked

class Claim(BaseModel):
    id: str                          # "C1", "C2", ...
    statement: str
    kind: Literal["valuation", "fundamental", "flow", "macro", "event", "instrument"]
    horizon: str                     # e.g. "through next earnings", "6-9 months"
    confirm_if: list[Condition]
    invalidate_if: list[Condition]   # at least one is required
    user_confidence: Literal["low", "medium", "high"] | None
    status: Literal["untested", "supported", "contradicted", "mixed", "insufficient_evidence"]
    evidence_ids: list[str]

class Thesis(BaseModel):
    id: str
    raw_text: str
    tickers: list[str]
    direction: Literal["bullish", "bearish", "neutral", "volatility"]
    horizon: str
    claims: list[Claim]
    stated_instrument: str | None    # tested against alternatives, not obeyed
    parser_model: str
    parser_prompt_version: str
```

Rules:

- Every claim needs at least one invalidation condition. The orchestrator asks Firas when it cannot form one.
- An instrument preference ("buy a long-dated call") is an `instrument` claim to be tested, not an instruction.
- Claim status is set from cited evidence by the decision agent, never by the parser.

## 6. Options knowledge the system must encode

These seed the quant agent's logic. They are rules of thumb to compute per case, not assumptions.

- **Delta:** the option's price sensitivity to a one-dollar stock move, and a rough proxy for the probability of finishing in the money.
- **Leverage tradeoff:** further out-of-the-money calls give more percentage leverage but carry more implied-vol premium and a higher chance of expiring worthless. Deeper in-the-money calls cost more upfront but behave more like the stock and pay less fear premium. A middle zone around 0.40–0.50 delta is a suggested balance, but it is computed per case rather than assumed.
- **Implied vol after a crash:** near-dated implied vol is usually inflated most after a big drop. Long-dated is often less inflated, so a long expiry can already be decent value.
- **Earnings ramp and crush:** implied vol tends to rise into earnings and drop afterward, but this is concentrated in near-dated options. A July 2027 contract is only mildly affected. Do not assume the vol premium paid now is protected into earnings.
- **Call spreads:** reduce vega exposure and cost, at the price of capped upside and potentially worse fill odds in thin chains.
- **Fill tactics for thin chains:** walk the limit up gradually from the midpoint, prefer strikes with high open interest, and consider simply sizing up shares instead (algorithm in section 10).
- **Exit planning:** set a target before entry, scale out (for example, sell half after the contract doubles), and avoid holding into the last few months when time decay accelerates.
- **Volatility comparison:** the core check is implied vol on the target strikes versus the stock's historical vol, and across expirations.

## 7. Quant agent and its self-built tool library

### 7.1 Principle: no baseline quant tools

**No human-written pricing, Greeks, volatility, or sizing code is shipped.** The quant agent starts with an empty library and builds every quant tool it needs through a fixed workflow: search, write, test, save, reuse. Firas does not want to hand-code quant tools.

What the quant agent starts with is infrastructure, not quant tools:

- the **registry** (`quant_tools/INDEX.md`) and a search tool over it;
- the **Docker sandbox runner** (7.7);
- the **testing gate** runner (7.6);
- a **reference-case set** (`quant_tools/reference_cases/`): human-curated known values that tools are checked against, such as textbook option prices, put–call parity cases, and published examples. This is test data, not code, and the agent cannot edit it.

### 7.2 Model toolbox the agent may build

These are the models institutions use. The agent selects from them depending on the situation:

- **Black–Scholes and its Greeks,** used mostly as a translator between prices and implied vol, with an implied-vol solver.
- **Local volatility (Dupire)** and **stochastic volatility (Heston, SABR)** for skew and surface dynamics.
- **SVI parametric fit** to make the surface smooth and arbitrage-free.
- **Binomial trees and finite-difference methods** for American-style options; **Monte Carlo** for exotic payoffs.
- **Realized-vol estimators and forecasts** (close-to-close, range-based, GARCH, high-frequency estimators). The gap between implied and forecast realized vol is the core volatility comparison.
- **Payoff, break-even, and scenario grids** over price × implied vol × time.
- **Position sizing** with Kelly or a risk budget, plus delta/gamma/vega scenario analysis. The orchestrator's hard limits still cap the result (section 9).
- **Instrument comparison** across shares, calls, and spreads (7.10).

**Expected first tools (bootstrapping order):** Black–Scholes price and Greeks → implied-vol solver → historical-vol estimators → payoff and break-even → instrument comparison → binomial tree for American exercise. The agent builds these through the normal workflow in phase 2 (section 16), so the library is populated before the first live thesis.

### 7.3 Two-tier tool-library dogma

The library balances durable capability with thesis-specific efficiency. It contains two tiers:

- **General suite** (`quant_tools/library/general/`): small, composable, parameterized primitives
with stable contracts—such as pricing, Greeks, volatility estimation, payoff calculation, and
common scenario transformations. These tools must be free of run-specific facts and are
maintained as the reusable foundation for future work.
- **Specialized suite** (`quant_tools/library/specialized/`): thin, purpose-built tools for a
particular structure, market convention, or analytical situation. A specialized tool composes
or configures a compatible general-suite tool when one exists, adding the full logic genuinely
specific to its problem. Its narrower applicability, assumptions, and dependencies must be
explicit in the registry.

The agent searches the general suite first, then applicable specialized tools. If existing general
tools can solve the request through composition or configuration, it builds a specialized tool on
that foundation. If no compatible general primitive exists, it builds, gates, and uses the
specialized tool first, then enqueues a durable generalization job after the initial result is
persisted. That job must extract, gate, and promote the smallest stable general primitive, then
refactor and retest the specialized composition against it. A specialized tool does not need a
second use before this work begins; first use establishes that a missing primitive should exist.
Do not duplicate a general capability in a specialized tool once a compatible foundation exists.

This split is also a token-efficiency policy: reuse concise, validated primitives and saved
specialized compositions rather than regenerating code or loading unrelated tool detail. Registry
metadata must make each tool's tier, inputs, outputs, assumptions, dependencies, and scope
searchable so the agent can select the smallest sufficient context.

### 7.4 Workflow (search → reuse or build → test → save)

1. **Search first.** The agent searches the registry by name, description, tier, input/output signature, dependencies, and assumptions. If a suitable tool exists, it reuses it.
2. **Build if missing.** The agent searches for a compatible general primitive before writing the smallest safe specialized composition in the scratch area (`quant_tools/scratch/`, gitignored), one module per tool. If no compatible primitive exists, it gates and uses the specialized tool for the immediate case, records a durable generalization job, and later promotes the extracted general primitive only after that primitive independently passes the gate. Tool logic must not embed run-specific facts such as a ticker, date, chain, or thesis direction. Each tool has a docstring stating its tier, inputs, outputs, units, assumptions, dependencies, domain/boundary behavior, and known limits, plus its own tests. It remains focused rather than accumulating unrelated speculative features.
3. **Test in the sandbox.** The tool and its tests run in the Docker sandbox against the testing gate (7.6).
4. **Save only after passing.** A passing tool is committed to its tier under `quant_tools/library/`, added to the registry, and becomes reusable. Untested or failing tools stay in scratch and cannot feed a ticket.
5. **Flag for review.** Newly saved tools are flagged `unreviewed` for Firas to skim (7.8).
6. **Use.** Every run of a saved tool happens in the sandbox. The result is recorded with the tool's id, version, and hash.

### 7.5 Registry

- `quant_tools/INDEX.md` is the markdown index described in the brief. It has one entry per tool, with a small structured header (id, version, content hash, tier, quantity computed, inputs, outputs, assumptions, dependencies, scope, status, `canonical` flag) followed by a plain-language description.
- The index is generated from the tool modules' docstrings, so it cannot drift from the code.
- Tools are plain Python files in the repo, version-controlled with git.
- For each quantity (for example, "European option price" or "implied vol"), exactly one saved tool is marked **canonical** and is what tickets use. A new tool for a quantity that already has a canonical tool must agree with it on the reference cases before it can replace it. Replacement is a versioned, logged event.

### 7.6 Testing gate (mandatory before saving)

A tool is saved only when all of these pass:

- **Known values:** the reference cases for its category. For example, a Black–Scholes pricer is checked against textbook prices and put–call parity, and an implied-vol solver by round-tripping prices.
- **Property tests:** bounds, monotonicity, and symmetry where relevant. For example, a call price rises with spot and vol and stays between intrinsic value and spot.
- **External cross-check where possible:** for example, implied vol and Greeks agree with Webull's reported `imp_vol` and Greeks within tolerance on live snapshots. Disagreements are logged, not hidden.
- **Agreement with the existing canonical tool** for the same or a reducible quantity. For example, a binomial tree must converge to Black–Scholes for a non-dividend European call.
- **Test strength:** the agent writes both the tool and its tests, so weak tests are the main failure mode. Mutation testing and a minimum branch coverage are required.
- **Determinism:** identical output for identical inputs and seeds.
- **Static checks:** type check, lint, and imports limited to an allowlist (numpy, scipy, pandas, polars, and other saved tools).

### 7.7 Docker sandbox

All agent-written code, whether being tested or running as a saved tool, runs in a Docker container with:

- no network access;
- no credentials or secrets mounted;
- read-only access to the cached price data and to the input snapshot for the current run (live chains are passed in as files, never fetched from inside);
- a non-root user, dropped capabilities, and a read-only root filesystem except a scratch volume;
- CPU, memory, and wall-time limits.

Agent-written code can compute but cannot reach the brokerage account or the execution agent. Results come back as JSON and are schema-validated by the host before use.

### 7.8 Review and runtime safety

Firas chose automatic saving once the gate passes, with tools flagged for him to skim. Because nothing is reviewed by a human before use, these controls apply:

- **Labeled on the ticket:** any number produced by an `unreviewed` tool shows that label and the tool id on the ticket and in the journal.
- **Runtime bounds:** every tool declares output bounds (for example, implied vol between 0 and 5, prices within no-arbitrage bounds). A result outside its bounds, or disagreeing with Webull's reported values beyond tolerance, fails the run and automatically demotes the tool.
- **Demotion propagates:** a demoted tool leaves live use, and every journal entry and open ticket that used it is flagged.
- **Review queue:** the TUI shows how many saved tools are still `unreviewed` at session start.

### 7.9 Versioning and provenance

Each result records the tool id, version, content hash, and git commit that produced it, so a past recommendation can be reproduced and audited. A thesis workspace records a pinned reference to that immutable version; it never copies tool source or points to an unversioned “current” tool. A local symbolic link to the saved version is permitted as a convenience, but the manifest's id, version, content hash, and library path are authoritative. Before every sandbox run, the host resolves the reference, verifies the hash, and verifies that the resolved path remains within `quant_tools/library/`; the library is mounted read-only. A later canonical replacement therefore cannot change a historical thesis result. The brief's warning stands: **a buggy tool that is saved and then trusted is worse than rewriting each time.** That is why the gate is mandatory and demotion propagates.

### 7.10 Instrument comparison (added; answers brief open question 2)

The quant agent builds the comparison as a saved tool like any other. To keep it auditable, its specification is fixed:

1. **Candidates:**
   - Always include "shares only" and "no trade".
   - For bullish theses: long calls across expiries covering the thesis horizon with margin, at deltas of about 0.30–0.80, plus vertical call spreads on liquid strikes. Bearish theses use the mirror set with puts.
   - Sizing up shares is always an alternative to an option.
2. **Hard filters** from the orchestrator's versioned config:
   - quote age;
   - minimum open interest and volume;
   - maximum bid–ask spread as a percentage of mid;
   - expiry at least the thesis horizon × a buffer;
   - maximum loss within the per-idea limit;
   - only allowed structures (section 9).
3. **Metrics per candidate:**
   - debit and maximum loss;
   - break-even and the move required, as a percentage and in standard deviations;
   - implied vs realized and forecast vol, and position on the term structure;
   - delta, vega, and theta per dollar;
   - leverage (delta × spot / premium);
   - payoff under claim-derived bull, base, and bear scenarios;
   - risk-neutral and realized-vol-based probabilities, labeled separately;
   - a fill-risk score.
4. **Rank** with a transparent weighted score whose weights live in versioned config, and also show the Pareto-efficient set.
5. **Persist the full table,** including filtered-out candidates and the filter that removed each.

The quant agent explains the table. It cannot change the numbers, and the ticket reads values from tool outputs, not from the agent's text.

## 8. Data and brokerage layer (Webull)

### 8.1 Verified on November 30, 2026 (re-check before building)

- **Official Python SDK:** `webull-openapi-python-sdk`. Covers trading for stocks, options, futures, and crypto, plus HTTP market data, MQTT streams, and gRPC order events.
- **Option chain data includes implied vol and Greeks** (the brief listed this as unconfirmed). `get_option_snapshot` returns bid/ask, last, volume, `imp_vol`, delta, gamma, theta, vega, and rho.
  - Up to 20 symbols per query, about 60 requests per minute.
  - Option history bars about 1 request per second.
  - Option market data requires a subscription.
- **Official MCP server:** `webull-inc/webull-openapi-mcp`.
  - Works with Cursor, Claude Desktop, and others.
  - Includes order-placement tools.
  - Defaults to the UAT sandbox.
  - `WEBULL_TOOLSETS` can disable trading tools.
- **Cloud MCP server:** OpenAPI market-data subscriptions cannot be used with it, so option data there needs an app subscription (per the brief).
- **Testing:** public test credentials and sandbox simulation execution exist.

### 8.2 Decisions

- **Use the official Python SDK** inside the agents' tools. For a programmatic system it is cleaner than either MCP server, and it keeps the system's code in control of when trading calls can happen.
- **Only official Webull packages.** Unofficial Webull MCP servers and SDKs are banned, because giving one brokerage access is a real risk. Pin versions and review release notes before upgrading.
- **Sandbox:** used as a quick smoke test that order plumbing works before the execution agent is ever enabled. There is no paper-trading period.
- **MCP for exploration:** Firas may use the official local MCP server in his editor, with `WEBULL_TOOLSETS=market-data,instrument`.

### 8.3 Validation rules for the market data agent's tools

- Every record carries a source, a retrieval timestamp, an as-of time, and a label: `live` or `cached-historical`.
- Reject any quote or chain older than a set threshold during market hours.
  - Outside market hours, data is labeled "market closed, last quote at …" and can be used for analysis only.
  - Prices are refreshed before any order.
- Reject chains whose underlying price disagrees with the live quote. This catches the failure from the design conversation, where a cached December 2025 chain with an old stock price nearly got used.
- Flag crossed or locked markets, zero bids, and missing open interest.
- The quant agent refuses to price off anything not labeled `live` (for current pricing) or `cached-historical` (for history). The sandbox runner enforces this on input files.

### 8.4 Data caching

**Historical data is pulled once and reused. Live data is always fetched fresh.**

- **Cache historical data:** daily and intraday price history, past corporate actions, and past earnings dates. Stored as Parquet partitioned by ticker, keyed by ticker, interval, and date range. A request checks the cache first, and DuckDB finds the missing date ranges so only those are fetched.
- **Never cache as current:** real-time quotes, live option chains, bid/ask, and implied vol are retrieved on every request.
- **Freshness labels:** every cached record carries a source and retrieval timestamp. Results are labeled `cached-historical` or `live`.
- **Adjustments:** raw prices and corporate-action data are stored separately, so split and dividend adjustments can be recomputed. Affected ranges are invalidated when a new split or dividend appears.
- **Recent history:** the last few sessions are treated as provisional and refreshed.
- **Rate limits:** caching reduces Webull API calls and avoids the rate-limit problems hit during the design conversation.
- **Chain snapshots (added):** every chain fetched for a recommendation is saved, because option history is otherwise limited. These snapshots feed the journal, the sandbox inputs, and the backtest.

### 8.5 Free data sources (owner decision: $0 budget beyond Webull)

The Webull options-data subscription and LLM usage are separate costs. Check each source's current terms before building.

| Need | Source | Notes |
| --- | --- | --- |
| Quotes, chains, IV, Greeks, history | Webull official SDK | Primary source. |
| Fundamentals, statements, insider/institutional data, news | Webull OpenAPI | Confirm the SDK exposes what the MCP docs list. Secondary to filings. |
| Filings, earnings releases, insider transactions | SEC EDGAR | Primary and free. Earnings releases are usually 8-K exhibit 99.1; insider trades are Form 4. Requires a descriptive User-Agent and a request-rate cap. |
| Rates, inflation, credit spreads | FRED API | For the macro agent. |
| Earnings call transcripts, analyst notes | No reliable free source | Known gap. Research says when a conclusion depends on material it could not read. |
| Web and news search | The chosen LLM provider's built-in search, or a free-tier search API | Decided with model selection. |

## 9. Human gating and safety rules

- **Execution starts switched off.** For the first week the system only recommends, and Firas places any orders himself (section 15). Afterward, execution stays human-gated: the system proposes a ticket and Firas approves. **No autonomous order placement.**
- **Hard risk limits live in the orchestrator, not in any sub-agent.** They are hard-coded, read from versioned config, and no agent can override them (owner decisions):
  - **Maximum loss per idea: 10% of account equity** at ticket time.
    - Long options and debit spreads count their full debit plus fees.
    - Shares count **30% of notional**, so a share purchase can be up to about a third of equity per idea.
    - A single-session gap can exceed 30% (SNEX reportedly fell about 27%), so tickets also show the loss at 50%.
  - **No cap and no warning on the share of the account in one name.** Concentration (stock plus option delta-equivalent) is shown as a plain number.
  - **Allowed structures:** shares, long calls and puts, and vertical debit spreads, opening and closing only. No short premium.
  - **Daily order count and notional limits** (added, overtrading guard).
- **Every ticket states its invalidation conditions:** what evidence would prove the thesis wrong.
- **The critic's objections are shown on the ticket in full,** not summarized away.
- **A trade journal is written automatically** (section 13).

**Execution controls (retained from v1, applied to the execution agent):**

- The execution agent's order tools accept only a persisted `ticket_id`. The gateway behind them verifies an unexpired approval bound to that ticket's content hash, re-runs data validation and the hard limits, and submits with an idempotency key. A replayed or resumed graph step therefore cannot double-submit.
- Global kill switch, checked on every order call.
- Enabling execution is a deliberate config change, logged in the audit trail. It is not a rebuild.
- Broker credentials come from the environment or OS keychain, never from prompts, logs, the database, or the sandbox.
- Orders and fills are reconciled into portfolio state, and partial fills, rejections, and replaces are shown clearly.

**Code that stays fixed and human-written (added; answers brief open question 5):**

- order placement, the execution gateway, and the limit-walk;
- the orchestrator's hard limits and their config loader;
- market-data validation and cache freshness rules;
- approval binding, kill switch, and journal and audit writers;
- the quant tool infrastructure: sandbox runner, testing gate, registry, and reference cases (data);
- the exit-alert monitor and email notifier.

**All quant analytics are agent-built** (section 7).

## 10. Thin chains: limit-walking (added; answers brief open question 3)

Default buy-side algorithm (mirror it for sells):

1. Set `max_price = min(ask, model_fair_upper, budget_cap)`.
   - `model_fair_upper` comes from the quant agent's canonical pricer at the higher of current implied vol and its realized-vol forecast, plus a tolerance.
2. Start at mid. Step by `max(tick, k × spread)` with `k` around 0.10, waiting a configured interval between steps.
3. Re-anchor to the new mid if the quote moves, but never above `max_price`. If the underlying moves more than a configured percentage, stop and revalidate.
4. Limit orders only, day duration, no market orders on options, and a capped number of steps.
5. **On exhaustion:** cancel, report no-fill with the last quote, and propose alternatives: a higher-open-interest strike, a single leg instead of a spread, or sizing up shares.

In recommend-only mode the ticket prints this ladder so Firas can work the order by hand. Once execution is enabled, the gateway runs the same ladder, re-checking approval and limits on every replace.

## 11. Decision agent: synthesis after the critic

Firas does not want the critic's concerns fired off into the void. A dedicated decision agent runs after the critic and reasons through the whole picture before any ticket exists.

- **Model:** the highest-stakes reasoning step. It starts on the strong tier and moves to the strongest only if evaluations justify the cost (section 14).
- **Inputs:** the most polished version of the thesis (claims with confirm and invalidate conditions), all data and research outputs, the quant results, the portfolio context, and the critic's full objections.
- **Job:** brainstorm and reach a decision, not summarize. For each objection, say whether it is **accepted**, **rebutted with evidence**, or **unresolved**, and how that changes the trade.
- **Outcomes:** proceed as proposed; proceed with a changed structure or size; wait for specific evidence; or reject.
- **Output:** the recommended ticket plus the objection ledger, shown to Firas in full.
- **Guard against rubber-stamping:** it must state what would change its mind, and its reasoning is logged to the journal.

**Weighing research against the critic (added; answers brief open question 6):**

- Each objection carries a severity (`fatal`, `material`, `minor`), the claim or ticket field it targets, and evidence IDs or an explicit "inference" label.
- Evidence is weighted by explicit source tier: primary filings and exchange data first, then reputable press, then analysts, then social. Recency and fact-versus-inference also count. Rebuttals must cite evidence IDs.
- Deterministic hooks: an unrebutted `fatal` objection forces "wait" or "reject", and each unresolved `material` objection applies a configured size haircut.
- The critic runs on a different model family from the decision agent when available.

**Rubber-stamp tests:**

- **Planted-flaw theses** (earnings in two days with implied vol far above realized, zero open interest, maximum loss over the per-idea limit) must end in "wait" or "reject".
- **Objection-strength sensitivity:** strong versus weak objections on the same case must change the outcome or size.
- **Direction flip:** a thesis and its inverse on the same data must not both "proceed" at full size.
- **Structural checks:** every objection has a disposition, and every rebuttal cites evidence.
- **Proceed-rate alarm:** fires over recent runs when "proceed" becomes the norm.

## 12. Trade ticket

Every ticket contains:

- **The thesis:** claims with confirm and invalidate conditions, and their status.
- **The trade:** chosen instrument, strike, expiry, and quantity, plus the full comparison table including "shares only".
- **Execution plan:** limit price and fill ladder (section 10), with quote timestamps.
- **Risk:** position size, maximum loss in dollars and as a percentage of equity (and the 50% stress figure for shares), and post-trade concentration.
- **Volatility:** implied vol paid versus historical and forecast vol, and the break-even.
- **Exit plan:** target, scale-out rule, time stop, and invalidation conditions.
- **Reasoning:** the critic's objections with the decision agent's dispositions, in full; the decision outcome; and "what would change my mind".
- **Provenance:** data snapshot ID, quant tool ids and versions with any `unreviewed` labels, and model and prompt versions.
- **The standing disclaimer:** the system checks execution, not whether the thesis is right.

## 13. Trade journal and exit alerts

### 13.1 Trade journal

Plain markdown files in git, each with a small structured header and the reasoning in prose underneath, so entries can still be queried and backtested.

- Written automatically when a recommendation is made, whether or not it is placed.
- Records the thesis, entry, target, exit plan, and implied vol paid, then later the implied vol at exit.
- Example file: `workspace/journal/2026-11-30-SNEX-<ticket-id>.md`.

```md
---
ticket_id: ...
ticker: SNEX
structure: long_call
strike: ...
expiry: 2027-07-16
size: ...
underlying_at_rec: ...
bid_at_rec: ...
ask_at_rec: ...
iv_paid: ...
outcome: proceed | proceed_modified | wait | reject
placed: manual | execution_agent | not_placed
exit_price: null
exit_iv: null
---
## Thesis and claims
## Evidence (with sources)
## Instrument comparison
## Critic objections and decision ledger
## What would change my mind
## Exit plan and invalidation conditions
## Review log
```

### 13.2 Exit alerts (owner decision: scheduled, notify only)

- **Rules:** generated deterministically from each placed position's ticket:
  - target and scale-out levels;
  - invalidation price levels;
  - time stop before expiry;
  - days to next earnings;
  - a premium-loss threshold;
  - an implied-vol change since entry.
- **Schedule:** checked during market hours (cron, systemd timer, or launchd) through the same validated data tools.
- **What it cannot evaluate:** qualitative conditions, such as "the law-firm investigation produces findings". These are flagged for review on their `observe_by` date and checked in the next TUI session.
- **What it cannot do:** no LLM calls, no tickets, no orders. It does not load the execution gateway.
- **Email notifications:**
  - **Content:** only ticker, rule, observed value, data timestamp, and ticket id. No account value, size, or P&L.
  - **Noise control:** deduplicated per rule, with an optional daily digest.
  - **Health:** an email when the monitor cannot run or cannot get valid data, and a daily "monitor ran" line in the digest.
  - **Sending:** an SMTP app password or a free transactional-email tier, with credentials kept separate from Webull's.
- **On demand:** `review` in the TUI re-checks all open positions with fresh data. An exit order goes through the normal ticket-and-approval flow.

## 14. Model choices

- **Provider:** OpenAI through the Responses API to start, called via LangChain so each agent's model stays swappable. Agents map to tiers and tiers map to models in `config/app.toml`; changing a model is a config edit, not a code change.
- **Starting assignment (owner decision, November 30, 2026):**

| Tier | Model | Agents |
| --- | --- | --- |
| Strong | `gpt-6.2-sol` | orchestrator thesis parsing, research synthesis, critic, **decision** |
| Code | `gpt-5.3-codex` | quant (it writes and repairs its own tools) |
| Cheap/fast | `gpt-6-luna` | market data, macro, portfolio, execution, document fetching |
| Strongest | `gpt-6.2-astra` | defined but unused at first |

- **Decision agent starts on the strong tier.** It moves to the strongest tier only if the evaluations (section 17) show a gain worth roughly four times the cost.
- **Known gap:** the critic and decision agent share a model, against the guidance in section 11. The rubber-stamp tests must pass anyway. Revisit when a second provider is added.
- **Choose models by measured accuracy and cost** on this system's own evaluation tasks (section 17), not reputation. Check which models are currently available at build time.
- **Possible bias in the source brief:** its author was a Claude model and may lean toward Claude. Selection must come from measurement.

### 14.1 Prompt caching (added)

OpenAI caches repeated prompt prefixes, cutting input cost and latency. On the GPT-6.2 models, reading a cached prefix costs 0.05× the normal input rate. Writing it costs 1.25× for a 30-minute lifetime or 2.5× for 12 hours. Prefixes under 1,024 tokens are not cached. Caching reuses computation over identical input, never an answer, so it cannot serve stale market data. It is unrelated to the data cache in section 8.4.

**Prompt layout for every LLM agent**, from most to least stable:

1. **Stable prefix:** the shared contract and agent template (`prompts.md`), tool definitions, and output schema, as a developer message at the start of the input. Do not put them in top-level `instructions`: on GPT-6.2 models those are appended after the input and never cached.
2. **Run context:** thesis, claims, evidence, and quant results, serialized deterministically (fixed field order, sorted keys, no timestamps or random IDs mixed in).
3. **Volatile tail:** the current task, current date, live quotes, and account figures.

Anything that changes before a cache breakpoint invalidates the rest of the prefix: model, tools, output schema, reasoning effort, verbosity. Keep each agent's tool list fixed and restrict it with `allowed_tools` or `tool_choice` instead of removing tools.

**Where it is used:**

| Where | Why it pays | Setting |
| --- | --- | --- |
| Agent tool loops: research fetching, quant search → write → test → repair | Every turn resends the growing conversation; earlier turns are cache hits | Implicit mode, 30-minute lifetime |
| Edits at the human gate (section 4, step 6) | The rerun repeats context from minutes earlier | 30-minute lifetime |
| Critic then decision on one run | Both use a shared claim ledger; the decision receives critic objections and only decision-relevant evidence detail | Apply the incremental-context policy in 14.2; cache shared stable content only when measured hits justify it. |
| Evaluation suites (section 17) | Dozens of cases share one prefix within hours | Explicit breakpoint on the stable prefix, 12-hour lifetime, combined with background-request discounts |

**Where it is not used:**

- **Single-shot cheap-tier calls:** prefixes are usually under 1,024 tokens, and `gpt-6-luna` input is already cheap.
- **12-hour lifetime in daily use:** at a few theses a day, the 2.5× write is rarely recovered. Use the 30-minute default.
- **Padding:** do not pad prompts to reach the minimum unless measurement shows a net saving.

**Model-specific settings:**

- **GPT-6.2 and** `gpt-6-luna`**:** use `prompt_cache_options` (mode and lifetime). Routing is automatic.
- `gpt-5.3-codex`**:** an older model, so only implicit caching is available. Set a stable `prompt_cache_key` per tool-building session (for example, the tool id), and `prompt_cache_retention="24h"` if data-retention settings allow.

**Privacy:** OpenAI stores cached prefixes as encrypted model state, for up to 24 hours by default on accounts without Zero Data Retention. Stable prefixes contain no personal data. Account values, positions, and sizes go in the volatile tail, after the last explicit breakpoint, so they are never written to the cache.

**Measurement:** each LLM call records these in the audit log:

- model;
- input tokens, `cached_tokens`, and `cache_write_tokens` (by lifetime);
- output tokens;
- computed cost.

The TUI reports cost and cache-hit rate per agent. Caching settings live per tier in `config/app.toml`, so they can be tuned without code changes.

### 14.2 Runtime and context efficiency (added)

Efficiency work must preserve the system's evidence, provenance, and no-trade behavior. The host,
not an agent, enforces the following policies.

1. **Deterministic preflight before expensive fan-out.** After thesis parsing and before research,

   macro, quant, critic, or decision calls, validate the ticker/instrument universe, snapshot
     availability and freshness, hard liquidity filters, and basic risk eligibility. A hard failure
     returns the typed `wait` or `no trade` form with its blocking reason; it does not trigger
     downstream model calls. This preflight never substitutes for the full validation required for
     a recommendation.
2. **Claim-scoped, thesis-local evidence packets.** Full source evidence remains in its durable

   record store. The host writes compact, claim-specific Markdown packets under the active thesis
     workspace: `workspace/theses/<thesis_id>/evidence/`. They hold source IDs, short findings,
     timestamps, direction, and confidence. Agents receive only packets for the claims they are
     evaluating and can retrieve a source excerpt by ID when necessary. These files are derived
     context caches, not authority records, and are retained with the thesis so a resumed chat can
     reuse and revalidate them without redoing completed work.
3. **Incremental critic and decision context.** The critic receives the eligible candidate set

   and claim packets needed to challenge it. The decision receives the candidate table, claim
     ledger, and complete objection ledger, plus evidence detail cited by a material objection or
     otherwise needed to decide. It can retrieve further cited evidence by ID. Neither agent is
     given the entire research bundle by default.
4. **Option-chain context is filtered by default, complete by request.** The host applies

   deterministic quote-age, liquidity, expiry, allowed-structure, and other hard filters before
     preparing model context. It persists the full chain and all exclusions for audit, while the
     quant and decision agents initially see eligible candidates and concise exclusion summaries.
     Both agents have an authorized, provenance-logged host tool call to inspect the full validated
     chain—or a requested strike/expiry slice—when they judge it necessary. This is deterministic
     retrieval, not a sub-agent: the model selects the scope, while host code validates the request,
     reads the immutable snapshot, paginates or slices the response, and returns only matching
     records. The prompt must state that this capability exists; it must not imply that the initial
     filtered context is complete.
5. **Folder-backed portfolio state and startup diff.** `workspace/portfolio_state/` holds the

   latest normalized broker portfolio snapshot and a deterministic diff history. At startup, the
     host fetches fresh broker state, writes the new snapshot, diffs it against the prior one, and
     recomputes only the dependent portfolio calculations affected by changed holdings, cash, tax
     lots, or fills (such as concentration and overlap). The broker remains the authority; the
     folder is a private local cache and audit aid. Reconciliation after execution updates the same
     state so the next startup has a reliable baseline.
6. **Bounded quant build and repair loops.** For each failed gate, return compact structured

   diagnostics—test names, failure values, coverage summary, and mutation survivors—rather than
     raw logs. Cache gate results by tool content hash, cap repair attempts, and return a typed
     blocked/no-recommendation result once the cap is reached. An unchanged tool never reruns its
     full gate merely because a later thesis reused it.
7. **Schema-level output budgets.** Typed schemas impose field-level caps for rationale length,

   citation count, evidence excerpts, and repeated explanation. Agents exchange record IDs and
     concise findings rather than duplicating source prose. A host validator rejects or truncates
     excess nonessential prose without removing required evidence IDs or safety fields.
8. **Measure avoided work, not only token totals.** In addition to the metrics in 14.1, record

   preflight-blocked runs, downstream calls avoided, evidence tokens per claim, option-chain rows
     filtered before model context, full-chain inspection calls, portfolio calculations reused after
     startup diffs, quant repair attempts, and gate-cache hits. The TUI reports these by stage so
     optimizations are kept only when they save cost or latency without reducing evaluation quality.

### 14.3 Thesis-local workspaces and cache scope (added)

The unit of retained analytical context is a thesis, not the application globally. A new chat
creates a new `thesis_id` and a fresh workspace; reopening that thesis resumes its own research
and working context. A user may explicitly import a prior artifact into a new thesis, but no
thesis-specific conclusion, macro interpretation, candidate ranking, or decision rationale is
silently inherited from another thesis.

```text
workspace/theses/<thesis_id>/
  manifest.json       # artifact index, dependency graph, freshness and validity status
  context.md          # concise, current working summary for resumption
  evidence/           # claim-scoped Markdown packets and source references
  macro/              # profile, observations, prior briefs, and delta updates
  snapshots/          # immutable market and portfolio snapshots used by this thesis
  quant/              # tool references, run records, and candidate tables
  decisions/          # objections, decisions, and ticket drafts
```

Every retained artifact records its creation and `as_of` times, dependency/source IDs, freshness
policy, invalidating events, and status (`valid`, `needs_revalidation`, `stale`, or
`superseded`). On resumption, the host loads the thesis manifest and `context.md`, refreshes
always-live inputs such as quotes and option chains, revalidates dependent artifacts, computes a
small delta packet, and reruns only the affected steps. Stable thesis research and valid prior
work are reused; an old narrative never becomes current merely because it is present on disk.

Macro context follows the same scope. The host resolves a thesis-specific macro profile from the
ticker's sector, geography, instrument, and horizon, then stores its observations, synthesis, and
freshness/invalidation rules only under that thesis's `macro/` directory. A resumed financials
thesis can revalidate its rate, credit, and funding modules without repeating settled work; a new
biotech thesis starts with its own regulatory, funding, and risk-appetite requirements rather than
inheriting a bank-oriented macro narrative.

Global reuse of analytical material is limited to resources whose validity is independent of a
thesis: immutable raw provider data subject to its normal data-cache rules, reference cases, and
the gated quant-tool library. Separately, the globally maintained portfolio-state cache is an
operational record of the current account, not reusable thesis analysis; it remains subject to its
own startup-diff and broker-authority rules in 14.2. The thesis workspace stores references to
global resources rather than copies. In particular, `quant/tool_refs.json` pins each used tool's
id, version, content hash, and library path. An optional local symlink may expose that exact
immutable version for ergonomics, but it is never used as unverified authority and it must not
point at a mutable canonical alias. This keeps cross-thesis generalization where it is useful
while preventing stale or irrelevant analytical context from leaking into a new investigation.

## 15. Rollout: recommend-only first

Firas chose not to paper trade. The first week runs in recommend-only mode on his real account.

- **Week one:** the system gives recommendations only. The execution agent exists in the design but is switched off, with no order-submission access. Firas decides whether to place each order himself.
- **Logging at recommendation time:** every recommendation is logged when made, with the underlying price and the option bid and ask. After the week, the log shows what would have happened whether or not he took the trade, giving a live track record with no execution risk.
- **Turning execution on** afterward is a deliberate, separate step, not a rebuild. The human approval gate stays on every order, along with the hard-coded limits in section 9.
- **Minimum before trusting quant tools on live recommendations:** each tool used must have passed the testing gate (7.6), which includes unit tests against known values such as textbook option prices, put–call parity, and implied-vol round-trips.

## 16. Roadmap

The brief's phases come first. Later phases are added.

**Phase 0 — Prototype skeleton** (the brief's "day one prototype", in simulation against fixtures and the Webull sandbox):

- orchestrator, a few parallel agents, and a data layer on one or two APIs;
- the quant agent producing its first Black–Scholes and Greeks tool through the workflow in section 7, which requires a minimal sandbox, registry, and gate;
- project foundation: Python with uv, ruff, mypy, and pytest; config; SQLite schema; `workspace/` layout; Textual TUI shell.

*Exit:* a thesis runs end to end on fixture data and produces a draft ticket.

**Phase 1 — Data layer.**

- Validation rules (8.3), the Parquet and DuckDB cache (8.4), chain snapshot capture, and free-source tools (8.5).
- Smoke-tested against the Webull sandbox.

*Exit:* stale-chain and thin-chain fixtures are rejected or flagged correctly.

**Phase 2 — Quant tool-building workflow.**

- Harden the sandbox, registry, testing gate, reference-case set, canonical-tool rules, runtime bounds, and demotion (section 7).
- The quant agent then builds the bootstrapping tools (7.2) through the workflow: Black–Scholes, Greeks, implied-vol solver, and historical vol, each checked against known values. It continues with payoff/break-even, instrument comparison, and a binomial tree. These are NOT all of the tool families available to the agent, if it deems others necessary, it can create them according to the registration contract.

*Exit:*

- the library is populated entirely by agent-written, gate-passing tools;
- a second run reuses them instead of rewriting;
- a deliberately buggy tool is blocked by the gate.

**Phase 3 — Research, macro, and portfolio agents, plus thesis parsing.**

- The orchestrator's claim schema (section 5), claim confirmation, and the parallel fan-out.

*Exit:* the SNEX thesis parses into claims, each with sourced bull and bear evidence.

**Phase 4 — Critic agent, decision agent, and ticket format.**

- Objection ledger, deterministic hooks, and the rubber-stamp test suite (section 11).

*Exit:* the SNEX fixture meets the pass criteria in section 2.

**Phase 5 — Trade journal, then a week of recommend-only use on the real account.**

- Journal (13.1), exit alerts and `review` (13.2). Execution agent off.

*Exit:* a week of journaled recommendations with prices at recommendation time.

**Phase 6 — Review against baselines.**

- Compare logged recommendations to simple baselines such as just buying shares (section 17), then decide whether to enable human-gated execution with hard limits.

**Phase 7 — Human-gated execution (added).**

- Gateway, approval binding, limit-walk, idempotency, kill switch, and reconciliation. Enabled by a deliberate config change.

*Exit:* one bounded live order goes from approval through reconciled fill.

**Phase 8 — Strategic allocation (retained from v1, owner-confirmed as later).**

- Risk parity, minimum variance, and Black–Litterman views from confirmed theses, using quant tools built through the same workflow. Produces proposals, not orders, by default.

**Phase 9 — Expand asset and strategy support (retained from v1).**

- One capability flag at a time, each with data, quant tools, limits, and tests in place first. Unsupported instruments get a clear explanation and a no-trade outcome.

## 17. Testing and evaluation

- **Quant tools:** tested by the gate (7.6) when they are saved, and checked against runtime bounds on every run.
- **Human-written code:** unit tests on the hard limits, validation rules, the limit-walk, approval binding, the alert rules, and state transitions.
- **Fixtures:** frozen snapshots for SNEX (section 2), the stale December 2025 chain, and a thin chain.
- **Tool-gate tests:** seeded buggy tools must be blocked or demoted. Examples: a wrong sign on a Greek, an off-by-one day count, and a tool that passes its own weak tests.
- **Agent evaluations:**
  - claim parsing: claims are falsifiable and each has an invalidation condition;
  - research citation coverage;
  - critic coverage of known objections;
  - the rubber-stamp suite (section 11);
  - tool reuse rate: the agent searches before writing.
- **Sandbox smoke test:** place, replace, and cancel against the Webull sandbox before execution is enabled.
- **Minimum viable backtest (added; answers brief open question 4):**
  - For each logged recommendation, mark the recommended structure (at mid, and conservatively at bid) at fixed horizons (for example, 5, 20, and 60 trading days) and at exit or invalidation.
  - Compare against baselines with the same dollars at risk: no trade, shares only, and an at-the-money call at the same expiry.
  - Track implied vol paid versus at exit, how often invalidation conditions fired, and fill realism.
  - A one-week sample cannot show edge. It finds process bugs and calibrates tooling.

## 18. Storage and domain model

### 18.1 Stores (brief settled decisions + owner choice of SQLite)

| Store | Contents |
| --- | --- |
| Parquet + DuckDB | Historical prices, corporate actions, earnings dates, chain snapshots. No database server. |
| Markdown + git | Trade journal, `memory.md`, reports (in `workspace/`, its own private repo, gitignored by the code repo). Also the quant tool index (`quant_tools/INDEX.md`). |
| Private workspace folders | Thesis-local research/context caches under `workspace/theses/`, including Markdown evidence packets, macro briefs, snapshots, quant runs, and manifests; plus normalized snapshots/diffs in `workspace/portfolio_state/`. These are derived caches, never the authority for broker state or evidence. |
| Python files in the repo | Saved quant tools (`quant_tools/library/`) |
| SQLite (single file) | LangGraph checkpoints, tickets, approvals, execution events, alert state, and the append-only audit log. This is a file, not a server, and holds the records that need transactions and idempotency. |

### 18.2 Records (retained from v1, extended)

| Record | Purpose |
| --- | --- |
| `risk_config` | Versioned hard limits, filters, scoring weights |
| `account` / `position` / `tax_lot` | Broker state, cost basis, cash. The tax-lot model is kept for later tax features. |
| `market_snapshot` | Timestamped, source-labeled quote, chain, and history references |
| `thesis` / `claim` / `research_evidence` | Section 5; sources with tier and timestamps |
| `quant_result` | Inputs, outputs, tool id/version/hash |
| `objection` / `decision` | Critic objections, dispositions, outcome |
| `ticket` / `approval` | Ticket with content hash; approval bound to that hash and an expiry |
| `execution_event` | Request, idempotency key, broker order ID, fills, reconciliation |
| `tool_version` | Gate results, canonical flag, review status (`unreviewed` / `reviewed` / `demoted`) |
| `alert_rule` / `alert_event` | Exit-alert rules and their evaluations and notifications |
| `audit_event` | Immutable log of instructions, tool calls, decisions, approvals, failures |

## 19. Retained from v1 (areas the brief does not cover)

### 19.1 Conversational memory

- `workspace/memory.md` holds only stable goals, preferences, workflow settings, active-thesis status and review dates, open questions, and explicit artifact pointers. It does not hold reusable evidence synthesis, macro conclusions, candidate rankings, decision rationale, or other thesis analysis.
- Firas can read and edit it directly.
- It is never the authority for holdings, prices, limits, approvals, orders, or credentials.
- Before each run, the orchestrator loads only the relevant stable preferences, workflow settings, and status/pointer excerpts into a bounded context packet. It loads analytical material only from the active thesis workspace or through an explicit artifact import.
- Agents may propose focused edits, which record source and time and preserve user-written sections.
- TUI commands: `memory show`, `memory edit`, `memory history`.

### 19.2 Research protocol

- Prefer primary sources: filings, earnings releases, exchange data, and Form 4 filings.
- Record URL, publisher, publication date, retrieval time, source tier, and the claim supported.
- Separate sourced fact, model inference, and the user's opinion.
- Seek counterevidence for every material claim, and pass it to the critic.
- Flag stale, conflicting, low-quality, or uncited inputs.
- Never treat news or social sentiment alone as grounds for a trade.
- Prompts are versioned and covered by evaluations.

### 19.3 Reports

Local Markdown, CSV, or JSON reports on request, written to `workspace/reports/`.

## 20. Risks

From the brief:

- **False confidence:** a polished ticket can make a weak thesis feel validated.
- **Bad data flowing silently** into the quant agent and producing confident wrong prices.
- **Model agreement bias:** models may side with the thesis unless the critic is forced to argue the other side.
- **No edge:** the system does not find mispricings institutions missed. Treat any claim of alpha with suspicion.
- **Overtrading:** easy execution can encourage more trades than thesis quality justifies.

Added:

- **Buggy saved tools:** a higher risk than usual, because there is no human-written baseline to compare against and tools are saved without prior review. Mitigated by:
  - human-curated reference cases;
  - mutation testing;
  - cross-checks against Webull's reported IV and Greeks;
  - canonical-tool agreement;
  - runtime bounds with automatic demotion;
  - `unreviewed` labels;
  - provenance.
- **Bootstrapping cost:** the first runs spend time and tokens building tools. Mitigated by building the core set in phase 2 before live use.
- **Concentration:** with no per-name cap or warning and shares counted at 30%, one idea can put about a third of the account in one stock, and gaps can exceed 30%. This was a deliberate owner choice, and the ticket shows the numbers.
- **Alert fatigue or a silently dead monitor:** mitigated by deduplication, digests, and health emails.
- **Supply chain:** pin and hash-lock dependencies, and use only official broker packages.
- **Privacy:** keep tracing local and personal data in a separate private repo.

## 21. Decisions made

From the brief's settled decisions:

- **Python for everything;** no Rust in v1.
- **LangChain + LangGraph;** a different model per agent; no single-provider lock-in.
- **Parquet + DuckDB** for history, with no database server.
- **Markdown + git** for the journal, registry, and logs.
- **Quant tools as Python files** with a markdown index.
- **A Docker sandbox** with no network or credentials and read-only data for agent-written code.
- **No paper-trading period;** recommend-only first week; sandbox for plumbing only.
- **Human approval on every order** once execution is enabled; no autonomous trading.
- **The quant agent builds all quant tooling itself;** there are no human-written baseline quant tools (confirmed by Firas).
- **Models per agent:** OpenAI to start; `gpt-6.2-sol` for the decision agent and other strong-tier agents, `gpt-5.3-codex` for quant, and `gpt-6-luna` for cheap-tier agents (section 14).
- **Prompt caching:** stable-prefix prompt layout and per-tier cache settings, with hit rates measured (section 14.1).

From the owner question rounds (November 30, 2026):

- **Scope:** thesis-to-trade is the product. Strategic allocation is phase 8.
- **Allowed structures:** shares, long calls and puts, and vertical debit spreads; no short premium.
- **SQLite** for state, approvals, audit, and checkpoints, instead of v1's PostgreSQL.
- **Interface:** Textual TUI.
- **Saved tools:** used straight away once the gate passes, flagged `unreviewed` for Firas to skim.
- **Data budget:** $0 beyond Webull.
- **Limits:** maximum loss per idea of 10% of equity (shares at 30% of notional); no per-name cap or warning.
- **Exits:** scheduled, notify-only alerts by email, plus an on-demand `review` command.

## Textual conversation and session UX

1. Persist ordered turns per thesis. Gather clarification replies in the composer, bound the dialogue sent to the parser, and show the assembled thesis for editing before claim confirmation.
2. Render public provider text deltas in a transient active response. Show named stages for structured work. On error or cancellation, discard unfinished output and retain the last confirmed state.
3. Support keyboard and slash navigation for new and saved chats. Record provider-reported usage once per completed request and aggregate it by session across restarts. Distinguish missing fields from reported zeros.
4. Keep a scrollable transcript and a reachable composer, help and status on small terminals. Verify clarification, session switching, incremental display and cancellation with recorded events and headless Textual tests. Run the offline suite, Ruff and mypy.

Adapt OpenAI Codex interaction patterns in native Textual widgets. ChatWidget flushes its active cell to history on completion, and the resume picker filters session metadata and opens the selected thread with Enter. Use these patterns for the active response, keyboard picker and compact status. [ChatWidget](https://github.com/openai/codex/blob/main/codex-rs/tui/src/chatwidget.rs) · [Resume picker](https://github.com/openai/codex/blob/main/codex-rs/tui/src/resume_picker.rs)

Filter slash-command hints by the composer prefix and place transient task status above the composer. [Command popup](https://github.com/openai/codex/blob/main/codex-rs/tui/src/bottom_pane/command_popup.rs) · [Status indicator](https://github.com/openai/codex/blob/main/codex-rs/tui/src/status_indicator_widget.rs)

## 2026-12-02 · Terminal interaction and clarification modes

- Use the full terminal width for conversation, composer, and footer. Terminal paste preserves multiline drafts until Enter. F4 copies selected output, the current notebook section, or the latest answer. Local macOS uses pbcopy. Other terminals can accept OSC 52 or use native selection and Copy.
- Use /mode before submitting a thesis or during claim review to switch between Relaxed (default) and Hands-on. Reopening a saved chat restores its mode. Relaxed proceeds with labeled assumptions for minor uncertainties. Hands-on can offer a consequential optional question. Enter a numbered choice, write your own answer, or use /skip to start research with the displayed assumptions. Required ambiguities still need an answer or /edit. Research confirmation does not approve a ticket.
