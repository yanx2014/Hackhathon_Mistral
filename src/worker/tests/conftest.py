"""Keep the offline suite independent of the developer's analytics account."""
import pytest


@pytest.fixture(autouse=True)
def isolate_analytics(request, monkeypatch):
    if request.node.name != "test_real_clickhouse_turn":
        monkeypatch.setenv("CLICKHOUSE_HOST", "")
