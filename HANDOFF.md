# Development handoff

## Offline batch and scheduled position review

The TUI `review` command and `thesis --review-open WORKSPACE` enumerate recorded open
positions. Each loads its ticket-hash-keyed snapshot and optional sourced earnings date from
the local input directory documented in README. Closed positions and approval-only tickets
are excluded. One missing input records its own health result while remaining positions run.

`thesis --monitor-tick WORKSPACE` is a caller-driven, single scheduler tick. A clock and the
XNYS session calendar select a 15-minute window anchored to the regular opening. A SQLite
write transaction commits the run, position outcomes, notices, and health together. Repeat
calls within a window skip evaluation and repair missing local journal projections. An on-demand
review can retry immediately after input correction. The earnings source URL is validated
syntactically and retained with its ticker, date and timestamp in the audit. Source verification
and fresh input supply remain responsibilities of the local input producer.

Verification used frozen observations and a fake clock through the actual CLI and a headless
TUI test. The scheduled replay exercises a closed market, an eligible position, a missing
snapshot, an approval-only ticket, a closed position, a repeated slot, projection repair,
a stale quote in the next slot, and a mismatched earnings ticker. The offline suite including
cached Docker tests passed all 121 tests in 63.97 seconds. Ruff passed and mypy passed across
89 source files. Remaining rollout work includes a clock driver, trusted fresh input ingestion,
external delivery and a week of observed recommend-only journals.

## Frozen primary-document evidence

Replay accepts an optional `frozen_filings` list through the existing research evidence
provider. Each entry contains the issuer ticker/CIK, filing form, document type, accession,
filename, acceptance and retrieval times, UTF-8 document text and SHA-256. Supplying this
list selects document extraction exclusively. Synthetic captures use fixture references.
Recorded captures reconstruct the EDGAR archive URL from supplied metadata; the caller is
responsible for authenticating the capture. Hash verification checks the text against the
recorded digest. The offline adapter makes no network requests.

The confirmed claim must specify an exact historical revenue minimum in USD millions
(duration, period end, and segment when applicable) or a named insider CIK, trade date and
purchase/sale. The evidence and journal preserve the accession, document locator, quoted
text, period, acceptance time and body digest. An observed sale cannot disprove the existence
of a purchase. Grants and derivatives provide no purchase/sale evidence. A known amendment
withholds the entire issuer/form family in that capture pending reconciliation.

Supported formats are deliberately narrow: a well-formed, unnamespaced HTML EX-99.1 with
a plain reported revenue sentence; a 10-Q quarter or 10-K annual segment sentence or labeled
two-column segment table; and unnamespaced Form 4 non-derivative XML with one reporting owner.
Unstructured prose, nested/inline XBRL, multi-period or scaled tables, PDF, derivative trades,
footnoted transactions, and amended-field reconciliation require further parsing. Live SEC
discovery continues to return filing-index context only. No live financial claim was verified.

`tests/fixtures/replay/frozen_earnings.json` contains an explicitly synthetic exhibit and
no preclassified evidence. The graph test traces the persisted critic objection to its exact
quote and confirmed claim ID. Additional cases cover segment matching, grants and trades,
amendments, ambiguous data, hash mismatch and future provenance.

Verification: `THESIS_TEST_DOCKER=1 uv run --offline pytest -q` passed all 120 tests in
104.85 seconds. Ruff passed, and mypy reported no issues across 87 source files.

## Calculated offline instrument comparison

The normal graph now sends a typed comparison packet to the single promoted
canonical comparison tool. It includes the confirmed thesis identifier,
direction, horizon, ticker and claim identifiers, the normalized snapshot with
eligible contracts, available alternatives, share loss fraction and shared USD
loss budget. Account equity and the raw thesis stay outside Docker. The host
matches the SQLite snapshot and validation report to both archived files before
calculation. Decision and approval recheck that archive and the promotion receipt.
The quant result and its digest are saved atomically in SQLite and the append-only
execution audit. Tickets and journals identify the tool version, source and gate
hashes, exact sandbox payload hash, archived snapshot/validation hash, quote
source and observation time, portfolio snapshot and policy version.

The separate calculated replay runs a simulated author in the test harness
and executes its promoted tool in isolated Docker. Its explicitly synthetic
scenario uses a 10% directional move at expiration and zero fees. At a $2.20
ask and 100 multiplier the $690 loss budget buys three long calls ($660 debit),
while $880 buys four. Quote and budget differ from the gate examples. Decimal
price extension preserves the exact budget boundary. With zero open interest
the option is excluded and the tool selects shares. The test checks reuse with
an author that raises if called, an empty-receipt store, and rejection after
altering either the archived snapshot or the stored calculation. Existing
recorded replays retain their original purpose.

The graph candidate contract covers no trade, long shares and direction-matched
long options. Debit-spread ticket integration, model-generated tool quality,
provider quote/Greek calibration and strategy performance remain separate.
Frozen primary-document extraction is a separate implementation milestone.

Verification: the full cached Docker run passed 102 tests in 118.15 seconds
with `THESIS_TEST_DOCKER=1 uv run --offline pytest -q`. Ruff passed and mypy
reported no issues across 85 source files.

## Offline quant reference gate

New builds and repairs for all six bootstrap IDs require a matching host-owned
`quant_tools/holdouts/<tool_id>.json`. The author, repair model and authored
Docker suite receive only the public `reference_cases/<tool_id>.json`. During
host grading the candidate receives one input payload per invocation. Existing
non-bootstrap exact fixtures still work. A case can opt a named top-level
numeric output into finite absolute/relative tolerance; other fields and the
key set are exact. Candidate repeats must match exactly inside any tolerance.
The promotion evidence digest covers public cases, holdouts and their tolerances.
Existing receipts remain historical and do not establish that new holdouts ran.

The Docker bootstrap test uses test-only simulated implementations, an
optimistic authored suite and a disposable library. It promotes each family and
reuses all six on the second run. It covers zero-dividend European prices and
signed Greeks, IV inversion and an impossible price, sample log-return volatility,
fee-adjusted long call/put break-even and debit, equal-capital expiration P&L
for shares/no trade/calls/spreads, and European CRR pricing and convergence.
Separate tests exercise memorization, repair-input isolation, wrong-sign and
day-count perturbations, changed repeat outputs and authored tolerance weakening.
The 73-day Greek holdout keeps rate × time and volatility × sqrt(time) identical
to the one-year case. Parity fixes the put price and sign; changing the time
scale changes annual theta, vega and rho. The two-step tree put pays 55 only
after two down moves, with probability 4/9. Its separate 512-step convergence
case allows 0.005 currency units against the analytic price.
The option graph replay uses the independently tested fee-aware checker; its
instrument recommendation is still recorded.

Remaining offline work includes testing a calculated comparison with the graph's
actual thesis/snapshot input and typed ticket output, including eligible/thin
chains and recomputed sizing. The scalar scenario P&L fixtures cover arithmetic
only. Test the agent-authored suite's actual mutation and branch-coverage evidence
before relying on its self-report. Frozen primary-document content and SNEX
claim/objection coverage remain separate work. No candidate was installed in
the project library. Production calibration to provider Greeks/IV requires
timestamped observations with verified conventions and independent tolerances.

Verification: `THESIS_TEST_DOCKER=1 uv run --offline pytest -q` passed all
101 tests in 84.93 seconds. Ruff passed and mypy found no issues in 84 source files.

## Manual position lifecycle and offline exit monitoring

The local `--monitor-price` command records manual opens and closes in SQLite. A ticket
revision and UTC opening instant identify one position. Reopening requires a later instant
after closure. Within a position, accepted quote times advance monotonically. A repeated
timestamp with conflicting monitored values produces an invalid health result. SQLite
serializes lifecycle changes, accepted quotes, notices and health records in a transaction.
Markdown projections recover from durable notice records on subsequent checks, including
an in-range observation. Existing target/invalidation notice records retain their projections.

Target, scale-out and invalidation compare the instrument bid. Option expiry, premium loss
and absolute IV change and the next earnings window are available as typed ticket rules.
Rules trigger once per opening and level. Actual entry premium and IV are required when their
respective rules are configured. Missing current earnings or IV appears in the result reasons
and independent rules still run. The assumptions and local input format are in README.md.
Unconfigured typed rules are omitted from ticket serialization to preserve approval hashes.

Verified on this checkout with frozen fixtures, a temporary SQLite store and the cached
Docker test image. `THESIS_TEST_DOCKER=1 .venv/bin/pytest -q` passed all 96 tests in
35.78 seconds. `.venv/bin/ruff check .` passed. `.venv/bin/mypy src tests` passed across
83 source files. The option CLI replay exercises stale and wrong contracts, in-range
projection repair, calendar and threshold equality, conflicts, closure and reopening.

Remaining Phase 5 integration includes batch review of all open positions in the TUI, a
market-hours scheduler, sourced earnings-date ingestion, external health/notification
delivery and the observed week of real recommendation journals. The local monitor models
one open episode per ticket revision; partial fills and independent lots require a separate
position model. No broker, paid model, trade or external notification was used.

## Recommendation review controls

Risk policy v3 uses a configurable 120-second maximum portfolio age. The decision uses UTC
in live runs and the observation clock in replays. A supporting fact retrieved after review
cannot establish a claim. Identical contrary observations from separate collections retain
both evidence IDs on one objection, so they cause one size cut.

Option review checks the persisted snapshot again at decision and at human approval using
the pricing validator and regular session. A delayed, closed-session or expired option draft
requires a fresh run. Approved options expire by the earlier quote deadline or session close.
Other new approvals have a two-minute expiry. Active approval lookup verifies the latest
review, ticket body, stored hashes and time window. Legacy reviews without an expiry remain
historical. Serialization of existing tickets is unchanged. The graph still ends at review.

An option requires a separate promoted, canonical general `payoff_break_even` tool with no
dependencies. The reviewer supplies right, strike, limit price, multiplier, final whole-contract
quantity and total fees; it withholds the proposed break-even. Agreement within 1e-8 in
underlying-price units is required. The audit records the checker version, content hash and
promotion receipt. The Docker test uses a single independently specified synthetic case.
Production financial reference cases and a promoted financial checker remain outstanding.

Checkpoint verification: `THESIS_TEST_DOCKER=1 uv run --offline pytest -q` passed all 95
tests in 28.75 seconds. `uv run --offline ruff check .` passed, and
`uv run --offline mypy src tests` reported no issues across 83 source files.

## Durable generalization worker and local price monitor

The generalization worker processes one queued specialized version per invocation, with a
three-attempt limit. Queue state, failure classification and stage audit events are durable.
OS locks serialize workers and library builds and release on process exit. The worker gives
the author bounded, receipt-verified predecessor source and explicit direct dependencies.
It builds or reuses a promoted foundation, then gates a versioned refactor, including running
the old and new implementations against the independent cases. Failed candidates stay out of
the library. Recovery recognizes an already-promoted refactor after an interrupted final state
write. Production execution resolves promotion receipts and exact source hashes for up to three
direct general dependencies and mounts only their verified bytes read-only in Docker.
Transitive dependency chains are refused.

The Docker integration uses a synthetic, nonfinancial author. It covers a missing independent
reference file, a failing refactor, successful retry without rebuilding the foundation, restart
after promotion, deduplication, execution on an unseen input, and rejection when a dependency
or its receipt is missing. No live generation or financial accuracy claim follows from this test.
The explicit maintenance command is `thesis --generalize-once WORKSPACE`. It uses the configured
model if a job reaches authoring. The test injects its own author and makes no API call.

The local price monitor accepts an explicit manual-open position observation and a normalized
market snapshot. It checks the reviewed ticket hash, regular session, quote validity and
timestamp, and the exact option contract where applicable. A bid crossing a target or
invalidation level specified on the ticket produces a deduplicated SQLite event and Markdown
review file. It does not fetch account data or infer a fill from ticket approval. The CLI is
`thesis --monitor-price WORKSPACE OBSERVATION.json`; its clock is current UTC. Tests use a
fixed fixture clock and cover both levels, stale data, missing review, wrong hash, unplaced
input, duplicate observations, and journal repair. Scheduling, external delivery, and live
market ingestion are outside this verified path.

Reproduce from the original checkout:

```sh
THESIS_TEST_DOCKER=1 uv run --offline pytest -q # 90 passed in 21.67s
uv run --offline ruff check .                 # all checks passed
uv run --offline mypy src tests               # no issues in 83 source files
uv run --offline thesis --help                # both maintenance commands listed
```

Remaining financial work includes independent numeric reference cases and tolerances for the
actual bootstrap quantities, validated production financial tools, richer primary-document
analysis, and full position rules for scale-out, expiry, earnings and IV. The tests used the
cached digest-pinned Docker image. Webull and paid model services were disconnected.

## Objection sizing, gated option draft and local reminders

Risk config v2 selects a 50% reduction for each unresolved material objection, rounded down
to whole units after each reduction. This percentage is a configurable initial assumption.
Fatal objections and zero remaining units produce wait. Ticket assembly rechecks the quantity
and loss independently. The share replay verifies five units fall to two, then one; a one-unit
proposal falls to zero. The full rationale and original comparison remain available for review.

Quant now selects only tools with a matching promotion audit for the exact ID, version, and
source hash in this store. Gate evidence includes the independent cases, suite hash, candidate
hash, image and check report. Quant results and Markdown journals carry tool and gate provenance.
The Docker option integration uses synthetic market/evidence inputs, a simulated author, and a
recorded comparison in a disposable registry. The actual gate, registry, execution, validator,
decision, ticket review and SQLite approval run end to end. The one-contract long call has a
2.10 limit, 100 multiplier and a 211 maximum debit including fees. A missing multiplier, zero
open interest, or missing promotion audit returns wait. This fixture provides no financial model
validation. The broker adapter requires a reported multiplier; successful normalization from a
credentialed Webull response has not been verified.

The `review due` TUI command and `thesis --review-due WORKSPACE` check dated invalidation
conditions for reviewed recommendations. The standalone command loads local SQLite records
without creating broker or model clients. A due condition creates one audit row and one
Markdown entry under `journal/reviews/`; a retry repairs a missing file and suppresses a
duplicate notification. Approval is never evidence of a position. There is no external delivery,
scheduled job, or price-based placed-position monitor in this checkpoint.

Generalization queues once per specialized tool/version/hash. Queue and audit insert atomically.
The durable worker, dependency loading and gated refactor still need implementation. Independent
financial references, production-quality financial tools, broader research and option-model
validation, and position monitoring remain open. The account remains disconnected for verification.

```sh
THESIS_TEST_DOCKER=1 uv run --offline pytest -q # 88 passed, including real Docker fixtures
uv run --offline ruff check .                  # all checks passed
uv run --offline mypy src tests                # no issues in 81 source files
```

## Docker lifecycle and positive replay verification

The latest milestone supersedes the Docker and positive-path gaps in the checkpoint below.
All work is local to the original folder and feature branch. No provider or model account was used.

- The daemon had the pinned Python image cached under its repository-and-digest name. The config
  now uses that name with the same digest and Docker runs with `--pull=never`. The gate runs
  the actual candidate twice per independent reference case using the host's sandbox runner.
  Only the payload is mounted for these checks; the host compares the complete returned JSON
  against the expected result. Empty reference sets fail.
- A simulated author provided a nonfinancial echo tool to a temporary registry. The real Docker
  gate rejected the faulty implementation despite affirmative suite self-reports. A corrected
  candidate passed, was promoted, was reused without another author invocation, and returned
  the expected result for an unseen input. No production financial tool was authored or promoted.
- The normal TUI can replay a synthetic long-share comparison. The same decision and ticket
  code checks claim confirmation, primary supporting facts, market report, direction, quote,
  portfolio overlap and the configured loss cap. The ticket shows quantity, limit, alternatives,
  exit plan and evidence IDs. A recorded comparison is accepted only through the replay graph.
  The production graph uses its registry and sandbox. The two paths were verified separately.
- The positive control produced a five-share draft with policy loss 151 and no placement.
  Inverse direction, over-cap size, mismatched quote, existing overlap and contradictory
  evidence each returned wait. The earlier thin-chain replay still passes.

```sh
THESIS_TEST_DOCKER=1 uv run --offline pytest -q # 84 passed, including the real Docker case
uv run --offline ruff check .                 # all checks passed
uv run --offline mypy src tests               # no issues in 80 source files
uv run --offline thesis --replay tests/fixtures/replay/supported_shares.json
```

Remaining: production-quality independently verified financial tools and numerical tolerances,
dependency execution and generalization, primary-document analysis, option structures,
full material-objection sizing and evidence-backed rebuttal, and local notify-only monitoring.
The independent comparison checks exact JSON values; numerical tolerances need per-output
specifications. The Docker test establishes lifecycle behavior only. It does not establish
financial validity, real model generation, or independent measurement of all suite-reported
properties. The configured OpenAI account remains unfunded and Webull remains untested here.

## Verified recommend-only checkpoint, 2026-12-01

Use the original `Agentic Portfolio Allocation` folder on
`codex/allocation-recommend-only`. The milestone notes below this section describe
earlier work. Where they conflict, this section records the verified state.

- The interactive graph parses and persists claims, pauses for confirmation or a complete
  revision, and fans out only after confirmation. The graph ends in a persisted local review.
  It contains no execution node. Approval records a review and the position remains unplaced.
- Market collection archives the report. Quant checks snapshot, ticker, contract identities
  and validation before passing eligible rows to the sandbox. Rejected rows remain in the archive.
- Quant searches for a matching canonical comparison. A build coordinator requests model-authored
  artifacts, requires independently supplied references, calls the gate, and checks the source
  hash at promotion. Bootstrap and post-use queue creation are wired; no financial tool has been
  generated or promoted in this verification.
- Research can retrieve public SEC filing metadata and macro can retrieve the FRED ten-year rate.
  Filing existence is only context. The portfolio adapter exposes account reads only.
  The critic records missing evidence and contrary observations. The current decision fallback
  waits. Drafts, hash-bound reviews, and local Markdown journals are persisted.
- A synthetic replay now exercises the normal TUI, including an incomplete parse, claim revision,
  confirmation, parallel collection, zero-open-interest rejection, blocked quant, contrary
  evidence, wait ticket, approval, and journal inspection. Replay does not load dotenv, create a
  Webull client, invoke a model, or launch Docker. Its SQLite files and journal go under
  `.replay-workspace/`. Do not use private workspace files as fixtures.

### Plan-alignment requirements: thesis-local context and reusable tools

This architecture is specified in `plan.md` sections 7.9, 14.2, and 14.3; it is an outstanding
implementation migration, not evidence that the current checkpoint already has these behaviors.

- A new chat creates a fresh `thesis_id` and owns its retained analytical context under
  `workspace/theses/<thesis_id>/`. Reopening that thesis resumes its own work. A new thesis does
  not silently inherit another thesis's macro interpretation, evidence synthesis, candidate
  ranking, or decision rationale; importing a prior artifact must be explicit and provenance
  preserving.
- The thesis workspace must include a manifest/dependency graph and a concise `context.md`, plus
  claim-scoped evidence packets, macro artifacts, immutable snapshots, quant run records, and
  decision artifacts. Each retained item records `created_at`, `as_of`, source/dependency IDs,
  freshness policy, invalidators, and status (`valid`, `needs_revalidation`, `stale`, or
  `superseded`).
- Resume behavior is delta-based: refresh live quotes and chains, revalidate dependencies, and
  rerun only affected work. Do not treat a Markdown summary on disk as current evidence merely
  because it exists.
- Macro caching is thesis-local. Resolve requirements from ticker sector, geography, instrument,
  and horizon; retain the resulting profile, observations, brief, and invalidation rules under
  that thesis's `macro/` directory. A resumed financials thesis may revalidate rate/credit/funding
  context, while a new biotech thesis starts with its own regulatory/funding/risk-appetite scope.
- Global reuse is restricted to thesis-independent resources: raw provider data under existing
  data-cache rules, reference cases, and the gated quant-tool library. Do not globally reuse
  thesis conclusions or model-written macro narratives.
- Global `memory.md` is limited to stable preferences, workflow settings, thesis status, open
  questions, and explicit artifact pointers. It must not supply evidence synthesis, macro
  conclusions, candidate rankings, or decision rationale to a new thesis; analytical context is
  loaded only from the active thesis workspace or an explicit artifact import.
- Thesis workspaces must reference, not copy, quant-tool source. `quant/tool_refs.json` pins each
  tool ID, version, content hash, and library path. A symlink to that immutable version is allowed
  for local ergonomics, but is not authoritative; the host must resolve it inside
  `quant_tools/library/`, verify the content hash, and mount the library read-only before each
  sandbox run. Never point historical thesis work at a mutable `canonical` or `latest` alias.
- If a specialized tool passes its gate and no compatible general primitive exists, the coordinator
  must enqueue a durable generalization job immediately after persisting that first result. The
  job extracts, independently gates, and promotes the primitive, then refactors and retests the
  specialized composition. A second use is not required to trigger this work.

Reproduce from the repository root:

```sh
uv run --offline pytest -q    # 76 passed
uv run --offline ruff check . # all checks passed
uv run --offline mypy src tests # no issues in 79 source files
uv run --offline thesis --help
uv run --offline thesis --replay tests/fixtures/replay/thin_chain.json
```

The TUI replay is exercised in `tests/test_tui.py`; it expects wait and records
`approved, placed: not_placed`. The final command starts an interactive session.

### Remaining work in priority order

1. Supply independent quantitative reference cases, verify candidate results independently
   of authored suite self-reports, and implement direct dependency execution and the durable
   generalization worker. Verify build, failed gate, promotion, replacement and reuse together
   through fake model/sandbox boundaries. Real model generation requires an authorized funded
   model or a supported local author; the configured API is unfunded. Real sandbox verification
   needs a running Docker daemon and the configured pinned image. Neither was exercised here.
2. Extend source analysis beyond filing indexes and the single macro series. Reconcile current
   claim support and counterevidence against the actual documents. Exercise portfolio overlap,
   provider errors and source freshness with fake responses. Keep Webull disconnected for tests.
3. Implement bounded critic and decision analysis with checked citations and complete objections,
   material-objection sizing, independent risk checks, the comparison and detailed ticket fields.
   Add a genuinely eligible synthetic positive control as well as direction-flip, planted-flaw
   and proceed-rate evaluations. The current wait result verifies only the blocked path.
4. Finish journal follow-up and deduplicated local notify-only monitoring with fixtures. No external
   message, real or paper placement, provider smoke test, paid API call, push or merge is needed.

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

### Portfolio retrieval repair (December 2, 2026)

- `WebullPortfolio` now uses the official SDK's authenticated `TradeClient.account_v2` facade.
  Constructing `AccountV2` directly omitted the required `x-access-token`, producing Webull's
  `401 INVALID_TOKEN` and causing the portfolio agent to silently return `unavailable`.
- The adapter now aggregates net liquidation value and position symbols across all visible USD
  accounts (the configured account currently exposes both CASH and MARGIN) rather than rejecting
  a valid multi-account list as ambiguous. It remains read-only and exposes only aggregate equity
  and overlap status to the graph.
- A redacted live probe confirmed successful retrieval on December 2, 2026. The portfolio agent
  now audits the exception type on failures without logging account data.

### Conversation continuity (December 2, 2026)

- A completed thesis no longer closes or implicitly replaces its chat session. The TUI keeps the
  active thesis bound to the composer, retains normal messages as follow-ups with the saved
  thesis/ticket context, and labels the composer accordingly. `/new` is the explicit way to start
  a separate thesis; follow-ups never mutate a saved analysis, approval, or recommendation.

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
- It now discovers all listed OCC contracts through Webull's paginated instrument endpoint,
rejects contracts for another underlying, de-duplicates symbols, and snapshots them in the
provider's 20-contract batches.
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
spreads, invalid timestamps, and option rows whose reported underlying price materially differs
from the primary snapshot's live midpoint.
- Crossed or locked quotes are normalized and archived first, then deterministically rejected by
  validation so their reason is retained in the companion report rather than lost at model parsing.
- [`src/thesis_system/market_data/pipeline.py`](src/thesis_system/market_data/pipeline.py) now
composes full-chain collection, session-aware validation, and immutable persistence. Every run
writes a companion
`*.validation.json` report containing snapshot issues and per-contract rejection reasons.
- US regular-session detection is in
[`src/thesis_system/market_data/session.py`](src/thesis_system/market_data/session.py), backed
by the XNYS exchange calendar. It handles holidays, daylight-saving transitions, and early
closes, and returns explicit UTC session bounds for validation callers.
- At the last live check, market-closed AAPL data passed *analysis* validation with the expected
`market_closed` warning. Eighteen of twenty sampled options passed; stale/locked contracts were
excluded. Market-closed data correctly fails *pricing* validation.

Important current market-data limitations:

- The graph's `market_data` node now constructs a full primary-source collection through the
  TUI's configured pipeline, persists the normalized snapshot and validation report in SQLite,
  audits it, and blocks downstream work on snapshot-level validation errors. Until the structured
  thesis parser is implemented, it accepts exactly one unambiguous uppercase ticker from the raw
  thesis and fails closed otherwise.
- Liquidity filtering and candidate selection are still needed after full-chain discovery.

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
- The Docker sandbox runner in [`sandbox.py`](src/thesis_system/quant/sandbox.py) is implemented:
  it requires a digest-pinned image and starts non-root, network-disabled, capability-dropped,
  read-only containers with only individually mounted read-only inputs, bounded tmpfs scratch,
  CPU/memory/PID/wall-time limits, and a bounded JSON-object output contract. It fails closed if
  Docker is unavailable.
- The reviewed digest-pinned sandbox image and resource policy now live in
  [`config/app.toml`](config/app.toml) under `[quant.sandbox]`; config loading rejects mutable
  tags before generated code can be run.
- The mandatory gate in [`gate.py`](src/thesis_system/quant/gate.py) now statically rejects
  unsafe imports and dynamic/I/O capabilities, requires JSON reference cases, executes a
  candidate's sandboxed evidence suite twice, validates the complete reference/property/external/
  canonical/mutation-and-coverage report, and fails closed on missing, invalid, or
  non-deterministic evidence. The first agent-authored tool suites and curated reference cases
  are still needed before any tool can pass and be saved.
- [`promotion.py`](src/thesis_system/quant/promotion.py) is the only save path from scratch to the
  library: it requires a passing gate result bound to the exact candidate, enforces initial and
  replacement canonical rules, atomically updates the correct tier, regenerates the index, leaves
  the scratch source intact, and emits append-only promotion/replacement audit events.
- [`agents/quant.py`](src/thesis_system/agents/quant.py) now performs the mandatory registry
  search and persists a typed `QuantResult` with searched tool IDs, selected hashes, and snapshot
  provenance. With the intentionally empty library it returns a fail-closed blocked result; it
  does not let an LLM calculate or invent quantitative values.
- Quant fallback routing now follows the specialization protocol: `plan_specialization()` is
  consulted programmatically; when no general instrument-comparison foundation matches, the
  coordinator builds/uses the bounded specialized candidate marked `pending_generalization`.
  After its first persisted tool result, `enqueue_after_use()` creates the durable generalization
  task. It no longer eagerly bootstraps the entire general suite for an individual request.
- [`quant/construction.py`](src/thesis_system/quant/construction.py) confines build/repair
  candidates to the scratch tier, validates stable tool IDs, and creates the only source-bearing
  authoring packet from explicitly selected, hash-verified dependencies.
- [`quant/authoring.py`](src/thesis_system/quant/authoring.py) validates and materializes an
  agent-authored candidate, gate suite, and JSON reference cases only at the pre-approved scratch
  path; it is the write boundary before the existing gate/promotion workflow.
- Research and macro now persist typed fail-closed `EvidenceCollectionResult` records and audits
  instead of returning silent empty stubs. They still make no model-memory or live-source claims.
- The decision schema requires a disposition and rationale for every objection, and evidence IDs
  for every rebuttal; the stub marks concerns unresolved until real decision analysis exists.
- [`quant/runtime.py`](src/thesis_system/quant/runtime.py) now hash-verifies a registry entry and
  dispatches its `run(payload)` contract through the configured Docker sandbox; the generated
  module is never imported on the host. The coordinator now sends persisted typed thesis and
  validated snapshot records to a selected canonical tool through that executor, and persists the
  returned structured output with tool provenance.
- There are no saved quantitative tools yet, by design. Do not add human-written Black–Scholes,
Greeks, volatility, sizing, or payoff implementations.
- The first agent-authored Black–Scholes/Greeks bootstrap attempt was initiated after the
  authoring boundary was completed, but OpenAI returned HTTP 429 because the configured account
  has no remaining credits. No scratch artifact was materialized and no tool was promoted; retry
  only after credits are available.
- There is no background generalization worker yet; only the durable queue and protocol exist.

## Recommended implementation order

### 1. Finish the market-data boundary

This is the immediate next task. Do not feed market data to quant or LLM reasoning before this is
done.

1. Structured thesis parsing now uses the orchestrator's configured LLM with a typed output. The
   host assigns record IDs, persists the parse (including clarification questions), validates
   ticker syntax, and supplies the stored parsed universe—not raw text—to market collection. The
   current market collector still supports exactly one ticker, so multi-ticker parses fail closed.

### 2. Build the quant execution infrastructure

1. Have the agent use the completed construction/repair preparation and gate workflow to create
   bootstrap tools in the plan's order: Black–Scholes/

   Greeks, IV solver, realized volatility, payoff/break-even, instrument comparison, then a
    binomial tree. The agent, not a human, writes these tools.
2. After a pending specialized tool is used, enqueue its generalization task. Add a worker that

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
- `workspace/` is private and gitignored. It contains legacy archived AAPL market snapshots and
  the historical cache from smoke tests; do not commit it. New retained analytical artifacts must
  migrate to their thesis-local workspace rather than accumulate as global context.
- Keep all Webull calls read-only unless and until Phase 7 execution work is explicitly requested.
- Update this document and the relevant plan/prompt version whenever an architectural decision
changes.

## Current verification baseline

At this handoff, the full local suite passes:

```sh
uv run pytest          # 73 tests
uv run ruff check .
uv run mypy src tests
```

## 2026-12-02 · Terminal interaction and clarification modes

- Use the full terminal width for conversation, composer, and footer. Terminal paste preserves multiline drafts until Enter. F4 copies selected output, the current notebook section, or the latest answer. Local macOS uses pbcopy. Other terminals can accept OSC 52 or use native selection and Copy.
- Use /mode before submitting a thesis or during claim review to switch between Relaxed (default) and Hands-on. Reopening a saved chat restores its mode. Relaxed proceeds with labeled assumptions for minor uncertainties. Hands-on can offer a consequential optional question. Enter a numbered choice, write your own answer, or use /skip to start research with the displayed assumptions. Required ambiguities still need an answer or /edit. Research confirmation does not approve a ticket.
