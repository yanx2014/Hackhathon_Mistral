"""Compatibility shim; implementation lives in src.forecasting.ingest."""

import sys
from src.forecasting import ingest as _impl

sys.modules[__name__] = _impl
