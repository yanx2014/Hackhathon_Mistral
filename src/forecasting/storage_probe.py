"""Initialize AgentWatch forecast storage and optionally probe isolated read/write."""
from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timezone
from uuid import uuid4

from .agentwatch_connections import open_clickhouse
from .forecast import FORECAST_COLUMNS, FORECAST_SCHEMA, _create_forecast_table, _table, ensure_forecast_table

DATABASE = "agentwatch"


def _grant(ch, permission, table):
    """Report the canonical grant without exercising INSERT on the live table."""
    try:
        rows = ch.query(f"CHECK GRANT {permission} ON {table}").result_rows
        if rows in ([(1,)], [(0,)]):
            return "granted" if rows[0][0] else "not_granted"
    except Exception:
        pass
    return "unverified"


def check_storage(ch, *, probe: bool) -> dict:
    canonical = _table(DATABASE)
    result = {"table": f"{DATABASE}.agentwatch_forecasts", "checks": {}}
    checks = result["checks"]
    stage = "init"
    try:
        ensure_forecast_table(ch, database=DATABASE)
        checks["init"] = "ok"
        stage = "schema"
        schema = tuple(tuple(row[:2]) for row in ch.query(f"DESCRIBE TABLE {canonical}").result_rows)
        if schema != FORECAST_SCHEMA:
            checks[stage] = "mismatch"
            result.update(status="failed", stage=stage)
            return result
        checks["schema"] = "ok"
    except Exception as exc:
        result.update(status="failed", error_type=type(exc).__name__, stage=stage)
        return result

    if not probe:
        return {**result, "status": "ok"}

    checks["canonical_grants"] = {priv: _grant(ch, priv.upper(), canonical)
                                  for priv in ("insert", "select")}
    probe_id = uuid4().hex
    table = f"`{DATABASE}`.aw_forecast_probe_{probe_id}"
    row_id = f"SYNTHETIC_PROBE_{probe_id}"
    payload = json.dumps({"label": "SYNTHETIC PERMISSIONS PROBE", "source": "fixture",
                          "forecast_id": row_id}, sort_keys=True)
    t = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    result["probe_table"] = f"{DATABASE}.aw_forecast_probe_{probe_id}"
    created = False
    stage = "probe_create"
    try:
        # No IF NOT EXISTS: we never insert into or drop a pre-existing table.
        _create_forecast_table(ch, table, idempotent=False)
        created = True
        checks[stage] = "ok"
        stage = "probe_insert"
        ch.insert(table, [[row_id, t, t, "permission-probe-no-inference", "not-a-model", "fixture", payload]],
                  column_names=FORECAST_COLUMNS)
        checks[stage] = "ok"
        stage = "probe_select"
        rows = ch.query(f"SELECT forecast_id, source, payload_json FROM {table} "
                        "WHERE forecast_id = {probe_id:String}",
                        parameters={"probe_id": row_id}).result_rows
        if rows != [(row_id, "fixture", payload)]:
            raise RuntimeError("Probe readback did not match")
        checks[stage] = "ok"
        result["status"] = "ok" if all(v == "granted" for v in checks["canonical_grants"].values()) \
            else "canonical_grants_unconfirmed"
    except Exception as exc:
        result.update(status="failed", error_type=type(exc).__name__, stage=stage)
    finally:
        if created:
            try:
                ch.command(f"DROP TABLE {table} SYNC")
                checks["probe_cleanup"] = "ok"
            except Exception:
                checks["probe_cleanup"] = "failed"
                result.setdefault("stage", "probe_cleanup")
                result["status"] = "failed"
        else:
            checks["probe_cleanup"] = "not_attempted"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true", help="write and remove one isolated fixture")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    if os.getenv("CLICKHOUSE_DATABASE") != DATABASE:
        result = {"status": "failed", "stage": "configuration", "required_database": DATABASE}
    else:
        try:
            ch = open_clickhouse()
        except Exception as exc:
            result = {"status": "failed", "stage": "connect", "error_type": type(exc).__name__}
        else:
            try:
                result = check_storage(ch, probe=args.probe)
            finally:
                ch.close()
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
