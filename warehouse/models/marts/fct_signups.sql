-- One row per customer signup. Separate from dim_customers because its row rule differs:
-- a region counts the signups that live there, not everyone who ever bought there.
select customer_id as signup_id, customer_id, signup_date, home_region from {{ ref('stg_customers') }}
