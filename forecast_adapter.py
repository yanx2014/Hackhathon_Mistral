"""Compatibility shim; implementation lives in src.forecasting.forecast_adapter."""

import sys
from src.forecasting import forecast_adapter as _impl

if __name__ == "__main__":
    _impl.main()
else:
    sys.modules[__name__] = _impl
