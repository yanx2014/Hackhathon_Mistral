"""Compatibility shim; implementation lives in src.forecasting.forecast."""

import sys
from src.forecasting import forecast as _impl

sys.modules[__name__] = _impl
