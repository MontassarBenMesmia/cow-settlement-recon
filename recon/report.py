"""Write the results page and its data from the dbt tables."""

import argparse
import gzip
import json
from decimal import Decimal
from pathlib import Path

from psycopg.rows import dict_row

from recon.load import connect

ROOT = Path(__file__).parent

TOTALS = """
select
    count(distinct auction_id) as auctions_with_a_winner,
    count(distinct (auction_id, ranking)) as winning_solutions,
    count(distinct (auction_id, ranking))
        filter (where outcome <> 'settled') as unsettled_solutions,
    count(*) as winning_orders,
    count(*) filter (where outcome = 'settled') as settled,
    count(*) filter (where outcome = 'settled_late') as settled_late,
    count(*) filter (where outcome = 'reverted') as reverted,
    count(*) filter (where outcome = 'never_landed') as never_landed,
    count(distinct order_uid) filter (where outcome in ('reverted', 'never_landed')) as orders_hit
from recon.winning_orders
"""

AFTERMATH = """
select aftermath, count(*) as wins, count(distinct order_uid) as orders
from recon.winning_orders where aftermath is not null
group by aftermath order by wins desc, aftermath
"""

# An order can fail several times before it fills. Take its first failed win only.
WAIT = """
with first_failure as (
    select distinct on (order_uid) * from recon.winning_orders
    where aftermath = 'filled_later' and price_change_bps is not null
    order by order_uid, auction_id
)
select
    count(*) as orders,
    percentile_disc(0.5) within group (order by blocks_waited) as median_blocks,
    max(blocks_waited) as max_blocks,
    count(*) filter (where price_change_bps < 0) as worse_price,
    count(*) filter (where price_change_bps = 0) as same_price,
    count(*) filter (where price_change_bps > 0) as better_price,
    round(percentile_cont(0.5) within group (order by price_change_bps)::numeric, 2) as median_bps,
    round(min(price_change_bps), 2) as worst_bps,
    round(max(price_change_bps), 2) as best_bps
from first_failure
"""

TRADES = """
select
    count(*) as compared,
    count(*) filter (where result = 'match') as matched
from recon.trade_check
"""

MARKS = """
select
    auction_id, deadline_block, order_uid, solver, outcome, aftermath, blocks_waited,
    round(price_change_bps, 2) as price_change_bps, coalesce(tx_hash, reverted_tx) as tx
from recon.winning_orders order by auction_id, ranking, order_uid
"""


def query(connection):
    def run(sql):
        with connection.cursor(row_factory=dict_row) as cursor:
            return cursor.execute(sql).fetchall()

    return {
        "totals": run(TOTALS)[0],
        "aftermath": run(AFTERMATH),
        "wait": run(WAIT)[0],
        "trades": run(TRADES)[0],
        "solvers": run("select * from recon.solver_summary order by wins desc, solver"),
        "marks": run(MARKS),
    }


def number(value):
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(type(value))


def render(results):
    data = json.dumps(results, default=number, separators=(",", ":")).replace("<", "\\u003c")
    return (ROOT / "page.html").read_text(encoding="utf-8").replace("/*DATA*/null", data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", default="data/snapshot.json.gz")
    parser.add_argument("--out", default="docs")
    args = parser.parse_args()
    with gzip.open(args.snapshot, "rt", encoding="utf-8") as file:
        snapshot = json.load(file)
    with connect() as connection:
        results = query(connection)
    results["snapshot"] = {
        "collected_at": snapshot["collected_at"],
        "first_auction": min(a["id"] for a in snapshot["auctions"]),
        "last_auction": max(a["id"] for a in snapshot["auctions"]),
        "auctions": len(snapshot["auctions"]),
        **snapshot["blocks"],
    }
    out = Path(args.out)
    out.mkdir(exist_ok=True)
    summary = {k: v for k, v in results.items() if k != "marks"}
    (out / "results.json").write_text(
        json.dumps(summary, default=number, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (out / "index.html").write_text(render(results), encoding="utf-8", newline="\n")
    print(json.dumps(summary, default=number, indent=2))


if __name__ == "__main__":
    main()
