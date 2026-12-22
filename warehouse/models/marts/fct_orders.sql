-- One row per order. sales_region is repeated here so row rules can filter the fact directly.
select o.order_id, o.customer_id, o.store_id, o.order_date, o.status, o.channel, s.region as sales_region
from {{ ref('stg_orders') }} o
join {{ ref('stg_stores') }} s using (store_id)
