# CoW settlement reconciliation

CoW Protocol runs an auction for every batch of orders, and the winning solver has to settle on-chain before a deadline. This project takes 300 real Ethereum auctions and answers one question for every winning order: did it settle, and if not, what does the public record say?

[See the results page](https://montassarbenmesmia.github.io/cow-settlement-recon/)

![Each square is one winning order, coloured by what happened to it](docs/screenshot.png)

## What it found

Auctions 14542770 to 14543109, collected on 26 December 2026.

| | |
|---|---|
| Winning solutions | 665 |
| Never settled | 195 (29%) |
| Failed orders with a reverted transaction | 10 |
| Failed orders with no transaction found | 197 |

The failures touched 159 different orders. A later auction filled 70 of them, 72 expired, 15 were cancelled and 2 were still open.

I expected late fills to cost users. For the 66 fill-or-kill orders that were filled later, the median price change against the first failed win was 0 basis points: 29 got a worse price, 24 a better one, 13 the same. The median wait was one block.

When an order did settle, the winning solution, the on-chain `Trade` event and the trades API agreed to the last unit for all 528 orders.

## Two mistakes the checks caught

**A default page size looked like missing data.** In a 60-auction trial, 13 on-chain trades seemed to be missing from the API. They were older fills of one partially fillable order. `GET /api/v2/trades` returns 10 rows unless you ask for more, so the older ones were cut off. The collector now reads every page, and a test covers it.

**Ten reverts were blamed for 16 orders.** I first matched a reverted transaction to a win by auction and solver. A solver can win several times in one auction, and a dbt test flagged six such cases. The match now also needs the order's expiry, which is the last 4 bytes of its id, to appear in the transaction's calldata. Ten reverts now map to ten orders.

## Run it

You need Docker and Python 3.12. No API keys.

```
pip install -r requirements-dev.txt
docker compose up -d --wait
python -m recon.load
dbt build --profiles-dir .
python -m recon.report
```

This uses the saved data in `data/snapshot.json.gz`, so it gives the numbers above every time. CI fails if the committed results differ. To collect a fresh window, run `python -m recon.collect` first. 300 auctions took about 17 minutes, because it stays slow on purpose to respect the public API.

## How it works

1. `recon/collect.py` reads competitions, orders and trades from the CoW order book API, and blocks and receipts from a public Ethereum node.
2. `recon/load.py` puts the raw rows into PostgreSQL. Token amounts are `numeric(78, 0)`, since a float would lose units.
3. dbt builds three tables. `winning_orders` gives each order one outcome, `trade_check` compares the three sources, and `solver_summary` counts by solver.
4. `recon/report.py` writes the page and `docs/results.json`.

dbt runs 13 steps, including unit tests for each outcome and checks that no join drops or repeats an order. Pytest covers event decoding, paging, retries and revert matching.

## Limits

- "No transaction found" does not say whether the solver withheld the settlement, gave up after a simulation or sent it privately and it was dropped. Public data cannot separate these.
- Reverts are searched up to 5 blocks after the last deadline in the window, and only where the auction id appears near the end of the calldata.
- Two orders with the same expiry, solver and auction could not be told apart. A check fails if that happens across two solutions.
- It covers one window of about an hour on Ethereum. The 29% is not a general rate.
- It does not calculate rewards, penalties or slippage. Slippage needs transaction traces and Dune prices.

I built this with AI assistance (Claude Code) for the code and the page. It is independent and not affiliated with CoW DAO. The data is public blockchain and API data.
