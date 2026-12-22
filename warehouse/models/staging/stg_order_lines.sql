select order_line_id::integer as order_line_id, order_id::integer as order_id, product_id::integer as product_id,
       quantity::integer as quantity, unit_price::decimal(12,2) as unit_price,
       unit_cost::decimal(12,2) as unit_cost, discount::decimal(4,2) as discount
from {{ source('raw', 'order_lines') }}
