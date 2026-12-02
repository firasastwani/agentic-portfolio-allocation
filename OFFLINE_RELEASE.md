# Recommend-only offline release

From the project root with the locked dependencies and sandbox image already cached:

```sh
uv run --offline thesis --replay tests/fixtures/replay/supported_shares.json
uv run --offline thesis --replay tests/fixtures/replay/snex_2026_q4.json
uv run --offline pytest -q tests/test_macro_resume.py tests/test_snex_replay.py
THESIS_TEST_DOCKER=1 uv run --offline pytest -q
uv run --offline ruff check src tests
uv run --offline mypy src tests
```

## Verified offline behavior

Submit the prefilled thesis, then enter `confirm`. The supported-shares fixture
produces a synthetic draft. The SNEX replay produces a wait with supplied filing
facts and unresolved claims. TUI review records the decision locally. The replay
workspace is `.replay-workspace/` under the working directory.

Open the same fixture and enter `resume <thesis-id>` to revalidate its draft.
Claim packets in `theses/<thesis-id>/evidence/` identify the claim and evidence
record. Use `excerpt <claim-id> <evidence-id>` in the active thesis to inspect a
retained filing quotation or the recorded finding. Source tier and direction
are available in the packet. A calibrated confidence score remains deferred.

The two-sector regression injects independent US financials and biotech
observations into interleaved TUI runs. Each profile binds its observations to
the ticker, geography, instrument, and thesis horizon. Financials requires
rates, credit, and funding. Biotech requires regulatory, funding, and risk
appetite. Each observation has a source ID, an as-of time, and an exclusive
expiry. An expired, missing, or changed observation requires reassessment.
Profiles are contextual inputs. They do not independently establish a claim.
Earlier fixtures without a profile identify that gap in their context summary.

## Live release gaps

- **Data and configuration.** Production needs authoritative sector and instrument
  classification, macro observations and expiry policy, independently validated
  portfolio and market inputs, and a canonical live fair-value cap, tick, and fee
  source. The fixtures use supplied labels, timestamps, and prices.
- **Resume and monitoring.** Live resume, settled-market quote refresh, automatic
  reassessment after macro revisions, and external scheduler and notification
  delivery remain pending. The local resume delta records refreshed sources
  and affected work. Other sectors, explicit cross-thesis import, and broader
  §14.2 efficiency metrics remain deferred.
- **Operational verification.** The observation week of real recommend-only
  journals and outcomes remains outstanding. Offline checks provide no live
  performance estimate or execution authorization.
