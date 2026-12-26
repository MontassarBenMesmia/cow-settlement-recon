-- Each reverted transaction must belong to one winning solution, or the counts are inflated.
select reverted_tx
from {{ ref('winning_orders') }}
where reverted_tx is not null
group by reverted_tx
having count(distinct (auction_id, ranking)) > 1
