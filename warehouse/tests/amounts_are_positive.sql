select * from {{ ref('fct_order_lines') }} where net_amount < 0 or cost_amount < 0 or quantity <= 0 or net_amount > gross_amount
