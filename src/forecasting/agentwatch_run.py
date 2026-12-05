"""Small command-line entrypoint for the AgentWatch Part A handoff."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

from .agentwatch_connections import open_clickhouse, open_langfuse
from .forecast import ForecastNotReady, backtest, forecast_next_minutes
from .ingest import sync_observations

def utc_now():
    return datetime.now(timezone.utc)

def iso(t):
    return t.isoformat().replace("+00:00", "Z")

def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="YES/NO provider connectivity, no writes")
    sync = sub.add_parser("sync", help="read Langfuse and add normalized snapshots to ClickHouse")
    sync.add_argument("--from-utc", required=True)
    sync.add_argument("--to-utc", required=True)
    sync.add_argument("--page-size", type=int, default=1000)
    forecast = sub.add_parser("forecast", help="generate a forecast and persist in ClickHouse")
    forecast.add_argument("--cutoff-utc")
    forecast.add_argument("--lookback-minutes", type=int, default=60)
    forecast.add_argument("--min-observed-minutes", type=int, default=20)
    forecast.add_argument("--complete-through-utc")
    score = sub.add_parser("backtest", help="score a saved forecast after its horizon ends")
    score.add_argument("forecast_file", type=Path)
    score.add_argument("--as-of-utc")
    score.add_argument("--complete-through-utc")
    a = cli.parse_args(argv)
    db = os.getenv("CLICKHOUSE_DATABASE")

    def error(e):
        msg = str(e)
        if isinstance(e, RuntimeError) and msg.startswith("Missing environment variables: "):
            return {"status": "blocked", "missing": msg.partition(": ")[2].split(", ")}
        info = {"status": "failed", "error_type": type(e).__name__}
        status = getattr(e, "status_code", None)
        if type(status) is int:
            info["http_status"] = status
        return info

    try:
        if a.action == "check":
            out = {}
            for name in ("clickhouse", "langfuse"):
                try:
                    if name == "clickhouse":
                        if open_clickhouse().query("SELECT 1").result_rows[0][0] != 1:
                            raise RuntimeError("Unexpected ClickHouse response")
                    else:
                        open_langfuse().api.observations.get_many(limit=1, fields="core")
                    out[name] = {"status": "connected"}
                except Exception as e:
                    out[name] = error(e)
            print(json.dumps(out))
            return int(any(x["status"] != "connected" for x in out.values()))
        ch = open_clickhouse()
        if a.action == "sync":
            out = sync_observations(open_langfuse(), ch, from_utc=a.from_utc, to_utc=a.to_utc,
                                    database=db, page_size=a.page_size)
        elif a.action == "forecast":
            # Round UP to the next minute. Do not claim a prospective run if it finishes late.
            cutoff = a.cutoff_utc or iso(utc_now().replace(second=0, microsecond=0) + timedelta(minutes=1))
            out = forecast_next_minutes(ch, cutoff_utc=cutoff, database=db,
                                        lookback_minutes=a.lookback_minutes,
                                        min_observed_minutes=a.min_observed_minutes,
                                        complete_through_utc=a.complete_through_utc)
        else:
            data = json.loads(a.forecast_file.read_text())
            out = backtest(ch, data, as_of_utc=a.as_of_utc or iso(utc_now()), database=db,
                           complete_through_utc=a.complete_through_utc)
        print(json.dumps(out, allow_nan=False))
        return 0
    except ForecastNotReady as e:
        print(json.dumps(e.as_dict()), file=sys.stderr)
        return 2
    except Exception as e:
        # Never emit provider connection strings, headers or arbitrary exception bodies.
        print(json.dumps(error(e)), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
