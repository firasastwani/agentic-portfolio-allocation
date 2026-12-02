# Manual limit ladder

Section 10 is available as a local, informational buy-side preview. A new draft stores either
the reviewed ladder or a withholding reason. The ticket and journal render the same persisted
record. Tickets written before this field was added retain their original serialization and hash.

Run `uv run --offline thesis --replay tests/fixtures/replay/supported_shares.json` from the
project checkout. Submit the prefilled thesis and confirm the claims. The synthetic example
shows five shares, a 99/100 quote, a 0.05 tick and a 99.85 ceiling. Its five hypothetical
limits are 99.50, 99.60, 99.70, 99.80 and 99.85. Approval records a review only.

For a what-if continuation after a reported unfilled attempt, run
`thesis --replay-ladder .replay-workspace TICKET_ID CAPTURE.json [CAPTURE.json ...]`.
Supply one chronological replay capture per unfilled attempt, starting from the original ticket.
Each capture needs a separate synthetic fair-cap, tick and fee reference bound to the normalized
snapshot digest and ordered symbols. The digest excludes the import-generated snapshot ID.
Resume treats a changed reference as a change to the draft inputs. The continuation command
checks the persisted ticket hash and refuses a rejected ticket.
An unchanged quote advances one step; a moving quote re-anchors at its midpoint, subject to the
lowest ceiling seen. The preview prints the results and does not update the ticket or review.
It assumes the user has reported **zero fills** and does not reconcile a partially filled order.

The configurable `[manual_walk]` risk settings default to five total attempts, 15 seconds apart,
a step of 10% of spread, and a 1% stop relative to the original underlying midpoint. A buy
midpoint rounds down to a valid tick within the spread. A step rounds up to at least one tick.
Both legs of a vertical must be current, unexpired and match the reviewed 1:1 package. The
package bid is long bid minus short ask. Its ask is long ask minus short bid. A package never
generates separate leg ladders. Each price uses final size, reviewed limit and loss, account
and policy caps, and the more conservative of the recorded fee provision and independent fees.
An exhausted preview reports the last quote and stops.

## Release gaps

The independent reference is a synthetic replay input. Its digest binds it to the quote;
it does not authenticate a live pricing source. Production requires a receipt-backed canonical
pricer using the higher of current IV and forecast realized volatility plus an explicit tolerance,
validated fee schedules and instrument/package tick rules (including tier changes). Production
tickets withhold the ladder while those inputs are unavailable. Live quote refresh, partial fills,
sells, scheduling, order submission, replacement and cancellation are outside this preview.
