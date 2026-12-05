"""Compatibility shim; implementation lives in src.forecasting.agentwatch_run."""

import sys
from src.forecasting import agentwatch_run as _impl

if __name__ == "__main__":
    raise SystemExit(_impl.main())
else:
    sys.modules[__name__] = _impl
