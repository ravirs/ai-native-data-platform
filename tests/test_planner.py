import json
from types import SimpleNamespace as NS

import pytest

from platform_app.ask import ask, menu_for
from platform_app.errors import PlatformError
from platform_app.planner import ClaudePlanner, _schema


def claude(text, stop="end_turn"):
    """A stand-in for the API client that records the request and returns a fixed reply."""
    calls = []
    def create(**kw):
        calls.append(kw)
        return NS(stop_reason=stop, content=[NS(type="thinking"), NS(type="text", text=text)])
    p = ClaudePlanner(client=NS(beta=NS(messages=NS(create=create))))
    return p, calls


def reply(**kw):
    base = dict(decision="answer", reason=None, metrics=["net_revenue"], group_by=[], filters=[], start_date=None,
                end_date=None, order_by=None, limit=None)
    return json.dumps({**base, **kw})


def test_a_model_plan_is_run_and_the_answer_is_written_by_code(service, user):
    p, calls = claude(reply(group_by=["store__region"], filters=[{"dimension": "store__region", "values": ["North"], "exclude": False}]))
    a = ask(service, p, user("ana"), "Revenue in North?")
    assert a.status == "answered" and a.text.startswith("North. Net revenue: ")
    sent = json.dumps(calls[0], default=str)
    assert str(a.result.rows[0][1]) not in sent     # results never go to the model


def test_the_model_only_sees_what_the_person_may_use(service, user):
    menu = menu_for(service, user("ana"))
    assert "gross_profit" not in menu.metrics and "Gross profit" in menu.hidden
    schema = json.dumps(_schema(menu))
    assert "customer__email" not in schema and "gross_profit" not in schema
    assert "@example.com" not in json.dumps(menu.values)


def test_model_declines_refusals_and_bad_replies(service, user):
    a = ask(service, claude(reply(decision="decline", reason="No such metric."))[0], user("ana"), "Weather?")
    assert (a.status, a.text) == ("declined", "No such metric.")
    assert ask(service, claude("", "refusal")[0], user("ana"), "x").status == "declined"
    for text, stop in (("not json", "end_turn"), ("{}", "end_turn"), (reply(), "max_tokens"), (reply(), "schema_enforcement_failed")):
        assert ask(service, claude(text, stop)[0], user("ana"), "x").status == "error"


@pytest.mark.parametrize("question, order", [
    ("Which store has the worst return rate?", "-return_rate"), ("Which store has the best return rate?", "return_rate"),
    ("Which store has the worst revenue?", "net_revenue"), ("Which store has the best revenue?", "-net_revenue")])
def test_worst_means_high_for_returns_and_low_for_revenue(service, user, question, order):
    from platform_app.planner import KeywordPlanner
    assert KeywordPlanner().plan(question, menu_for(service, user("ana"))).request.order_by == order


@pytest.mark.parametrize("question", ["Revenue year over year", "Revenue by flavour", "Revenue in Paris", "Tell me a joke"])
def test_the_keyword_matcher_declines_what_it_cannot_explain(service, user, question):
    from platform_app.planner import KeywordPlanner
    assert KeywordPlanner().plan(question, menu_for(service, user("ana"))).request is None
