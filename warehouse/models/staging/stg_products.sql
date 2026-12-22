select product_id::integer as product_id, product_name, category,
       unit_price::decimal(12,2) as unit_price, unit_cost::decimal(12,2) as unit_cost
from {{ source('raw', 'products') }}
