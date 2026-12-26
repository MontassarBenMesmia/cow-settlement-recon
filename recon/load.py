"""Load a snapshot file into the raw schema. Safe to run again: it replaces the data."""

import argparse
import gzip
import json
import os

import psycopg

SCHEMA = """
drop schema if exists raw cascade;
create schema raw;
create table raw.solutions (
    auction_id bigint, start_block bigint, deadline_block bigint, solver text,
    ranking int, score numeric(78, 0), tx_hash text,
    primary key (auction_id, ranking)
);
create table raw.solution_orders (
    auction_id bigint, ranking int, order_uid text,
    promised_sell numeric(78, 0), promised_buy numeric(78, 0),
    primary key (auction_id, ranking, order_uid)
);
create table raw.chain_trades (
    order_uid text, tx_hash text, block_number bigint, log_index int,
    sell_amount numeric(78, 0), buy_amount numeric(78, 0),
    primary key (block_number, log_index)
);
create table raw.api_trades (like raw.chain_trades including all);
create table raw.reverted (
    tx_hash text, block_number bigint, auction_id bigint,
    from_address text, to_address text, order_uid text,
    primary key (tx_hash, order_uid)
);
create table raw.orders (
    order_uid text primary key, status text, kind text, partially_fillable boolean
);
"""


def rows(snapshot):
    solutions, orders = [], []
    for a in snapshot["auctions"]:
        for w in a["winners"]:
            solutions.append(
                (a["id"], a["start"], a["deadline"], w["solver"], w["ranking"], w["score"], w["tx"])
            )
            orders += [(a["id"], w["ranking"], o["uid"], o["sell"], o["buy"]) for o in w["orders"]]

    def trades(key):
        return [
            (t["uid"], t["tx"], t["block"], t["log_index"], t["sell"], t["buy"])
            for t in snapshot[key]
        ]

    return {
        "solutions": solutions,
        "solution_orders": orders,
        "chain_trades": trades("chain_trades"),
        "api_trades": trades("api_trades"),
        "reverted": [
            (r["tx"], r["block"], r["auction"], r["from"], r["to"], uid)
            for r in snapshot["reverted"]
            for uid in r["orders"]
        ],
        "orders": [(o["uid"], o["status"], o["kind"], o["partial"]) for o in snapshot["orders"]],
    }


def load(snapshot, connection):
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(SCHEMA)
        for table, values in rows(snapshot).items():
            with cursor.copy(
                psycopg.sql.SQL("copy raw.{} from stdin").format(psycopg.sql.Identifier(table))
            ) as copy:
                for value in values:
                    copy.write_row(value)


def connect():
    return psycopg.connect(
        host=os.environ.get("PGHOST", "localhost"),
        port=os.environ.get("PGPORT", "5433"),
        user=os.environ.get("PGUSER", "recon"),
        password=os.environ.get("PGPASSWORD", "recon"),
        dbname=os.environ.get("PGDATABASE", "recon"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", nargs="?", default="data/snapshot.json.gz")
    with gzip.open(parser.parse_args().snapshot, "rt", encoding="utf-8") as file:
        snapshot = json.load(file)
    with connect() as connection:
        load(snapshot, connection)
    print({table: len(values) for table, values in rows(snapshot).items()})


if __name__ == "__main__":
    main()
