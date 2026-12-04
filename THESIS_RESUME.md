# Offline thesis resumption

Use the normal replay TUI with the original workspace and fixture. Enter
`resume thesis-<id>` using the identifier printed during claim or ticket review.
The TUI checks the thesis manifest against the SQLite audit digest, verifies
the files and authoritative records, and checks the original graph checkpoint.
Tickets and approvals retain their original database identities and hashes.

Fresh replay market and portfolio observations are required to reopen a ticket.
An unchanged draft reuses its graph thread and ticket. A changed, valid quote,
portfolio snapshot, or policy can produce a new fixture draft on that thread.
Claim-linked research stays scoped to the thesis. Superseded decision records and
tickets remain available. A reviewed ticket with changed inputs requires a new
review workflow. The SQLite audit includes the revalidation time, changed input
categories, reused record IDs, and affected steps.

The library retains immutable tool source under `versions/<sha256>/tool.py`.
The thesis pins the version, source hash, library path, and promotion evidence.
New executed results record the producing host Git revision and dependency pins.
Resume rejects a missing, corrupted, or demoted tool. A synthetic comparison
cannot stand in for a pinned tool after its inputs change.

## Scope

The replay fixture is the offline source of fresh observations. Changed research
sources require fresh evidence collection. See [the offline release note](OFFLINE_RELEASE.md)
for supported sector profiles, excerpt lookup, and current live-release gaps.
Historical checkpoint migration and cross-thesis imports remain deferred. The project's
portfolio source determines which position changes can be observed.
