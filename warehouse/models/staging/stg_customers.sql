select customer_id::integer as customer_id, trim(full_name) as full_name, lower(trim(email)) as email,
       segment, home_region, signup_date::date as signup_date
from {{ source('raw', 'customers') }}
