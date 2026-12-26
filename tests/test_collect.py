import json
from pathlib import Path

import pytest

from recon import collect

RECEIPT = json.loads(Path(__file__).with_name("receipt.json").read_text())

# Amounts checked against CoW's own competition record for this order.
EXPECTED = {
    "tx": "0xb8c8abe48e4b6488217cbf48e4b116a58566b59abc8d8a4bb58f0f2f59c17dfe",
    "block": 26710892,
    "log_index": 265,
    "uid": "0xda5268e7bdc0c61d489746f4b4f438bfdcbb17b1792e585452b23c9139eb0de98eb3efea8a3e46c145a13b5873c6e5c129e5d7876b2f07ff",  # noqa: E501
    "sell": "250000000",
    "buy": "250000000000000000000",
}


class Reply:
    def __init__(self, status, body=None):
        self.status_code, self.body = status, body

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeApi:
    """Pages like the real endpoint: 10 rows unless a limit is given."""

    def __init__(self, trades=0, statuses=()):
        self.trades, self.statuses, self.calls = trades, list(statuses), 0

    def get(self, url, params, timeout):
        self.calls += 1
        if self.statuses:
            return Reply(self.statuses.pop(0))
        start, limit = params.get("offset", 0), params.get("limit", 10)
        return Reply(200, list(range(self.trades))[start : start + limit])


def client(api):
    return collect.Client(session=api, sleep=lambda _: None)


def test_decodes_a_real_trade_event():
    [trade] = collect.chain_trades(RECEIPT)
    assert trade == EXPECTED


def test_other_logs_and_contracts_are_ignored():
    copy = json.loads(json.dumps(RECEIPT))
    copy["logs"][1]["address"] = "0x" + "11" * 20
    assert collect.chain_trades(copy) == []


def test_malformed_trade_is_refused():
    log = dict(RECEIPT["logs"][1])
    log["data"] = log["data"][: 2 + 64 * 7]
    with pytest.raises(ValueError):
        collect.decode_trade(log)


@pytest.mark.parametrize("total", [0, 10, 11, 1000, 2500])
def test_every_trade_is_read(total):
    assert len(client(FakeApi(total)).trades("0x")) == total


def test_the_default_page_hides_older_trades():
    api = FakeApi(24)
    assert len(client(api).get("/v2/trades", orderUid="0x")) == 10
    assert len(client(api).trades("0x")) == 24


def test_rate_limit_is_retried_then_given_up():
    assert client(FakeApi(3, [429, 503])).trades("0x") == [0, 1, 2]
    api = FakeApi(3, [429] * 20)
    with pytest.raises(RuntimeError):
        client(api).trades("0x")
    assert api.calls == 6


def test_missing_record_is_none_but_other_errors_stop_the_run():
    assert client(FakeApi(0, [404])).get("/x") is None
    with pytest.raises(RuntimeError):
        client(FakeApi(0, [403])).get("/x")


def test_reverted_calldata_names_only_the_order_it_tried():
    tried, other = "0x" + "ab" * 52 + "6b2f07ff", "0x" + "ab" * 52 + "6b2f0800"
    calldata = "0x" + "0" * 56 + "6b2f07ff" + "0" * 64
    assert collect.attempted_orders(calldata, [tried, other]) == [tried]


def test_auction_id_is_found_only_in_a_settlement_tail():
    tail = f"{14543342:016x}"
    assert collect.attempted_auction("0x" + "0" * 700 + tail, [1, 14543342]) == 14543342
    assert collect.attempted_auction("0x" + tail + "0" * 700, [14543342]) is None
    assert collect.attempted_auction("0x" + tail, [14543342]) is None
