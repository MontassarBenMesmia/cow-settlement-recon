-- One row per on-chain trade of a winning order, compared with the other two sources.
select
    c.tx_hash, c.log_index, c.order_uid, c.block_number,
    case
        when a.order_uid is null then 'missing_from_api'
        when a.sell_amount <> c.sell_amount or a.buy_amount <> c.buy_amount then 'api_differs'
        when w.promised_sell <> c.sell_amount or w.promised_buy <> c.buy_amount then 'promise_differs'
        else 'match'
    end as result
from {{ source('raw', 'chain_trades') }} as c
inner join {{ ref('winning_orders') }} as w
    on w.tx_hash = c.tx_hash and w.order_uid = c.order_uid
left join {{ source('raw', 'api_trades') }} as a
    on a.tx_hash = c.tx_hash and a.log_index = c.log_index and a.order_uid = c.order_uid
