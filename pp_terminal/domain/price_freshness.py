"""
    Copyright (C) 2025 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de> and contributors

    This file is part of pp-terminal.

    pp-terminal is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    pp-terminal is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with pp-terminal. If not, see <http://www.gnu.org/licenses/>.
"""

from datetime import datetime

import numpy as np
import pandas as pd

from pp_terminal.domain.schemas import PriceFreshness

_CURRENT_TRADING_DAYS = 1
_RECENT_TRADING_DAYS = 5


def price_freshness(price_dates: pd.Series, as_of: datetime) -> pd.Series:
    """Trading days passed since the price date, without public holidays: a price of Friday is still current on Monday."""
    has_date = price_dates.notna()
    trading_days = pd.Series(np.inf, index=price_dates.index)
    trading_days[has_date] = np.busday_count(price_dates[has_date].to_numpy(dtype='datetime64[D]'), np.datetime64(as_of.date(), 'D'))

    freshness = pd.Series(PriceFreshness.OUTDATED, index=price_dates.index, dtype=object)
    freshness[trading_days <= _RECENT_TRADING_DAYS] = PriceFreshness.RECENT
    freshness[trading_days <= _CURRENT_TRADING_DAYS] = PriceFreshness.CURRENT
    return freshness
