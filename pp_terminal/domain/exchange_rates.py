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
from pandera.typing import DataFrame

from .schemas import ExchangeRateSchema

REFERENCE_CURRENCY = 'EUR'


def conversion_factors(exchange_rates: DataFrame[ExchangeRateSchema], currency: str, source_currencies: pd.Series, dates: datetime | pd.Index) -> pd.Series:
    """Factor of each source currency at its date, like Portfolio Performance with the last rate up to it or else the first one."""
    rates = exchange_rates['rate'].unstack('currency').sort_index().ffill().bfill()
    rates = rates.reindex(rates.index if len(rates) else [pd.Timestamp(0)]).assign(**{REFERENCE_CURRENCY: 1.0})

    days = pd.to_datetime(pd.Series(dates, index=source_currencies.index)).dt.normalize()
    rows = np.clip(rates.index.searchsorted(days.to_numpy(), side='right') - 1, 0, None)
    columns = rates.columns.get_indexer(source_currencies)
    source_rates = np.where(columns >= 0, rates.to_numpy()[rows, columns], np.nan)
    target_rates = rates[currency].to_numpy()[rows] if currency in rates else np.nan

    return pd.Series(target_rates / source_rates, index=source_currencies.index).mask(source_currencies == currency, 1.0)


def to_currency(values: pd.Series, exchange_rates: DataFrame[ExchangeRateSchema], currency: str, date: datetime) -> pd.Series:
    """Converts the values of each `currency` index level; a value without an exchange rate keeps its currency."""
    frame = frame_to_currency(values.rename('value').reset_index(), ['value'], exchange_rates, currency, date)

    return frame.groupby(list(values.index.names), sort=False)['value'].sum().rename(values.name)


def frame_to_currency(frame: pd.DataFrame, columns: list[str], exchange_rates: DataFrame[ExchangeRateSchema], currency: str, date: datetime) -> pd.DataFrame:
    """Converts the money columns of each row by its `currency` column; a row without an exchange rate keeps its currency."""
    factors = conversion_factors(exchange_rates, currency, frame['currency'], date)
    converted = frame.copy()
    converted[columns] = frame[columns].mul(factors.fillna(1.0), axis=0)
    converted['currency'] = frame['currency'].where(factors.isna(), currency)

    return converted
