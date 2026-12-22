-- No order line may be lost or duplicated between staging and the fact table.
select a.n, b.n from (select count(*) n from {{ ref('stg_order_lines') }}) a,
                     (select count(*) n from {{ ref('fct_order_lines') }}) b where a.n <> b.n
