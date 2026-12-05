"""Construct narrowly scoped Team AgentWatch clients from environment only."""
import os

def _require(*keys):
    missing = [k for k in keys if not os.environ.get(k)]
    if missing:
        raise RuntimeError("Missing environment variables: " + ", ".join(missing))
    return [os.environ[k] for k in keys]

def open_clickhouse():
    host, user, password, database = _require(
        "CLICKHOUSE_HOST", "CLICKHOUSE_USER", "CLICKHOUSE_PASSWORD", "CLICKHOUSE_DATABASE"
    )
    import clickhouse_connect
    return clickhouse_connect.get_client(
        host=host, port=int(os.environ.get("CLICKHOUSE_PORT") or "8443"), username=user,
        password=password, database=database, secure=True, verify=True,
        connect_timeout=8, send_receive_timeout=30, query_retries=0,
    )

def open_langfuse():
    url, public, secret = _require(
        "LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"
    )
    from langfuse import Langfuse
    # Ingestion only: don't instrument the reader or emit traces to the worker project.
    return Langfuse(base_url=url, public_key=public, secret_key=secret,
                    timeout=15, tracing_enabled=False)
