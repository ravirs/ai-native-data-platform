select store_id::integer as store_id, store_name, city, region from {{ source('raw', 'stores') }}
