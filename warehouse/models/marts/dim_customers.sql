-- Names repeat, so the customer number is part of the name. Otherwise two people would be added together.
select customer_id, full_name || ' (#' || customer_id || ')' as customer_name, email, segment, home_region, signup_date from {{ ref('stg_customers') }}
