# Activity Log

## 2026-11-30 — Merge design brief into plan.md (v2)

### Prompts

1. Earlier in the session: "View plan.md, let's consider if google adk is the right choice for this project. I am also considering LangGraph. Deeply explain the tradeoffs and potential architecture shifts required by each framework." The answer was analysis only, with no file changes. It recommended LangGraph, reducing the LLM agents to the orchestrator and research roles, and keeping approval authority outside framework state.
2. "Here is some additional context/planning that I want you to combine with the existing plan.md to flesh it out further, ask me questions where clarification is needed", followed by the "Agentic Trading Thesis System: Design Plan" brief (sections 1–18: owner and goal, SNEX test case, orchestrator and specialist agents, data flow, options knowledge, quant toolbox, Webull data layer, human gating, models, roadmap, decision agent, persistent tool library, data caching, settled technical decisions, recommend-only rollout, risks, open questions, caveats).
3. "No need to make a new branch, just push to main."

### Steps taken

1. Read the existing `plan.md` (v1: portfolio allocation, Google ADK, PostgreSQL, stocks/ETFs first, paper-broker phase).
2. Compared it with the brief and listed the conflicts:
   - product focus (thesis-to-trade versus allocation);
   - when options are supported;
   - framework (ADK versus LangGraph);
   - storage (PostgreSQL versus no database server);
   - paper trading (planned in v1, rejected in the brief);
   - LLM agents versus deterministic services;
   - agent-written quant tools versus v1's "code, not an LLM, calculates" rule.
3. Checked the brief's Webull claims against official sources (developer.webull.com, `webull-inc/webull-openapi-python-sdk`, `webull-inc/webull-openapi-mcp`):
   - the option snapshot returns `imp_vol` and Greeks;
   - rate limits: 20 symbols per query and about 60 snapshot requests per minute;
   - option market data needs a subscription;
   - the MCP server includes order-placement tools, defaults to the UAT sandbox, and supports `WEBULL_TOOLSETS` filtering.
4. Confirmed the GitHub repo is private, but still moved personal data (journal, memory, snapshots) to a separate gitignored `workspace/` repo.
5. Rewrote `plan.md` as v2 (25 sections). Main resolutions:
   - Thesis-to-trade is primary; allocation moves to a later phase.
   - LangGraph with a SQLite checkpointer; approval authority lives in the database, not graph state.
   - Market-data, portfolio, and execution are deterministic services, not LLM agents.
   - SQLite for transactional state, Parquet/DuckDB for history, Markdown/git for the journal.
   - The system uses the Webull SDK only; no agent gets MCP trading tools.
   - A fixed, human-written quant core plus a gated, sandboxed library of agent-written tools.
   - Answers to the brief's open questions: claim schema, auditable instrument selection, limit-walk algorithm, minimum viable backtest, tool gate and registry, decision-agent hooks and rubber-stamp tests.
   - A merged 11-phase roadmap.
6. Marked unresolved points as [Q1]–[Q8] in section 24, each with a working assumption, to be confirmed with Firas.
7. Committed to `main` and pushed, as instructed.

## 2026-11-30 — Apply owner answers to Q1–Q8

### Prompt

Answers to the question form:

| Question | Answer |
| --- | --- |
| Q1 scope | Thesis-to-trade primary; allocation later |
| Q2 options | Long calls/puts + vertical debit spreads, no short premium |
| Q3 storage | SQLite |
| Q4 tool promotion | Auto-promote after tests; flag for later skim |
| Q5 interface | Textual TUI |
| Q6 data budget | $0, free sources only |
| Q7a per-idea risk | 10% of account |
| Q7b per-name cap | None |
| Q8 exits | Scheduled checks that only notify, never trade |

### Steps taken

1. Recorded Q1, Q2, Q3 and Q5 as decisions in section 23 and removed their markers. They matched the working assumptions.
2. Q4: changed tool promotion to automatic. Because nobody reviews a tool before use, added compensating controls (new section 10.4):
   - core-library values take precedence;
   - `unreviewed` labels on tickets;
   - human-curated reference cases the agent cannot edit;
   - mutation-testing and coverage thresholds;
   - differential checks;
   - runtime bounds checks with automatic demotion.

   Renumbered later subsections (10.5–10.7).
3. Q6: added section 13.5 on free data sources: Webull for prices and fundamentals, SEC EDGAR, FRED, a free second price source, and the transcript/analyst-note gap. The price cross-check now uses a tolerance that allows for delayed free quotes.
4. Q7: set the hard limit to a maximum loss per idea of 10% of account equity, defined for options and for shares (8.5, 15). Removed the per-name cap; concentration now produces a non-blocking warning, and the critic must address it.
5. Q8: added section 16.2, a scheduled, read-only exit-alert monitor with no LLM, no tickets and no orders, and no import of the execution gateway. Rules are generated from ticket exit plans. Also updated scope, the architecture diagram, records (`alert_rule`, `alert_event`), the human-written code list, tests, the roadmap (phase 5), and risks.
6. Replaced the open questions with three follow-ups (alert channel, share-position loss definition, concentration warning threshold), each with a working default, plus implementation-time items.
7. Committed to `main` and pushed.

## 2026-11-30 — Apply owner answers to Q9–Q11

### Prompt

Answers to the follow-up form: Q9 alert channel is email; Q10 share purchases count 30% of notional against the per-idea limit; Q11 no concentration warning, just show the number.

### Steps taken

1. Q9: section 16.2 now specifies email alerts:
   - SMTP app password or a transactional email free tier, with credentials kept separate from Webull's;
   - minimal message content (no account value, size, or P&L);
   - deduplication and a daily digest;
   - an email when the monitor can't run or gets bad data, plus a daily "monitor ran" line;
   - failed sends shown in the TUI.
2. Q10: sizing (8.5) counts shares at 30% of notional. Tickets show the loss at both 30% and 50%, because a one-session gap can exceed 30% (SNEX reportedly fell about 27%).
3. Q11: removed the concentration warning everywhere (8.5, 15, 22). Concentration is shown as a plain number, and the critic may raise it but is not required to.
4. Updated decisions (23), cleared the owner questions (24), and recorded the concentration and gap risk in section 22.
5. Committed to `main` and pushed.

## 2026-11-30 — Restructure plan so the design brief takes precedence (v3)

### Prompt

"I want you to prioritize the pasted plan over the old plan where overlap exists. For example, the new plan talks about not actually having any baseline tools for the quant agent, but rather developing the clear workflow for it to develop its own tooling and save them for later (as well as running them in docker). make sure this is how the plan is set up"

### Steps taken

1. Audited v2 for places where v1 material, or my own additions, overrode the brief. Found:
   - a human-written quant core library (the brief has none);
   - the market-data, portfolio, and execution agents turned into plain services (the brief has them as agents);
   - the tool library deferred to phase 8 (the brief makes the quant module phase 2);
   - the journal moved ahead of the brief's phase 5;
   - a section order that hid the brief's structure.
2. Rewrote `plan.md` as v3, following the brief's section order, with a precedence note at the top. Sections kept from v1 are labeled "(retained from v1)", and answers to the brief's open questions are labeled "(added)".
3. Quant (section 7): removed the human-written core.
   - The quant agent starts with an empty library and builds every tool through a fixed search → build → sandbox test → save → reuse workflow.
   - It starts with infrastructure only: registry, Docker sandbox runner, testing gate, and human-curated reference cases (test data, not code).
   - Defined the toolbox, a bootstrapping order for the first tools, `quant_tools/INDEX.md` as the registry with one canonical tool per quantity, and the testing gate.
   - Replaced "core values take precedence" with canonical-tool agreement and cross-checks against Webull's reported IV and Greeks.
   - Instrument comparison is now a tool the agent builds to a fixed specification.
4. Restored the brief's agent roster. Safety-critical checks live inside each agent's tools: data validation in the market-data tools, and the execution agent's order tools accept only an approved `ticket_id`.
5. Roadmap now follows the brief's phases:
   - phase 0: prototype skeleton;
   - phase 1: data layer;
   - phase 2: quant tool-building workflow, with the agent producing Black–Scholes, Greeks, IV, and historical vol;
   - phase 3: research, macro, and portfolio agents plus parsing;
   - phase 4: critic, decision, and ticket;
   - phase 5: journal and the recommend-only week;
   - phase 6: review.

   Added after those: execution, allocation, and asset expansion.
6. Kept all owner decisions from the question rounds, and kept the v1 sections the brief does not cover: `memory.md`, research protocol, domain records, execution controls, and reports.
7. Committed to `main` and pushed.
