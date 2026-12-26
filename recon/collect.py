"""Collect a window of real CoW Protocol auctions into one snapshot file.

Read-only. Uses the public order book API and a public Ethereum node, no keys.
"""

import argparse
import gzip
import json
import time

import requests

API = "https://api.cow.fi/mainnet/api"
NODE = "https://ethereum-rpc.publicnode.com"
SETTLEMENT = "0x9008d19f58aabd9ed0d60971565aa8510560ab41"
TRADE_TOPIC = "0xa07a543ab8a018198e99ca0184c93fe9050a79400a0a723441f84de1d972cc17"
PAGE = 1000  # the API returns only 10 trades unless asked for more
LATE_BLOCKS = 5  # how far past the last deadline to look for late or reverted attempts
SETTLE_CALLDATA_MIN = 600  # shorter inputs cannot hold a settlement


class Client:
    def __init__(self, session=None, pause=0.35, sleep=time.sleep):
        self.session = session or requests.Session()
        self.pause = pause
        self.sleep = sleep

    def _send(self, send):
        for attempt in range(6):
            try:
                response = send()
            except (requests.ConnectionError, requests.Timeout):
                response = None
            if response is not None and response.status_code != 429 and response.status_code < 500:
                return response
            self.sleep(2**attempt)
        raise RuntimeError("gave up after 6 attempts")

    def get(self, path, **params):
        """Return the JSON body, or None when the API has no such record."""
        self.sleep(self.pause)
        response = self._send(lambda: self.session.get(API + path, params=params, timeout=30))
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def trades(self, uid):
        rows = []
        while True:
            page = self.get("/v2/trades", orderUid=uid, limit=PAGE, offset=len(rows)) or []
            rows += page
            if len(page) < PAGE:
                return rows

    def node(self, method, *params):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        for attempt in range(6):
            reply = self._send(lambda: self.session.post(NODE, json=body, timeout=30))
            reply.raise_for_status()
            result = reply.json().get("result")
            if result is not None:
                return result
            self.sleep(2**attempt)
        raise RuntimeError(f"node returned no result for {method}")


def decode_trade(log):
    """Decode a GPv2Settlement Trade event into the order id and executed amounts."""
    data = bytes.fromhex(log["data"][2:])

    def word(position):
        return int.from_bytes(data[position : position + 32], "big")

    offset = word(5 * 32)
    uid = data[offset + 32 : offset + 32 + word(offset)]
    if len(uid) != 56:
        raise ValueError("order uid must be 56 bytes")
    return {"uid": "0x" + uid.hex(), "sell": str(word(2 * 32)), "buy": str(word(3 * 32))}


def chain_trades(receipt):
    return [
        {
            "tx": receipt["transactionHash"],
            "block": int(receipt["blockNumber"], 16),
            "log_index": int(log["logIndex"], 16),
            **decode_trade(log),
        }
        for log in receipt["logs"]
        if log["address"].lower() == SETTLEMENT and log["topics"][0] == TRADE_TOPIC
    ]


def attempted_auction(calldata, auction_ids):
    """Solvers append the auction id to settlement calldata as 8 bytes. Find it."""
    if len(calldata) < SETTLE_CALLDATA_MIN:
        return None
    tail = calldata[-400:]
    return next((i for i in auction_ids if f"{i:016x}" in tail), None)


def attempted_orders(calldata, uids):
    """Pick the orders a settlement tried to fill.

    Calldata has no order id, but it holds the order's expiry as a full word, and the
    last 4 bytes of the id are that expiry.
    """
    return [uid for uid in uids if uid[-8:].rjust(64, "0") in calldata]


def collect_auctions(client, last, count):
    auctions, missing, auction_id = [], [], last
    while len(auctions) < count:
        body = client.get(f"/v2/solver_competition/{auction_id}")
        if body is None:
            missing.append(auction_id)
        else:
            winners = [s for s in body["solutions"] if s["isWinner"]]
            auctions.append(
                {
                    "id": auction_id,
                    "start": body["auctionStartBlock"],
                    "deadline": body["auctionDeadlineBlock"],
                    "winners": [
                        {
                            "solver": w["solverAddress"].lower(),
                            "ranking": w["ranking"],
                            "score": w["score"],
                            "tx": w.get("txHash"),
                            "orders": [
                                {"uid": o["id"], "sell": o["sellAmount"], "buy": o["buyAmount"]}
                                for o in w["orders"]
                            ],
                        }
                        for w in winners
                    ],
                }
            )
        auction_id -= 1
    return auctions, missing


def collect_chain(client, auctions):
    by_deadline = {}
    for a in auctions:
        by_deadline.setdefault(a["deadline"], []).append(a["id"])
    unsettled = {
        a["id"]: [o["uid"] for w in a["winners"] if not w["tx"] for o in w["orders"]]
        for a in auctions
    }
    wanted = {w["tx"] for a in auctions for w in a["winners"] if w["tx"]}
    first = min(a["start"] for a in auctions)
    last = max(a["deadline"] for a in auctions) + LATE_BLOCKS
    trades, reverted = [], []
    for number in range(first, last + 1):
        block = client.node("eth_getBlockByNumber", hex(number), True)
        receipts = {
            r["transactionHash"]: r for r in client.node("eth_getBlockReceipts", hex(number))
        }
        near = [i for d in range(number - LATE_BLOCKS, number + 3) for i in by_deadline.get(d, [])]
        for tx in block["transactions"]:
            receipt = receipts[tx["hash"]]
            if tx["hash"] in wanted:
                trades += chain_trades(receipt)
                wanted.discard(tx["hash"])
            elif receipt["status"] == "0x0":
                auction_id = attempted_auction(tx["input"], near)
                if auction_id:
                    reverted.append(
                        {
                            "tx": tx["hash"],
                            "block": number,
                            "auction": auction_id,
                            "from": tx["from"].lower(),
                            "to": (tx["to"] or "").lower(),
                            "orders": attempted_orders(tx["input"], unsettled[auction_id]),
                        }
                    )
    for tx in sorted(wanted):  # settled outside the scanned blocks
        trades += chain_trades(client.node("eth_getTransactionReceipt", tx))
    return trades, reverted, {"first": first, "last": last}


def collect_orders(client, auctions):
    orders, trades = [], []
    for uid in sorted({o["uid"] for a in auctions for w in a["winners"] for o in w["orders"]}):
        order = client.get(f"/v1/orders/{uid}")
        orders.append(
            {
                "uid": uid,
                "status": order["status"] if order else None,
                "kind": order["kind"] if order else None,
                "partial": order["partiallyFillable"] if order else None,
            }
        )
        trades += [
            {
                "uid": uid,
                "tx": t["txHash"],
                "block": t["blockNumber"],
                "log_index": t["logIndex"],
                "sell": t["sellAmount"],
                "buy": t["buyAmount"],
            }
            for t in client.trades(uid)
        ]
    return orders, trades


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--auctions", type=int, default=300)
    parser.add_argument(
        "--last", type=int, help="newest auction id (default: 400 before the latest)"
    )
    parser.add_argument("--out", default="data/snapshot.json.gz")
    args = parser.parse_args()
    client = Client()
    last = args.last or client.get("/v2/solver_competition/latest")["auctionId"] - 400
    auctions, missing = collect_auctions(client, last, args.auctions)
    print(f"{len(auctions)} auctions, {len(missing)} ids without a competition", flush=True)
    chain, reverted, blocks = collect_chain(client, auctions)
    print(f"{len(chain)} on-chain trades, {len(reverted)} reverted attempts", flush=True)
    orders, api = collect_orders(client, auctions)
    print(f"{len(orders)} orders, {len(api)} API trades", flush=True)
    snapshot = {
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "blocks": blocks,
        "missing_auctions": missing,
        "auctions": auctions,
        "chain_trades": chain,
        "reverted": reverted,
        "orders": orders,
        "api_trades": api,
    }
    with gzip.open(args.out, "wt", encoding="utf-8") as file:
        json.dump(snapshot, file, separators=(",", ":"))


if __name__ == "__main__":
    main()
