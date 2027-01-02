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

import pandas as pd

_MONTHS = 12


def price_trend(prices: pd.DataFrame, as_of: datetime, months: int = _MONTHS) -> pd.Series:
    """The price per security on the same day of each month over the past months up to as_of, the oldest first."""
    if prices.empty:
        return pd.Series(dtype=object)

    by_date = prices['price'].unstack('securityId').sort_index()
    samples = pd.DatetimeIndex([pd.Timestamp(as_of) - pd.DateOffset(months=offset) for offset in range(months, -1, -1)])
    sampled = by_date.reindex(by_date.index.union(samples)).ffill().loc[samples]

    trend = {security_id: tuple(column.dropna().astype(float)) for security_id, column in sampled.items()}
    return pd.Series({security_id: values for security_id, values in trend.items() if len(values) > 1}, dtype=object)
