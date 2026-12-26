-- One row per order in a winning solution: did it settle, and if not, what is known about why?
with wins as (
    select
        s.auction_id, s.ranking, s.solver, s.score, s.deadline_block, s.tx_hash,
        o.order_uid, o.promised_sell, o.promised_buy
    from {{ source('raw', 'solutions') }} as s
    inner join {{ source('raw', 'solution_orders') }} as o using (auction_id, ranking)
),

-- The solver appears as sender when it submits directly, as recipient when it uses its own contract.
reverts as (
    select
        w.auction_id, w.ranking, w.order_uid, min(r.tx_hash) as reverted_tx
    from wins as w
    inner join {{ source('raw', 'reverted') }} as r
        on r.auction_id = w.auction_id and r.order_uid = w.order_uid
        and w.solver in (r.from_address, r.to_address)
    where w.tx_hash is null
    group by w.auction_id, w.ranking, w.order_uid
),

next_fill as (
    select distinct on (w.auction_id, w.ranking, w.order_uid)
        w.auction_id, w.ranking, w.order_uid,
        t.block_number as filled_block, t.sell_amount as filled_sell, t.buy_amount as filled_buy
    from wins as w
    inner join {{ source('raw', 'api_trades') }} as t
        on t.order_uid = w.order_uid and t.block_number > w.deadline_block
    where w.tx_hash is null
    order by w.auction_id, w.ranking, w.order_uid, t.block_number, t.log_index
)

select
    w.*,
    t.block_number as settled_block,
    t.sell_amount as settled_sell,
    t.buy_amount as settled_buy,
    r.reverted_tx,
    case
        when t.block_number <= w.deadline_block then 'settled'
        when t.block_number > w.deadline_block then 'settled_late'
        when w.tx_hash is not null then 'missing_from_tx'
        when r.reverted_tx is not null then 'reverted'
        else 'never_landed'
    end as outcome,
    -- What happened to the user's order after the winning solution failed to settle.
    case
        when w.tx_hash is not null then null
        when f.filled_block is not null then 'filled_later'
        else coalesce(o.status, 'unknown')
    end as aftermath,
    f.filled_block - w.deadline_block as blocks_waited,
    -- Price the user finally got against the price the failed win promised, in basis points.
    -- Only whole-order fills are comparable.
    case
        when not o.partially_fillable then
            round(((f.filled_buy / f.filled_sell) / (w.promised_buy / w.promised_sell) - 1) * 10000, 4)
    end as price_change_bps
from wins as w
left join {{ source('raw', 'chain_trades') }} as t
    on t.tx_hash = w.tx_hash and t.order_uid = w.order_uid
left join reverts as r
    on r.auction_id = w.auction_id and r.ranking = w.ranking and r.order_uid = w.order_uid
left join next_fill as f
    on f.auction_id = w.auction_id and f.ranking = w.ranking and f.order_uid = w.order_uid
left join {{ source('raw', 'orders') }} as o on o.order_uid = w.order_uid
