from unittest.mock import Mock

from src.forecasting import storage_probe
from src.forecasting.forecast import FORECAST_SCHEMA, ensure_forecast_table


def client(*, schema=FORECAST_SCHEMA, grant=1):
    ch = Mock()

    def query(sql, parameters=None):
        if sql.startswith("DESCRIBE"):
            return Mock(result_rows=[(*row, "", "") for row in schema])
        if sql.startswith("CHECK GRANT"):
            return Mock(result_rows=[(grant,)])
        table, data = ch.insert.call_args.args
        assert f"FROM {table} " in sql
        row = data[0]
        assert parameters == {"probe_id": row[0]}
        return Mock(result_rows=[(row[0], row[5], row[6])])

    ch.query.side_effect = query
    return ch


def test_init_is_idempotent_and_does_not_insert():
    ch = client()
    assert storage_probe.check_storage(ch, probe=False)["status"] == "ok"
    ensure_forecast_table(ch, database="agentwatch")
    assert ch.command.call_count == 2
    for call in ch.command.call_args_list:
        assert call.args[0].startswith("CREATE TABLE IF NOT EXISTS `agentwatch`.agentwatch_forecasts")
    ch.insert.assert_not_called()


def test_probe_writes_only_to_its_own_table_and_cleans_up():
    ch = client()
    r = storage_probe.check_storage(ch, probe=True)
    assert r["status"] == "ok"
    assert r["checks"]["probe_select"] == r["checks"]["probe_cleanup"] == "ok"
    inserted = ch.insert.call_args.args
    assert inserted[0].startswith("`agentwatch`.aw_forecast_probe_")
    assert inserted[1][0][5] == "fixture"
    assert "SYNTHETIC PERMISSIONS PROBE" in inserted[1][0][6]
    assert ch.command.call_args.args[0] == f"DROP TABLE {inserted[0]} SYNC"


def test_rejects_drift_without_mutation_or_probe():
    ch = client(schema=FORECAST_SCHEMA[:-1])
    r = storage_probe.check_storage(ch, probe=True)
    assert r["checks"]["schema"] == "mismatch"
    assert r["stage"] == "schema"
    ch.command.assert_called_once()  # CREATE IF NOT EXISTS, not ALTER.
    ch.insert.assert_not_called()


def test_probe_does_not_drop_unconfirmed_create():
    ch = client()
    ch.command.side_effect = [None, RuntimeError("unconfirmed create")]
    r = storage_probe.check_storage(ch, probe=True)
    assert r["stage"] == "probe_create"
    assert r["checks"]["probe_cleanup"] == "not_attempted"
    assert ch.command.call_count == 2
    ch.insert.assert_not_called()


def test_probe_not_a_substitute_for_canonical_grant():
    ch = client(grant=0)
    r = storage_probe.check_storage(ch, probe=True)
    assert r["checks"]["probe_select"] == "ok"
    assert r["checks"]["canonical_grants"]["insert"] == "not_granted"
    assert r["status"] == "canonical_grants_unconfirmed"
