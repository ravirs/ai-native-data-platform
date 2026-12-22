-- One row per order line. Amounts are rounded once, here, so every metric adds up the same way.
select l.order_line_id, l.order_id, l.product_id, o.customer_id, o.store_id, o.order_date,
       o.status as order_status, o.channel as sales_channel, s.region as sales_region, l.quantity,
       round(l.quantity * l.unit_price, 2)::decimal(14,2) as gross_amount,
       round(l.quantity * l.unit_price * (1 - l.discount), 2)::decimal(14,2) as net_amount,
       round(l.quantity * l.unit_cost, 2)::decimal(14,2) as cost_amount
from {{ ref('stg_order_lines') }} l
join {{ ref('stg_orders') }} o using (order_id)
join {{ ref('stg_stores') }} s using (store_id)
