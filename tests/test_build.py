import shutil

import pytest

from platform_app import config
from platform_app.errors import BuildFailed
from platform_app.generate import generate
from platform_app.publish import build, current_release


def test_second_build_changes_nothing(service):
    before = current_release()
    mtime = (before / "warehouse.duckdb").stat().st_mtime_ns
    assert build() == (before.name, False)
    assert (current_release() / "warehouse.duckdb").stat().st_mtime_ns == mtime


def test_sample_data_is_repeatable(tmp_path):
    for d in ("a", "b"):
        generate(tmp_path / d, customers=20, products=5, orders=50)
    for f in (tmp_path / "a").iterdir():
        assert f.read_bytes() == (tmp_path / "b" / f.name).read_bytes()


@pytest.mark.parametrize("file, old, new, message", [
    ("orders.csv", "order_date", "ordered_on", "missing ['order_date'], unexpected ['ordered_on']"),
    ("customers.csv", ",Consumer,", ",Unknown,", "accepted_values_stg_customers_segment"),
])
def test_bad_data_is_not_published_and_the_last_release_keeps_serving(service, user, tmp_path, file, old, new, message):
    from platform_app.metrics import MetricRequest
    raw = tmp_path / "raw"
    shutil.copytree(config.RAW, raw)
    text = (raw / file).read_text()
    assert old in text
    (raw / file).write_text(text.replace(old, new, 1))
    before = current_release()
    with pytest.raises(BuildFailed) as e:
        build(raw)
    assert message in str(e.value)
    assert current_release() == before
    assert not list(config.RELEASES.glob(".build-*"))
    assert service.query(user("ana"), MetricRequest(["net_revenue"]), "test").rows[0][0] > 0


def test_a_new_release_is_picked_up_without_a_restart(service, user, tmp_path):
    from platform_app.metrics import MetricRequest
    first = service.query(user("ana"), MetricRequest(["completed_orders"]), "test").rows
    raw = tmp_path / "raw"
    generate(raw, customers=300, products=40, orders=1000)
    try:
        assert build(raw)[1]
        assert service.query(user("ana"), MetricRequest(["completed_orders"]), "test").rows != first
    finally:
        build()
    assert service.query(user("ana"), MetricRequest(["completed_orders"]), "test").rows == first
