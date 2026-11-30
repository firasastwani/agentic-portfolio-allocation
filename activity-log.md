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
