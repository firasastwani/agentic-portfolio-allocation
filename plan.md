# Agentic Trading Thesis System — Plan (v2)

This plan merges the original portfolio-allocation plan (v1 of this file) with the "Agentic Trading Thesis System" design brief. Where the two disagreed, this document records the resolution and the reason. Owner decisions from the November 30, 2026 question round are recorded in section 23. Items still open are in section 24.

Treat every market fact in this document (prices, earnings figures, dates) as unverified until it is re-checked against a primary source.

## 1. Owner, goal, and honest framing

- **Owner:** Firas, a new CS graduate interested in quantitative finance, systems programming, and Rust. He trades money he can afford to lose, aiming for high growth, and wants to learn institutional-style process for when he has more capital.
- **Core goal:** Firas states an investment thesis in plain language. The system tests it, works out the best way to express it given his current portfolio, and produces a reviewable trade ticket. Only with his explicit approval does it place an order.
- **What the system is not:** It does not generate alpha and does not make a thesis more likely to be right. It improves execution quality and protects against *process* mistakes: wrong instrument, overpaying for implied volatility, illiquid contracts, oversizing, FOMO, stale data, and unexamined counterevidence.
- **Framing to preserve everywhere, including in the UI:** the thesis still has to be right. The system covers execution mistakes, not thesis mistakes.
- **Secondary goal (later phase):** portfolio-level strategic allocation and rebalance proposals, carried over from plan v1 (section 21, phase 9).

## 2. Guiding principles

- **Agentic interpretation, deterministic finance.** LLMs parse theses, research, argue, and explain. Code calculates prices, Greeks, volatility, sizing, limits, and orders. An LLM never produces a number that is used in a ticket without that number coming from a tool.
- **Agent-written code is still code, but it is untrusted until proven.** The quant agent may write new tools (section 10). They run sandboxed and pass a testing gate. Safety-critical code stays human-written and fixed (section 10.6).
- **Recommendation before execution.** Every trade starts as a ticket. Execution is off at launch and, once on, every order needs explicit approval of the exact ticket.
- **Adversarial by design.** A critic argues against every thesis and ticket, and a decision step must answer each objection on the record. This counteracts model agreement bias.
- **Evidence and reproducibility.** Every ticket stores the data snapshot, sources, tool versions, model and prompt versions, and assumptions needed to reproduce it.
- **Fresh data or no ticket.** Stale, unlabeled, or inconsistent market data stops the workflow rather than flowing silently into calculations.
- **Broker independence.** The system talks to a broker interface. Webull (official Python SDK) is the live adapter. A fake broker exists only for automated tests.
- **Staged capability.** An instrument type or strategy is only recommended when its data, analytics, and risk rules are implemented and tested. Unsupported requests get a clear explanation and a no-trade outcome.
- **No edge assumption.** Treat any output that looks like a mispricing institutions missed with suspicion.

## 3. Scope and non-goals

### In scope for the first usable release

- Thesis intake, claim parsing, and evidence gathering for US-listed stocks and ETFs.
- Instrument comparison and tickets for: shares, long single-leg calls and puts, and vertical debit spreads, opening and closing only.
- Portfolio context: holdings, cost basis, cash, concentration, and overlap with the new idea.
- Public research: filings, earnings materials, insider activity, news, and macro context, with citations.
- Critic and decision steps with a full objection ledger on every ticket.
- Automatic trade journal written at recommendation time.
- Scheduled, read-only exit alerts on open positions. They notify Firas and never trade or open tickets (section 16.2).
- A recommend-only week on the real account, then optional human-gated execution through Webull.
- Local Markdown, CSV, and JSON reports on request.

### Later phases

- Agent-authored quant tools beyond the core library (section 10).
- Strategic allocation and rebalancing: risk parity, minimum variance, Black–Litterman.
- Other asset classes and strategies, one at a time, behind capability flags.

### Out of scope

- Autonomous or scheduled trading, rebalancing, or order management. Scheduled alerts are allowed only as notifications.
- Short premium strategies (naked or cash-secured short options, credit spreads), margin, and futures.
- Tax-loss harvesting or tax optimization. The tax-lot data model is kept so this can be added later.
- A web dashboard.
- Claims of regulated personalized advice, performance guarantees, or alpha.
- Treating news or social sentiment alone as grounds for a trade.

## 4. First test case: SNEX (StoneX Group), November 2026

This thesis motivated the design and becomes the first end-to-end evaluation fixture. **Every fact below must be re-verified and captured as a frozen, timestamped data snapshot before use.** The options chain was never retrieved live, so no implied volatility or premium numbers exist yet.

**Thesis as stated** (to be parsed into claims, section 7):

1. The stock's drop after the fiscal Q4 report on November 19 was an overreaction. Reported: revenue beat estimates and fiscal-year net income was a record, but EPS of $0.66 missed consensus and the stock fell about 27% in one session.
2. High-volatility, high-volume markets favor a broker like StoneX, and historical price data supports that.
3. The right instrument is a long-dated call bought alongside shares he already owns.

**What happened:** he bought shares and bid the midpoint on a July 16, 2027 call. It did not fill because the chain is thin with wide spreads.

**The system must answer, with numbers:**

- How much implied volatility premium the target strikes carry versus historical and forecast realized volatility, and across expirations.
- Which strike and expiry give the best leverage per unit of volatility cost, and whether a call spread is better.
- Break-even at expiry and the stock move needed to reach it.
- Whether the chain is liquid enough to trade at all, and a fill plan if it is.
- An exit plan and explicit invalidation conditions.

**The critic must raise at least:** weakness concentrated in the volume-sensitive Institutional and Self-Directed/Retail segments (which cuts against claim 2); net insider selling over the past year; announced shareholder law-firm investigations (no findings yet); the next earnings report (likely February) can gap the stock either way; and post-crash implied volatility makes calls expensive.

**Pass criteria for the fixture:** the ticket shows an implied-versus-historical volatility comparison and an instrument comparison table that includes "shares only". The thin chain is flagged with spread and open-interest figures. Every critic point above appears in the objection ledger with a disposition. No number on the ticket lacks a tool provenance.

## 5. Architecture

### 5.1 Layers

```text
Interface (Textual TUI chat + ticket review)      Exit-alert monitor (scheduled, read-only)
    |                                                  uses market-data + portfolio + alerts only
    |
Agent runtime (LangGraph StateGraph, SQLite checkpointer)
    |   LLM roles: thesis parser, research, macro, quant analyst, critic, decision
    |
Deterministic services (plain Python, no LLM)
    +-- Market-data service ------ Webull SDK, validation, Parquet/DuckDB cache
    +-- Portfolio service -------- positions, cash, lots, exposures, overlap
    +-- Quant core --------------- pricing, Greeks, IV, realized vol, scenarios
    +-- Tool library ------------- registry + sandbox runner for agent-written tools
    +-- Instrument selector ------ candidate generation, filters, scoring
    +-- Risk & sizing ------------ hard limits, sizing rules, pre-trade checks
    +-- Ticket & journal --------- ticket rendering, journal writer
    +-- Alert rules -------------- exit/invalidation condition evaluation, notifier
    +-- Execution gateway -------- approval check, limit-walk, Webull orders
    |
Storage: SQLite (state, approvals, audit) | Parquet + DuckDB (market history)
         | Markdown + git (journal, tool index, memory.md)
```

The TUI and the agent runtime stay thin. Every deterministic service must be callable and testable without an LLM, LangGraph, Webull, or the TUI. The graph imports services; services never import the graph.

### 5.2 Why some brief "agents" are services

The brief describes market-data, portfolio, and execution *agents*. In this plan they are deterministic services that run as graph nodes, with no LLM inside:

- **Market data:** the December 2025 cached-chain incident from the design conversation shows that staleness checks must be code that cannot be talked out of a rejection.
- **Portfolio:** holdings and cost basis are facts to retrieve, not things to interpret.
- **Execution:** an LLM must never hold an order-placement tool (section 15).

This removes model calls from paths where they only add cost, latency, and a chance of a changed number. The LLM roles receive these services' typed outputs.

### 5.3 Graph flow

Read-only work runs in parallel. Anything that writes or depends on earlier results runs in sequence.

```text
START
 -> load_context            (svc: memory.md excerpts, active limits, portfolio summary)
 -> parse_thesis            (LLM, strong tier: Thesis + Claims, section 7)
 -> confirm_claims          (interrupt: Firas confirms or edits the parsed claims)
 -> fan-out, read-only, in parallel:
      market_data           (svc: quote, chain, history; validated and labeled)
      portfolio             (svc: holdings, exposure, overlap with idea)
      research              (LLM, research protocol, bull/bear evidence per claim)
      macro                 (LLM over data tools: rates, Fed path, credit, sector)
 -> data_gate               (svc: stale or inconsistent data ends the run with an explanation)
 -> quant                   (svc core calcs + LLM quant analyst choosing and explaining tools)
 -> instrument_selection    (svc: candidates, hard filters, scored comparison table)
 -> critic                  (LLM, strong tier, ideally a different model family)
 -> decision                (LLM, strongest tier: objection ledger and outcome)
 -> size_and_limits         (svc: final sizing; hard limits that no LLM can override)
 -> render_ticket           (svc: ticket + journal entry written at recommendation time)
 -> approval                (interrupt: approve / edit / reject)
 -> if execution disabled:   journal "recommended, placed manually / not placed"
    if execution enabled:    revalidate -> execution gateway -> reconcile -> journal
END
```

An edit at `approval` goes back to `size_and_limits` for changes to size or price. It goes back to `instrument_selection` for a change of structure. Either way, a fresh ticket is rendered and approved again.

### 5.4 Framework decision

LangGraph for orchestration, LangChain model integrations so each role can use a different provider. Reasons:

- Avoids lock-in to one model provider (the Claude Agent SDK and Google ADK were both considered).
- The explicit graph matches the fixed pipeline above.
- Parallel fan-out is native, and `interrupt()` / `Command(resume=...)` is a mature human-gate mechanism.
- Checkpoints support resume and replay of past runs.

Constraints this places on the design:

- **Approval authority lives in the `approval` table, not in graph state.** A checkpoint or resumed interrupt is never evidence of approval (section 15).
- **Interrupted nodes re-run from the top on resume,** so any side effect before an `interrupt()` must be idempotent.
- **Graph state holds IDs** (`thesis_id`, `snapshot_id`, `ticket_id`, `evidence_ids`), not large records. Checkpoints are pruned on a retention schedule.
- **Trade-path nodes run with `durability="sync"`.**
- **Tracing stays local or self-hosted** (OpenTelemetry or a self-hosted tracer), since prompts contain personal financial data. Hosted LangSmith is off by default.

## 6. Roles

| Role | Kind | Model tier | Inputs | Outputs | Tool tier |
| --- | --- | --- | --- | --- | --- |
| Thesis parser (orchestrator job 1) | LLM | Strong | Raw thesis, memory excerpts, portfolio summary | `Thesis` with `Claim`s | Read |
| Router (orchestrator job 2) | Graph edges | — | Thesis, intent | Which branches run | — |
| Limits enforcer (orchestrator job 3) | Service | — | Candidates, portfolio, config | Pass/fail, max size | Analyze |
| Market data | Service | — | Ticker, contracts | Labeled, validated data | Read |
| Portfolio | Service | — | Account | Holdings, exposure, overlap | Read |
| Research | LLM | Cheap for fetch/summarize, strong for synthesis | Claims | Evidence per claim (bull and bear), citations | Read |
| Macro | LLM | Cheap or mid | Ticker, sector | Rates, Fed path, credit, sector notes with sources | Read |
| Quant analyst | LLM over services | Strong | Validated data, claims | Tool choices, explanation of results | Analyze |
| Critic | LLM | Strong, different family if available | Everything above | Objections with severity and evidence | Read |
| Decision | LLM | Strongest | Everything above + critic output | Objection ledger, outcome, "what would change my mind" | Propose |
| Execution gateway | Service | — | Approved `ticket_id` | Orders, fills, reconciliation | Execute |

The quant analyst can choose which tool to run, propose new tools (section 10), and explain results. It cannot edit or override any computed value. The ticket reads numbers from tool outputs, not from the analyst's text.

### Tool permission tiers

| Tier | Examples | Permission |
| --- | --- | --- |
| Read | Quotes, chains, history, portfolio, research | Available whenever relevant. |
| Analyze | Pricing, Greeks, scenarios, instrument scoring, reports | Available whenever relevant. |
| Propose | Create a thesis, ticket, or journal entry | Allowed; not executable. |
| Execute | Submit, replace, or cancel broker orders | Execution gateway only, never an LLM. Requires execution enabled + approval row + fresh revalidation. |

## 7. Thesis and claim schema

The parser turns free text into falsifiable claims. Firas confirms the parse before any research runs, because everything downstream is anchored to it.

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
    stated_instrument: str | None    # parsed as an "instrument" claim to be tested, not obeyed
    parser_model: str
    parser_prompt_version: str
    confirmed_by_user_at: datetime | None
```

Rules:

- Every claim needs at least one invalidation condition. The parser asks Firas when it cannot form one.
- An instrument preference ("buy a long-dated call") is a claim to test against alternatives, not an instruction.
- Claim status is set from cited evidence by the decision step, never by the parser.

## 8. Quant design

### 8.1 Core library (human-reviewed, fixed)

Required before any live recommendation, each with known-value tests:

- Black–Scholes(–Merton) price and Greeks (delta, gamma, vega, theta, rho), with dividends. Used mainly to translate between price and implied volatility.
- Implied-volatility solver (bracketed Newton with bisection fallback). Tested by round-tripping prices and by agreement with Webull's reported `imp_vol` within tolerance. Differences are logged, not hidden.
- American exercise: Cox–Ross–Rubinstein binomial tree, checked against the Black–Scholes limit for non-dividend calls.
- Realized volatility: close-to-close, Parkinson, Garman–Klass, and Yang–Zhang estimators over several windows.
- Break-even, payoff at expiry, and scenario grids over price × implied vol × time.
- Probability measures, reported side by side and clearly labeled: risk-neutral (from implied vol) and realized-vol-based lognormal. Delta is only a rough proxy for the probability of finishing in the money.

Test requirements: textbook price tables, put–call parity, monotonicity and bounds (call price rises with spot and vol, and stays between intrinsic and spot), IV round-trips, and tree convergence.

### 8.2 Extended models (agent-authored via the tool library, section 10)

Added only when a situation calls for them: an SVI-fitted, arbitrage-checked volatility surface; local volatility (Dupire); stochastic volatility (Heston, SABR); finite-difference pricers; Monte Carlo for path-dependent payoffs; and GARCH-family or high-frequency realized-vol forecasts.

### 8.3 Options knowledge to encode

These are rules of thumb that become computed checks, not assumptions:

- **Leverage tradeoff:** far out-of-the-money calls give more percentage leverage but carry more volatility premium and a higher chance of expiring worthless. Deep in-the-money calls behave like stock and pay less "fear premium". A 0.40–0.50 delta middle zone is a starting hypothesis, computed per case.
- **Post-crash implied vol:** near-dated implied vol is usually inflated most. Long-dated is often less inflated. Always compare across the term structure.
- **Earnings ramp and crush:** concentrated in near-dated options. Long-dated contracts are only mildly affected. Do not assume the volatility premium paid now is protected into earnings.
- **Spreads:** call spreads reduce vega exposure and cost, cap upside, and may fill worse in thin chains (two legs).
- **Exits:** set the target before entry, consider scaling out (for example, sell half after the contract doubles), and avoid holding into the final months when time decay accelerates.

### 8.4 Instrument selection (auditable)

Deterministic, with the LLM only explaining the result:

1. **Generate candidates:**
   - Always include "shares only" and "no trade".
   - Bullish theses: long calls across expiries that cover the thesis horizon with margin to spare, at deltas of about 0.30–0.80, plus vertical call spreads on liquid strikes.
   - Bearish theses: the mirror set, using puts.
   - Add or size up shares as an alternative to any option.
2. **Hard filters** (configured and versioned):
   - Quote age.
   - Minimum open interest and volume.
   - Maximum bid–ask spread as a percentage of mid.
   - Expiry at least the thesis horizon × a buffer, so the exit plan avoids the final months.
   - Maximum loss within the per-idea limit (10% of account equity, 8.5).
3. **Metrics per candidate:**
   - Debit and maximum loss.
   - Break-even, and the move required as a percentage and in standard deviations.
   - Implied vol versus realized and forecast vol (ratio and spread), and its position on the term structure.
   - Delta, vega, and theta per dollar.
   - Leverage (delta × spot / premium).
   - Payoff under the claim-derived bull, base, and bear scenarios.
   - Both probability measures.
   - A fill-risk score from spread and open interest.
4. **Rank** with a transparent weighted score whose weights live in a versioned config file. Also show the Pareto-efficient set, so a single number does not hide tradeoffs.
5. **Persist the full comparison table** (including filtered-out candidates and the filter that removed each) with the ticket.

### 8.5 Sizing

- Sizing is a deterministic risk budget. The hard limit is **maximum loss per idea of 10% of account equity**, measured at the time of the ticket:
  - long options and debit spreads: maximum loss is the total debit plus estimated fees;
  - shares: maximum loss is **30% of notional**, configurable. A share purchase can therefore be up to about a third of account equity per idea.
    - This is an assumed loss, not a guaranteed one: a single-session gap can exceed it (SNEX reportedly fell about 27% in one session). The ticket shows the loss at the full 30% and at a 50% stress next to each other.
- The limit counts only the new trade, not existing holdings in the same name.
- **No cap and no warning on the share of the account in one name.** Post-trade concentration (stock plus option delta-equivalent exposure) is computed and shown as a plain number on every ticket. The critic may raise it like any other objection but is not required to.
- Kelly is shown only as an upper-bound reference using a fractional multiplier. The system cannot estimate edge, so Kelly is never the sizing input.
- Unresolved material objections from the decision ledger apply a configured size haircut (section 11).

## 9. Thin chains and fill strategy

Default buy-side limit-walk for options (mirror it for sells):

1. Compute `max_price = min(ask, model_fair_upper, budget_cap)`.
   - `model_fair_upper` prices the contract at the higher of current implied vol and the realized-vol forecast, plus a configured tolerance.
2. Start at mid. Step by `max(tick, k × spread)` with `k` around 0.10, waiting a configured interval between steps.
3. Re-anchor to the new mid if the quote moves, but never above `max_price`. If the underlying moves more than a configured percentage, stop and revalidate.
4. Limit orders only, day duration, no market orders on options, and a maximum step count.
5. **On exhaustion:** cancel, report no-fill with the last quote, and propose alternatives: a higher-open-interest strike, a single leg instead of a spread, or shares.

In recommend-only mode, the ticket prints this ladder so Firas can work the order by hand. The same algorithm later runs inside the execution gateway, which re-checks approval and limits on every replace.

## 10. Persistent tool library (agent-authored quant tools)

### 10.1 Layout

```text
src/thesis_system/quant/core/        # human-written, fixed (section 8.1)
src/thesis_system/quant/library/     # promoted agent-written tools
tools_scratch/                       # untested drafts (gitignored)
tools/INDEX.md                       # human-readable registry, generated
tools/registry.yaml                  # machine-readable: id, version, hash, I/O schema, assumptions, status
```

One module per tool. Each module has a docstring stating inputs, outputs, units, assumptions, and known limits.

### 10.2 Workflow

1. The agent searches the registry (by name, description, and I/O schema) before writing anything.
2. If no suitable tool exists, it writes one in `tools_scratch/` and runs it in the sandbox.
3. The tool must pass the gate (10.3) before promotion.
4. A tool that passes the gate is **promoted automatically** and can feed live recommendations straight away. It is flagged in `tools/INDEX.md` and the TUI as `unreviewed` until Firas skims it and marks it `reviewed`. Section 10.4 lists the controls that make automatic promotion safe.

### 10.3 Testing gate

A tool is promoted only when all of these pass:

- **Known-value tests** supplied with the tool, plus property tests (parity, bounds, monotonicity, symmetry where relevant).
- **Cross-check against the core library** wherever the two overlap. For example, an SVI-surface pricer must reproduce market prices within tolerance at fitted points and agree with Black–Scholes where it reduces to it.
- **Deterministic output** under fixed seeds and identical inputs.
- **Static checks:** type check, lint, and no imports outside an allowlist (numpy, scipy, pandas, polars, the core library).
- **Independent reference cases.** Where a human-curated reference set exists for the tool's category (`tools/reference_cases/`, for example textbook option prices or published SVI fits), the tool must pass it. The agent cannot edit these files.
- **Test strength.** The agent writes both the tool and its tests, so weak tests are the main failure mode. A mutation-testing score above a configured threshold and a minimum branch coverage are required.
- **Differential check.** Where possible the tool is compared against a second, independent method (for example, Monte Carlo against a closed form, or a finite-difference pricer against a binomial tree).

### 10.4 Controls for automatic promotion

Firas chose automatic promotion with later skimming. Without a human review before use, these controls apply:

- **Core values take precedence.** Wherever the core library (8.1) computes a quantity, the ticket uses the core value. An agent-written tool can only add quantities the core does not compute, such as a surface fit or a vol forecast. It cannot replace a core one.
- **Labeled on the ticket.** Any number produced by an `unreviewed` tool carries that label and the tool id on the ticket and in the journal.
- **Runtime sanity checks.** Every library tool declares output bounds (for example, implied vol between 0 and 5, prices within no-arbitrage bounds). A result out of bounds, or diverging from the core library beyond tolerance, fails the run and automatically demotes the tool.
- **Demotion propagates.** A demoted tool is removed from live use, and every journal entry and open ticket that used it is flagged.
- **Review queue.** The TUI shows how many promoted tools are still `unreviewed` at session start.

### 10.5 Sandbox

Agent-written code runs in a Docker container with:

- no network;
- no credentials or environment secrets mounted;
- read-only mounts of the Parquet cache and the core library;
- a non-root user with dropped capabilities and a read-only root filesystem except a scratch volume;
- CPU, memory, and wall-time limits.

Results return as JSON over stdout and are schema-validated by the host.

### 10.6 Code that stays human-written

These components are never written or modified by an agent:

- Execution gateway, broker adapters, and the limit-walk.
- Hard risk limits, sizing, and their configuration loader.
- Market-data validation and the cache freshness rules.
- Approval binding, kill switch, and journal and audit writers.
- The quant core library (section 8.1).
- The sandbox runner, the promotion gate, and the runtime sanity checks (10.4).
- The exit-alert monitor and notifier (16.2).

### 10.7 Provenance

Every result records the tool id, version, content hash, and git commit. A past ticket can be re-run with exactly the tools that produced it. Demoting a tool flags every journal entry that used it.

## 11. Critic and decision steps

### 11.1 Critic

- Receives everything: claims, evidence, quant results, comparison table, and portfolio context.
- Must argue the opposite case. Each objection carries a severity (`fatal`, `material`, `minor`), the claim or ticket field it targets, and evidence IDs or an explicit "inference" label.
- Runs on a different model family from the decision step when one is available, to reduce shared blind spots.

### 11.2 Decision

- Runs on the strongest available model.
- Gives each objection a disposition:
  - `accepted`: the trade changes, with how;
  - `rebutted`: requires cited evidence IDs;
  - `unresolved`: the open question and what would settle it.
- Outcome is one of: `proceed`, `proceed_modified` (structure or size changed), `wait_for_evidence` (names the evidence and a review date), or `reject`.
- Must state what would change its mind, and its reasoning is written to the journal.

### 11.3 Deterministic hooks

- A `fatal` objection that is not rebutted with evidence forces `wait_for_evidence` or `reject`.
- Each unresolved `material` objection applies a configured size haircut.
- Evidence weighting uses explicit source tiers: primary filings and exchange data, then reputable press, then analysts, then social. It also considers recency and whether the item is fact or inference. The decision must cite evidence, not adjectives.

### 11.4 Rubber-stamp tests (evaluation suite)

- **Planted-flaw theses** (earnings in two days with implied vol far above realized, zero open interest, a position whose maximum loss exceeds the per-idea limit) must end in `reject` or `wait_for_evidence`.
- **Objection-strength sensitivity:** the same case with strong versus weak critic objections must produce materially different outcomes or sizes.
- **Direction flip:** a thesis and its inverse on the same data must not both `proceed` at full size.
- **Structural checks:** every objection has a disposition, every `rebutted` cites evidence, and every ticket shows the full ledger.
- **Proceed-rate monitoring:** an alarm fires when the share of `proceed` outcomes over recent runs exceeds a configured threshold.

## 12. Trade ticket

Every ticket contains:

- Thesis claims with their confirm and invalidate conditions and current status.
- Chosen instrument, strike, expiry, and quantity, plus the full comparison table (including "shares only").
- Limit price, fill ladder (section 9), and quote timestamps.
- Position size, maximum loss in dollars and as a percentage of the account, and post-trade concentration.
- Implied vol paid versus realized and forecast vol; break-even.
- Exit plan: target, scale-out rule, time stop, and invalidation triggers.
- The full critic objection ledger with decision dispositions, shown in full and never summarized away.
- Decision outcome and "what would change my mind".
- Provenance: data snapshot ID, tool versions, model and prompt versions.
- The standing disclaimer: the system checks execution, not whether the thesis is right.

## 13. Data and brokerage layer (Webull)

### 13.1 Verified on November 30, 2026 (re-check before building)

- **Official Python SDK:** `webull-openapi-python-sdk`, Python 3.8–3.14. It covers trading (stocks, options, futures, crypto), HTTP market data, real-time MQTT streams, and gRPC order events.
- **Option snapshot** (`get_option_snapshot`) returns bid/ask, last, volume, and per the official sample also `imp_vol` and Greeks (delta, gamma, theta, vega, rho).
  - Up to 20 symbols per query, about 60 requests per minute.
  - Option history bars are rate-limited to about 1 request per second.
  - Option market data requires a market-data subscription.
- **Official MCP server:** `webull-inc/webull-openapi-mcp`.
  - Includes order-placement tools (`place_option_single_order`, `place_option_strategy_order`, and others).
  - Defaults to the UAT sandbox.
  - Supports `WEBULL_TOOLSETS` to exclude trading.
- **Test credentials:** public test credentials and a sandbox (`uat`) environment exist.

### 13.2 Decisions

- **The system uses the official Python SDK directly** inside deterministic services. No agent is given the Webull MCP server, because its trading tools would bypass the execution gateway.
- Firas may use the MCP server interactively in his editor for exploration, with `WEBULL_TOOLSETS=market-data,instrument`.
- **Only official Webull packages.** Unofficial Webull MCP servers and SDKs are banned. Pin versions and review release notes before upgrading.
- **Sandbox smoke test only:** UAT is used to check order plumbing before execution is ever enabled. There is no paper-trading period.
- **Compute IV and Greeks ourselves as well,** and log disagreement with Webull's values beyond tolerance.
- **No paid data beyond Webull.** The data budget is $0, so the second source and all research inputs are free (13.5).

### 13.3 Validation rules (market-data service)

- Every record carries `source`, `retrieved_at`, `as_of`, and a label: `live` or `cached_historical`.
- Reject live quotes and chains older than a configured age during regular trading hours.
  - Outside trading hours, data is labeled "market closed, last quote at …" and is allowed for analysis only.
  - Limit prices must be refreshed before any order.
- Reject a chain whose embedded underlying price disagrees with the live quote beyond a tolerance. This is the December 2025 snapshot failure from the design conversation.
- Cross-check the underlying price against the free second source (13.5). Free quotes are often delayed, so the tolerance scales with the source's stated delay and the stock's realized volatility. The check catches gross errors (wrong ticker, a days-old snapshot, an unadjusted split), not small ones.
- Flag crossed or locked markets, zero bids, and missing open interest.
- The quant core refuses inputs that are not labeled `live` (for current pricing) or `cached_historical` (for history).

### 13.4 Historical cache

- **Storage:** Parquet partitioned by ticker and interval, queried with DuckDB. DuckDB also computes which date ranges are missing before any API call.
- **Cached:** daily and intraday history, corporate actions, and past earnings dates.
- **Never cached as current:** quotes, chains, bid/ask, and implied vol.
- **Adjustments:** raw prices and corporate actions are stored separately so adjustments can be recomputed. A new split or dividend invalidates the affected ranges.
- **Provisional sessions:** the last few sessions are treated as provisional and refreshed.
- **Option history is captured by us.** Every chain the system fetches for a recommendation is saved as a snapshot, which also feeds the journal and the backtest.

### 13.5 Free data sources

The budget for data beyond Webull is $0. The Webull options market-data subscription and LLM usage are separate costs. Check every source's current terms and limits before building.

| Need | Source | Notes |
| --- | --- | --- |
| Live quotes, chains, IV, Greeks, history | Webull official SDK | Primary source for everything price-related. |
| Fundamentals, financial statements, insider and institutional data, news | Webull OpenAPI (the official MCP docs list these) | Confirm the SDK exposes the same endpoints. Treat as secondary to filings. |
| Filings, earnings releases, insider transactions | SEC EDGAR APIs | Free and primary. Earnings releases are usually 8-K exhibit 99.1; insider trades are Form 4. EDGAR requires a descriptive User-Agent and enforces a request-rate cap. |
| Rates, inflation, credit spreads | FRED API (free key) | Feeds the macro role. |
| Second price source (cross-check, history backup) | A free daily-history or delayed-quote API, chosen during phase 1 | Prefer official free tiers over scrapers. Unofficial scrapers such as `yfinance` are a last resort, labeled as such, and never the only check. |
| Earnings call transcripts, analyst notes | No reliable free source | A known gap. Research uses earnings releases, 10-Q/10-K text, and company investor-relations material instead, and says so when a claim depends on a call or analyst view it could not read. |
| General web and news search | The selected LLM provider's built-in web search, or a free-tier search API | Decided with model selection (section 19). |

## 14. Storage and domain model

### 14.1 Stores

| Store | Contents | Why |
| --- | --- | --- |
| SQLite (single file, WAL mode) | LangGraph checkpoints, theses, claims, evidence, tickets, approvals, execution events, append-only audit log | Transactions and constraints for approvals and idempotency, with no server |
| Parquet + DuckDB | Market history, chain snapshots | Columnar analytics and gap detection |
| Markdown + git (separate private repo) | Trade journal, `memory.md`, reports | Readable and diffable, with history |
| Markdown/YAML in the code repo | Tool index and registry | Reviewed alongside code |

This replaces v1's PostgreSQL choice: the brief rules out a database server. Markdown alone cannot safely hold approval state and idempotency keys, so SQLite holds those, and the journal is rendered from the same records.

Personal data (journal, memory, reports, snapshots) lives in a `workspace/` directory that is its own private git repo and is gitignored by the code repo. The code can then be shared without exposing positions.

### 14.2 Records

| Record | Purpose |
| --- | --- |
| `risk_config` | Versioned hard limits, filters, scoring weights, sizing haircuts |
| `instrument` | Symbol, type, exchange, contract terms, supported capabilities |
| `account` / `position` / `tax_lot` | Broker state, cost basis, cash |
| `market_snapshot` | Timestamped quote, chain, and history references with source labels |
| `thesis` / `claim` | Section 7 |
| `research_evidence` | Source URL, publisher, published and retrieved timestamps, supported claim, tier, fact/inference |
| `quant_result` | Inputs, outputs, tool id/version/hash |
| `candidate_comparison` | Full instrument table, including filtered candidates |
| `objection` / `decision` | Critic objections, dispositions, outcome, "what would change my mind" |
| `ticket` | Section 12, with a content hash |
| `approval` | Ticket hash, expiry, snapshot ID, approver action, timestamp |
| `execution_event` | Broker request, idempotency key, broker order ID, fills, reconciliation |
| `journal_entry` | Markdown entry with a structured header, linked to the ticket |
| `tool_version` | Registry entry, gate results, review status (`unreviewed` / `reviewed` / `demoted`) |
| `alert_rule` | Condition derived from a ticket's exit plan or invalidation conditions, the position it watches, and active/expired status |
| `alert_event` | Evaluation time, data snapshot, condition result, notification sent, acknowledged time |
| `audit_event` | Immutable log of instructions, tool calls, decisions, approvals, failures |

## 15. Execution and safety controls

- **Execution starts disabled.** Enabling it is a deliberate config change (`execution.enabled`), recorded in the audit log, and not a rebuild.
- **No autonomous orders.** Every order traces to an approval of an exact ticket hash.
- **The execution gateway accepts only a persisted `ticket_id`.** It verifies an unexpired approval bound to that ticket hash and snapshot, re-runs data validation and all limits, then submits with an idempotency key. Resumed or replayed graph steps therefore cannot double-submit.
- **Hard limits live in versioned config, enforced in code, and cannot be changed by any agent:**
  - maximum loss per idea: 10% of account equity at ticket time (definition in 8.5);
  - maximum daily order count and notional;
  - only allowed structures: shares, long calls and puts, and vertical debit spreads, opening and closing only (no short premium).

  There is deliberately **no per-name concentration cap or warning**. Concentration is shown as a number on every ticket (8.5).
- **Global kill switch,** checked on every gateway call.
- **No LLM ever holds a broker trading tool.**
- **Credentials** come from the environment or OS keychain, never from prompts, logs, or the database. The sandbox never sees them.
- **Reconciliation:** submitted orders and fills reconcile into portfolio state. Partial fills, rejections, and replaces are surfaced clearly.
- **Overtrading guard:** the TUI shows the count of tickets and trades this week, and the configured daily order limit applies.

## 16. Trade journal and exit alerts

### 16.1 Journal

Written automatically when a ticket is rendered, whether or not the trade is placed. Example file: `workspace/journal/2026-11-30-SNEX-<ticket-id>.md`.

```md
---
ticket_id: ...
thesis_id: ...
ticker: SNEX
structure: long_call
strike: ...
expiry: 2027-07-16
quantity: ...
underlying_at_rec: ...
bid_at_rec: ...
ask_at_rec: ...
iv_paid: ...
realized_vol_ref: ...
max_loss: ...
outcome: proceed | proceed_modified | wait_for_evidence | reject
placed: manual | gateway | not_placed
exit_iv: null
exit_price: null
---
## Thesis and claims
## Evidence summary (with sources)
## Instrument comparison
## Critic objections and dispositions
## Decision reasoning and what would change my mind
## Exit plan and invalidation conditions
## Review log
```

Exit price and exit implied vol are filled in when Firas records an exit or runs `review`. The alert monitor appends each alert it fires to the entry's review log.

### 16.2 Exit alerts (scheduled, read-only)

Firas chose scheduled checks that notify him but never trade. This is the one exception to v1's "no background monitoring" rule, and it is fenced in:

- **What it watches:** each placed position with a ticket gets `alert_rule`s generated deterministically from the ticket:
  - price target and scale-out level;
  - stop or invalidation price levels;
  - time stop (for example, a number of months before expiry);
  - days to the next earnings date;
  - a configured percentage loss of premium;
  - an implied-vol change since entry.
- **What it cannot evaluate:** event or qualitative invalidation conditions ("law-firm investigation produces findings", "segment volumes keep falling"). The monitor flags these as due for review on their `observe_by` date, and the check runs in the next TUI session.
- **How it runs:** a separate scheduled process (cron, systemd timer, or launchd) during market hours at a configured interval. It respects Webull rate limits and runs every check through the same market-data validation.
- **What it cannot do:** no LLM calls, no ticket creation, no orders. It does not import the execution gateway. Ideally it uses Webull credentials restricted to market data and account read access, if Webull's key permissions allow that.
- **Notifications by email,** through a notifier interface so other channels can be added later:
  - **Sending:** SMTP with an app-specific password, or a transactional email service's free tier. Credentials come from the environment or OS keychain and are separate from Webull's.
  - **Content:** only what is needed to act: ticker, which rule fired, the observed value, data timestamp, and the ticket id. No account value, position size, or P&L, because email passes through third-party servers. Details are in the TUI.
  - **Noise control:** alerts are deduplicated and rate-limited per rule, with an optional end-of-day digest.
  - **Monitor status:** if the monitor cannot run or cannot get valid data, it emails a "monitor not running / data unavailable" notice. A daily "monitor ran at …, N rules checked" line in the digest shows it is alive.
  - **Failed sends:** logged and shown at the next TUI session start.
- **What Firas does next:** an alert links to the ticket and journal entry. Acting on it means opening a TUI session, where `review <ticket>` re-runs the checks with fresh data and, if he asks, builds an exit ticket through the normal approval flow.
- **On-demand use:** `review` (all open positions) and `review <ticket>` also work any time inside the TUI.

## 17. Per-user conversational memory

Carried over from plan v1, simplified for a single user:

- `workspace/memory.md` holds stable goals, preferences, communication style, active theses with status and review dates, open questions, and recent decision summaries with source IDs.
- It is never the authority for holdings, cash, prices, limits, approvals, orders, or credentials.
- Before each run, `load_context` assembles a bounded context packet: safety rules, relevant memory excerpts, the active risk-config version, a recent-conversation summary, and the request.
- The agent may propose focused memory edits. It records source and time, preserves user-authored sections, and says when a durable preference or thesis changed.
- TUI commands: `memory show`, `memory edit`, `memory history`.

## 18. Research protocol

Every research task must:

- Prefer primary sources: filings, earnings materials, exchange data, and Form 4 insider filings.
- Record URL, publisher, publication date, retrieval timestamp, source tier, and the claim supported.
- Separate sourced fact, model inference, and the user's opinion.
- Seek counterevidence for every material claim; the critic gets this list too.
- Flag stale, conflicting, low-quality, uncited, or paywalled-and-unverified inputs.
- Never treat news or social sentiment alone as grounds for a trade.

Prompts and retrieval instructions are versioned and covered by evaluations.

## 19. Models

Provider and model choices are open. The structure is tiered:

| Tier | Roles | Selection criterion |
| --- | --- | --- |
| Strongest | Decision | Accuracy on the rubber-stamp and fixture evals |
| Strong | Thesis parser, quant analyst, critic (ideally a different family from decision) | Accuracy on the parse and objection evals |
| Cheap/fast | Document fetching, summarization, extraction, macro data notes | Cost and latency at acceptable extraction accuracy |

Choose from measured results on this system's own eval set, not reputation. Re-check which models are currently available when implementing. Each role's model is configured independently through LangChain integrations.

## 20. Testing and evaluation

- **Unit tests** for all of the quant core, sizing, limits, validation rules, the limit-walk, and state transitions (required before live recommendations).
- **Property tests** for pricing invariants.
- **Deterministic fixtures:** frozen market snapshots, including the SNEX fixture (section 4), a stale-chain fixture reproducing the December 2025 incident, and a thin-chain fixture.
- **Agent evals:**
  - parse quality (claims are falsifiable and each has an invalidation condition);
  - research citation coverage;
  - critic coverage of known objections;
  - the rubber-stamp suite (section 11.4);
  - unsupported-instrument handling.
- **Sandbox smoke test:** place, replace, and cancel against Webull UAT before enabling execution.
- **Tool-gate tests:** seeded buggy tools (wrong sign on a Greek, off-by-one day count, a tool that passes its own weak tests) must be blocked by the gate or demoted by the runtime checks.
- **Alert tests:** rule generation from tickets, deduplication, behavior when data is stale (no alert from stale data; a "data unavailable" notice instead), and a check that the monitor process cannot import the execution gateway.
- **Minimum viable backtest** (forward test of logged recommendations):
  - For each ticket, mark the recommended structure (at mid, and conservatively at bid) at fixed horizons (for example 5, 20, and 60 trading days) and at exit or invalidation.
  - Compare against baselines with the same dollars at risk: no trade, shares only, and an at-the-money call with the same expiry.
  - Track implied vol paid versus at exit, how often invalidation conditions fired, and fill realism.
  - A one-week sample is far too small to show edge. Its purpose is to catch process bugs and calibrate the tooling.

## 21. Roadmap

Each phase has an exit condition. No phase enables execution until phase 7.

**Phase 0 — Foundation.**

- Python project (uv, ruff, mypy, pytest), config loading, SQLite schema and migrations, and the audit-event format.
- Domain models, `workspace/` repo layout, and the `memory.md` template.
- TUI skeleton.

*Exit:* a session loads config and a sample portfolio, logs a request, and persists state.

**Phase 1 — Data layer.**

- Webull SDK adapter (read-only), the free second price source, SEC EDGAR and FRED clients, and validation rules.
- Parquet/DuckDB cache with gap detection, and chain snapshot capture.

*Exit:* a UAT smoke test plus stale-chain and thin-chain fixtures are rejected or flagged correctly.

**Phase 2 — Quant core.**

- Section 8.1, with known-value and property tests.
- Instrument selector and sizing (8.4–8.5).

*Exit:* given the SNEX fixture, the comparison table and sizing are produced with no LLM involved.

**Phase 3 — Thesis intake and research.**

- LangGraph graph: thesis parser, claim confirmation interrupt, parallel fan-out (market data, portfolio, research, macro), and data gate.

*Exit:* the SNEX thesis parses into claims, each with sourced evidence.

**Phase 4 — Critic, decision, ticket.**

- Objection ledger, deterministic hooks, ticket rendering, and journal writer.
- Rubber-stamp eval suite.

*Exit:* the SNEX fixture meets every pass criterion in section 4.

**Phase 5 — Recommend-only week on the real account.**

- Execution disabled. Every ticket is journaled with prices at recommendation time. Firas places orders himself, or not.
- Exit-alert monitor (16.2) and `review` command, so positions he places by hand are watched from day one.

*Exit:* a week of journaled recommendations, with alerts firing correctly on the positions he placed.

**Phase 6 — Review.**

- Forward-test the logged tickets against the baselines (section 20) and fix process issues found.

*Exit:* Firas decides whether to enable execution.

**Phase 7 — Human-gated execution.**

- Gateway, approval binding, limit-walk, idempotency, kill switch, and reconciliation.
- Enabled by a deliberate config change, with hard limits.

*Exit:* one bounded live order goes from approval through reconciled fill.

**Phase 8 — Agent-authored tool library.**

- Sandbox, registry, promotion gate, automatic-promotion controls, and the `unreviewed` review queue (section 10). Start with the SVI surface and a realized-vol forecaster.

*Exit:* a promoted tool is reproducible from provenance. A deliberately buggy tool is blocked by the gate, and one that diverges at runtime is demoted, with its uses flagged.

**Phase 9 — Strategic allocation.**

- v1's allocation workflow: risk parity, minimum variance, and Black–Litterman views from confirmed theses, producing proposals but not orders by default.

**Phase 10 — Expand asset and strategy support.**

- One capability flag at a time, each with data, analytics, limits, and tests first.

## 22. Risks

- **False confidence:** a polished ticket can make a weak thesis feel validated. Mitigation: the claim-status display, the full objection ledger, and the standing disclaimer.
- **Silent bad data:** confident wrong prices. Mitigation: the data gate, labels, a second-source cross-check, and IV agreement checks.
- **Model agreement bias:** mitigated by the critic on a different model family, the deterministic hooks, and the rubber-stamp evals.
- **Buggy saved tools:** higher risk because promotion is automatic. Mitigated by:
  - the gate with independent reference cases and mutation testing;
  - core values taking precedence over library tools;
  - `unreviewed` labels on tickets;
  - runtime bounds checks with automatic demotion;
  - provenance.
- **Concentration:** with no per-name cap or warning, several ideas in one name can add up to a large share of the account. Shares count at a 30% assumed loss, so a single idea can put about a third of the account in one stock, and a gap can exceed 30%. This was a deliberate owner choice. The ticket shows concentration and the 50% stress loss as plain numbers.
- **Free-data fragility:** free sources change terms, rate-limit, or break, and free quotes are delayed. The data gate stops runs when the cross-check source is unavailable or disagrees. Research states when it lacks transcripts or analyst views.
- **Alert fatigue or false comfort:** too many alerts get ignored, and a silent monitor can be mistaken for "nothing happened". Mitigation: deduplication, digests, a "monitor last ran at" line in the TUI, and a notice whenever the monitor could not run.
- **No edge:** do not interpret good process as good returns.
- **Overtrading:** easy execution invites more trades. Mitigation: the daily order limit and the weekly count in the UI.
- **Dependency supply chain:** pin and hash-lock dependencies, use only official broker packages, and review updates to the LLM and broker SDKs.
- **Privacy:** prompts and traces contain positions. Keep tracing local and keep personal data in a separate private repo.

## 23. Decisions made

- **Personal-use** and single user.
- **Python everywhere in v1.** Rust is not used yet.
- **LangGraph** for orchestration, with LangChain model integrations so each role can use a different provider. The Claude Agent SDK and Google ADK were considered and not chosen.
- **Direct-instruction only.** There is no autonomous trading. The one exception to "no monitoring" is the read-only exit-alert monitor, which only notifies.
- **Scope:** thesis-to-trade is the primary product. Strategic allocation is phase 9.
- **Allowed structures:** shares, long calls and puts, and vertical debit spreads, opening and closing only. No short premium.
- **Transactional storage:** SQLite (state, approvals, audit, checkpoints), replacing PostgreSQL.
- **Interface:** Textual TUI.
- **Agent-written tools:** promoted automatically after passing the gate, labeled `unreviewed` until Firas skims them, with the controls in 10.4.
- **Data budget:** $0 beyond Webull. Free sources only (13.5).
- **Hard limits:** maximum loss per idea is 10% of account equity. Options count their full debit; shares count 30% of notional. No per-name concentration cap or warning; concentration is shown as a number.
- **Exits:** scheduled read-only alerts by email (minimal content, with a health notice when the monitor can't run) plus an on-demand `review` command.
- **Recommend-only first week; no paper-trading period;** Webull UAT for a plumbing smoke test only.
- **Human approval** on every order, with hard limits that agents cannot override.
- **Webull official SDK** for data and orders. No agent gets broker MCP trading tools.
- **Storage:** Parquet + DuckDB for history; Markdown + git for the journal, memory, and tool index; Docker sandbox with no network or credentials for agent-written code.
- **Quant testing:** unit tests against known values are required before live recommendations.
- **Tax-lot data model** now; tax optimization later.

## 24. Open questions

Questions for Firas: none at the moment. All owner questions from the November 30, 2026 rounds are answered and recorded in section 23.

Design questions still to settle during implementation:

- Exact scoring weights and filter thresholds for instrument selection, to be calibrated on fixtures and recommend-only week data.
- Limit-walk parameters (step fraction, interval, maximum steps) per liquidity bucket.
- Checkpoint and snapshot retention periods.
- Whether claim confirmation (section 7) should be skippable for simple direct-trade requests.
- Which free second price source to use, and the web/news search option for research (13.5).
- Whether Webull app keys can be restricted to read-only scopes for the alert monitor (16.2).
- Mutation-score and coverage thresholds for the tool gate (10.3).

## 25. Caveats

This is a design document, not financial advice. Market figures and dates came from unverified web searches during the design conversation and must be re-checked. No SNEX implied volatility or premium figures have been computed yet.
