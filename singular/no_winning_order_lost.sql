-- Joins must neither drop nor duplicate a winning order.
select 1
where (select count(*) from {{ ref('winning_orders') }})
    <> (select count(*) from {{ source('raw', 'solution_orders') }})
