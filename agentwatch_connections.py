"""Compatibility shim; implementation lives in src.forecasting.agentwatch_connections."""

import sys
from src.forecasting import agentwatch_connections as _impl

sys.modules[__name__] = _impl
