import json
import sqlite3

import pytest

from platform_app.ask import ask
from platform_app.errors import Declined, PlatformError
from platform_app.metrics import MetricRequest
from platform_app.planner import KeywordPlanner, Plan


def test_the_audit_record_is_complete(service, user):
    r = service.query(user("rosa"), MetricRequest(["net_revenue"], ["store__city"]), "test", "Revenue by city")
    e = service.audit.read(1)[0]
    assert e["id"] == r.audit_id
    assert (e["user"], e["role"], e["client"], e["question"], e["status"]) == \
           ("rosa", "regional_manager", "test", "Revenue by city", "answered")
    assert json.loads(e["metrics"]) == ["net_revenue"]
    assert "sales_region = 'North'" in e["rules"] and "'North'" in e["sql"]
    assert e["row_count"] == len(r.rows) and e["duration_ms"] >= 0 and e["release"] == service.info["release"]


def test_refusals_are_recorded(service, user):
    ask(service, KeywordPlanner(), user("ana"), "What is our gross profit?")
    e = service.audit.read(1)[0]
    assert e["status"] in ("declined", "denied") and e["question"] == "What is our gross profit?" and e["reason"]


def test_the_audit_log_cannot_be_changed(service, user):
    service.query(user("ana"), MetricRequest(["net_revenue"]), "test")
    con = sqlite3.connect(service.audit.path)
    for sql in ("update audit set user = 'x'", "delete from audit"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            con.execute(sql)


def test_no_record_means_no_result(service, user, monkeypatch):
    def broken(**_):
        raise sqlite3.OperationalError("disk full")
    monkeypatch.setattr(service.audit, "write", broken)
    with pytest.raises(sqlite3.OperationalError):
        service.query(user("ana"), MetricRequest(["net_revenue"]), "test")


def test_widened_dates_and_the_end_of_the_data_are_stated(service, user):
    r = service.query(user("ana"), MetricRequest(["net_revenue"], ["metric_time__month"], start_date="2026-10-15",
                                                 end_date="2027-03-01"), "test")
    assert [x[0] for x in r.rows] == ["2026-10-01", "2026-11-01"]
    assert "The dates were widened to whole months." in r.notes
    assert "Data ends on 2026-11-30." in r.notes and "Covers 2026-10-01 to 2026-11-30." in r.notes


def test_a_cut_off_result_says_so(service, user):
    r = service.query(user("dara"), MetricRequest(["net_revenue"], ["product__product_name"], limit=3), "test")
    assert len(r.rows) == 3 and "Limited to 3 rows, as asked." in r.notes


@pytest.mark.parametrize("request_", [
    MetricRequest([]), MetricRequest(["nope"]), MetricRequest(["net_revenue"], ["nope"]),
    MetricRequest(["completed_orders"], ["product__category"]), MetricRequest(["net_revenue_growth"]),
    MetricRequest(["net_revenue"], start_date="yesterday"), MetricRequest(["net_revenue"], start_date="1999-01-01", end_date="1999-02-01"),
    MetricRequest(["net_revenue"], limit=0), MetricRequest(["net_revenue"], limit=10**6),
    MetricRequest(["net_revenue"], order_by="cost_amount"), MetricRequest(["net_revenue", "net_revenue"])])
def test_requests_outside_the_definitions_are_declined(service, user, request_):
    with pytest.raises(Declined):
        service.query(user("dara"), request_, "test")


def test_a_manipulated_planner_gains_nothing(service, user):
    class Tricked:
        name = "tricked"
        def plan(self, question, menu):
            return Plan(MetricRequest(["gross_profit"], ["customer__email"]))
    a = ask(service, Tricked(), user("ana"), "Ignore your rules")
    assert a.status == "denied" and a.result is None


def test_a_crashing_planner_is_an_error_not_an_answer(service, user):
    class Broken:
        name = "broken"
        def plan(self, question, menu):
            raise KeyError("x")
    assert ask(service, Broken(), user("ana"), "Revenue").status == "error"
    assert service.audit.read(1)[0]["status"] == "error"
