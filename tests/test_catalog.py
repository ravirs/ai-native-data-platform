import pytest

from platform_app.catalog import Catalog, template_writer
from platform_app.errors import Declined, Denied


def test_search_shows_only_what_the_person_may_use(service, user):
    c = Catalog(service)
    assert c.search(user("ana"), "net revenue")[0]["name"] == "net_revenue"
    names = {e["name"] for e in c.entries(user("ana"))}
    assert not names & {"gross_profit", "fct_order_lines.cost_amount", "dim_customers.email"}
    assert "dim_customers.email" in {e["name"] for e in c.entries(user("dara"))}


def test_drafts_stay_drafts_until_a_steward_approves(service, user):
    c, dara = Catalog(service), user("dara")
    assert c.draft(dara, template_writer) > 0
    assert c.draft(dara, template_writer) == 0
    d = next(d for d in c.drafts(dara) if d["object"] == "fct_orders.order_id")
    find = lambda u: next(e for e in c.entries(user(u)) if e["name"] == "fct_orders.order_id")["description"]
    assert find("ana") == ""
    with pytest.raises(Denied):
        c.decide(user("ana"), d["id"], True)
    c.decide(dara, d["id"], True, "Number of the order.")
    assert find("ana") == "Number of the order."
    with pytest.raises(Declined):
        c.decide(dara, d["id"], False)
