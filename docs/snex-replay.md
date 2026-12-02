# SNEX retrospective acceptance replay

From the repository root, run `uv run --offline thesis --replay tests/fixtures/replay/snex_2026_q4.json`. Press Enter for the supplied thesis, enter `confirm`, then review the ticket. Entering `approve` records the human review. The expected outcome is `wait` and the terminal state is `not_placed`. The journal and archived validation report are under `.replay-workspace/`.

The review clock is November 30, 2026 at 10:00 a.m. Eastern. The input contains a fixture parser response, synthetic shares already held, and a synthetic July 16, 2027 call with a $1 bid, $3 ask and open interest of two. There is no recorded quantitative recommendation. These numbers illustrate the thin-chain filter and cannot establish what SNEX options or an account were worth. The replay measures workflow behavior and supplies no investment-performance observations.

## Source inventory

The fixture transcribes numeric cells and their units, row names and period columns. Each SHA-256 covers the UTF-8 numeric extract in the fixture. The original SEC pages can be inspected using the links below. The capture timestamps record this retrospective collection in UTC. The original release was after market close November 18; November 19 was the call and the following trading session.

| Item | Public availability and capture | Frozen facts |
| --- | --- | --- |
| [Form 8-K, Exhibit 99.1](https://www.sec.gov/Archives/edgar/data/913760/000091376026000044/snex2026er_exhq4roll.htm) · [filing index](https://www.sec.gov/Archives/edgar/data/913760/000091376026000044/0000913760-26-000044-index.htm) | Accepted November 18 at 21:25:37 UTC. Transcribed December 2 at 01:00:30 UTC. | Quarters ended September 30, 2026 and 2025. Diluted EPS was $0.66 and $0.70. Institutional segment income was $98.9m and $132.1m. Self-Directed/Retail segment income was $6.4m and $14.5m. |
| [FY2026 Form 10-K](https://www.sec.gov/Archives/edgar/data/913760/000091376026000049/intl-20260930.htm) · [filing index](https://www.sec.gov/Archives/edgar/data/913760/000091376026000049/0000913760-26-000049-index.htm) | Accepted November 25 at 22:53:36 UTC. Transcribed December 2 at 01:01:31 UTC. | Annual net income was $525.4m for FY2026 and $305.9m for FY2025. Both periods ended September 30. |

Both segment income observations contradict the specified prior-year thresholds. The journal links each objection to its source cell, accession, period, acceptance time and actual retrieval time. The existing decision gate retains its requirement for timely supporting evidence. Capturing a previously public document later does not turn it into a contemporaneous system observation.

## Unresolved at this checkpoint

- A net-insider-sales claim needs a complete, reconciled trailing-year Form 4/4-A inventory.
- A shareholder inquiry was publicly announced. The [November 19 firm-issued notice](https://www.accessnewswire.com/newsroom/en/business-and-professional-services/snex-investor-alert-levi-and-korsinsky-notifies-investors-of-inv-1254396) is background for the objection. No legal finding is encoded in the fixture.
- A February earnings date needs an issuer announcement available by the review clock. A gap before expiry remains possible.
- The option IV premium needs an authentic contemporaneous contract quote and comparable realized-volatility history. A consensus surprise and the size of the share-price drop require separately sourced pre-release estimates and comparable closes.

The acceptance case covers those evidence dispositions. A historical candidate ranking, fill simulation, full source inventory and the manual limit-walk ladder remain separate work.
