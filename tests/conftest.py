import os
import tempfile
from pathlib import Path

# Tests build their own small release, so they never touch the data folder in use.
_tmp = Path(tempfile.mkdtemp(prefix="gdp-test-"))
os.environ["GDP_DATA"] = str(_tmp)
os.environ["GDP_PLANNER"] = "keyword"
os.environ["DBT_SEND_ANONYMOUS_USAGE_STATS"] = "false"

import pytest  # noqa: E402

from platform_app import config, identity  # noqa: E402
from platform_app.generate import generate  # noqa: E402
from platform_app.publish import build  # noqa: E402
from platform_app.service import QueryService  # noqa: E402


@pytest.fixture(scope="session")
def service():
    generate(config.RAW, customers=300, products=40, orders=3000)
    build()
    return QueryService()


@pytest.fixture(scope="session")
def tokens(service):
    return identity.issue(service.policy)


@pytest.fixture
def user(service):
    return service.policy.user
