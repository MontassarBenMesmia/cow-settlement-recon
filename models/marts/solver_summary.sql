-- Winning solutions per solver. The score is in wei, so it is only shown as ETH at the end.
with solutions as (
    select
        auction_id, ranking, solver, score,
        bool_and(outcome = 'settled') as settled,
        bool_or(outcome = 'reverted') as reverted
    from {{ ref('winning_orders') }}
    group by auction_id, ranking, solver, score
)

select
    solver,
    count(*) as wins,
    count(*) filter (where settled) as settled,
    count(*) filter (where reverted) as reverted,
    count(*) filter (where not settled) as not_settled,
    round(coalesce(sum(score) filter (where not settled), 0) / 1e18, 9) as unsettled_score_eth
from solutions
group by solver
