import pytest

from platform_app.errors import Declined, Denied, PlatformError
from platform_app.metrics import Filter, MetricRequest
from platform_app.policy import Policy, User
from platform_app.test_set import raw_connection, same

LINE, ORDER = "from l where status='completed'", "from o where status='completed'"
# Every metric, written by hand against the raw files. {r} is the region rule.
BY_HAND = {
    "net_revenue": f"select sum(net) {LINE} {{r}}",
    "gross_revenue": f"select sum(gross) {LINE} {{r}}",
    "gross_profit": f"select sum(net - cost) {LINE} {{r}}",
    "gross_margin": f"select sum(net - cost) / sum(net) {LINE} {{r}}",
    "units_sold": f"select sum(qty) {LINE} {{r}}",
    "completed_orders": f"select count(*) {ORDER} {{r}}",
    "active_customers": f"select count(distinct customer_id) {ORDER} {{r}}",
    "average_order_value": f"select sum(net) / count(distinct order_id) {LINE} {{r}}",
    "return_rate": "select count(*) filter (status='returned') / count(*) from o where status <> 'cancelled' {r}",
    "cancellation_rate": "select count(*) filter (status='cancelled') / count(*) from o where true {r}",
    "new_customers": "select count(*) from customers where true {home}",
    "net_revenue_growth": "with m as (select date_trunc('month', d) k, sum(net) v from l where status='completed' {r} "
                          "group by 1) select strftime(k,'%Y-%m-%d'), v / lag(v) over (order by k) - 1 from m",
}
COST_METRICS = {"gross_profit", "gross_margin"}


@pytest.mark.parametrize("name", ["ana", "farid", "rosa", "sven", "dara"])
@pytest.mark.parametrize("metric", BY_HAND)
def test_every_metric_for_every_role_matches_hand_written_sql(service, user, name, metric):
    u = user(name)
    group = ["metric_time__month"] if metric == "net_revenue_growth" else []
    if name == "ana" and metric in COST_METRICS:
        with pytest.raises(Denied):
            service.query(u, MetricRequest([metric], group), "test")
        return
    region = u.attributes.get("region")
    sql = BY_HAND[metric].format(r=f"and region = '{region}'" if region else "",
                                 home=f"and home_region = '{region}'" if region else "")
    got = service.query(u, MetricRequest([metric], group), "test")
    assert same(got.rows, raw_connection().execute(sql).fetchall(), ordered=False)
    assert (f"Covers only the {region} region." in got.notes) == bool(region)


def test_all_twelve_metrics_are_covered(service):
    assert set(service._release()[2].definitions) == set(BY_HAND) and len(BY_HAND) == 12


@pytest.mark.parametrize("name", ["ana", "farid", "rosa", "sven", "dara"])
def test_every_offered_breakdown_runs_and_stays_in_region(service, user, name):
    u = user(name)
    for metric, d in service.metrics_for(u).items():
        for g in d["group_by"]:
            need = d["requires_group_by"]
            r = service.query(u, MetricRequest([metric], [g] if need in (None, g) else [need, g]), "test")
            if g == "store__region" and u.attributes:
                assert {row[r.columns.index(g)] for row in r.rows} == {u.attributes["region"]}


@pytest.mark.parametrize("name, dimension", [("ana", "customer__customer_name"), ("ana", "customer__email"),
                                             ("farid", "customer__customer_name"), ("rosa", "customer__email")])
def test_a_restricted_column_cannot_be_grouped_or_filtered(service, user, name, dimension):
    for r in (MetricRequest(["net_revenue"], [dimension]),
              MetricRequest(["net_revenue"], filters=[Filter(dimension, ["x"])])):
        with pytest.raises(Denied):
            service.query(user(name), r, "test")


def test_building_block_metrics_are_not_offered(service, user):
    with pytest.raises(Declined):
        service.query(user("dara"), MetricRequest(["product_cost"]), "test")


T = '"warehouse"."main_marts"'
@pytest.mark.parametrize("sql", [
    f"select cost_amount from {T}.fct_order_lines",
    f"select a.cost_amount from {T}.fct_order_lines a",
    f"select x from (select sum(cost_amount) x from {T}.fct_order_lines) q",
    f"with c as (select cost_amount x from {T}.fct_order_lines) select x from c",
    f"select net_amount from {T}.fct_order_lines order by cost_amount",
    f"select net_amount from {T}.fct_order_lines where order_id in (select order_id from {T}.fct_order_lines where cost_amount > 5)",
    f"select net_amount from {T}.fct_order_lines a where exists (select 1 from {T}.dim_customers c where c.customer_id = a.customer_id and c.email = 'x')",
    f"select * from {T}.fct_order_lines",
    f"select a from {T}.fct_order_lines a",
    f"select net_amount from {T}.fct_order_lines, {T}.dim_products",
    'select email from "warehouse"."raw"."customers"',
    'select email from "warehouse"."main_staging"."stg_customers"',
    "select segment from dim_customers",
    f"select 1 from {T}.not_a_table",
    "select table_name from information_schema.tables",
    "select x from read_csv('/etc/passwd') t(x)",
    "select content from read_text('/etc/passwd')",
    f"select net_amount from {T}.fct_order_lines union all select unit_cost from {T}.dim_products",
    f"select segment from {T}.dim_customers; select 1",
    "attach '/tmp/x.db'",
    f"delete from {T}.dim_customers",
    f"create table x as select segment from {T}.dim_customers",
])
def test_the_rewriter_refuses_anything_outside_the_rules(service, user, sql):
    with pytest.raises(PlatformError):
        service.policy.rewrite(sql, user("ana"))


def test_an_unknown_role_or_missing_region_gets_nothing(service):
    sql = f"select region from {T}.dim_stores"
    for u in (User("x", "no_such_role"), User("x", "regional_manager", {})):
        with pytest.raises(Denied):
            service.policy.rewrite(sql, u)


def test_a_table_left_out_of_the_rules_is_not_accessible(service, user):
    text = Policy().roles
    p = Policy()
    p.roles = {**text, "analyst": {"columns": {k: v for k, v in text["analyst"]["columns"].items() if k != "dim_stores"}}}
    with pytest.raises(Denied):
        p.rewrite(f"select region from {T}.dim_stores", user("ana"))


@pytest.mark.parametrize("value", ["x') or 1=1 --", "{{ 7*7 }}", "{% raw %}", "O'Brien", "gdpvalue0x", "'; drop table x; --"])
def test_filter_values_are_only_ever_values(service, user, value):
    r = service.query(user("dara"), MetricRequest(["completed_orders"], filters=[Filter("customer__customer_name", [value])]), "test")
    assert r.rows == [[0]]


def test_unknown_filter_value_is_declined_with_the_known_ones(service, user):
    with pytest.raises(Declined, match="Known values: East, North, South, West"):
        service.query(user("ana"), MetricRequest(["net_revenue"], filters=[Filter("store__region", ["Mars"])]), "test")
