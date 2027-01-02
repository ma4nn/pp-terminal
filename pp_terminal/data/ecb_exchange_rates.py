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

import contextlib
import logging
import os
import time
from datetime import date
from http.client import HTTPException
from pathlib import Path

import lxml.etree as ET  # pylint: disable=c-extension-no-member
import pandas as pd
from pandera.errors import SchemaError, SchemaErrors
from pandera.typing import DataFrame

from pp_terminal.data.http import fetch
from pp_terminal.domain.exchange_rates import REFERENCE_CURRENCY
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import ExchangeRateSchema

log = logging.getLogger(__name__)

_URL = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml'
_MAX_FEED_BYTES = 64 * 1024 * 1024
_CUBE = '{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}Cube'
_RETRY_AFTER_SECONDS = 3600

_failed_update_at: float | None = None  # pylint: disable=invalid-name


def _default_cache_file() -> Path:
    xdg = os.environ.get('XDG_CACHE_HOME')
    return (Path(xdg) if xdg else Path.home() / '.cache') / 'pp-terminal' / 'ecb_exchange_rates.csv'


def parse_exchange_rates(content: bytes) -> DataFrame[ExchangeRateSchema]:
    parser = ET.XMLParser(resolve_entities=False, no_network=True)  # pylint: disable=c-extension-no-member
    try:
        root = ET.fromstring(content, parser)  # pylint: disable=c-extension-no-member
        rates = ExchangeRateSchema.validate(pd.DataFrame([
            {'date': day.get('time'), 'currency': rate.get('currency'), 'rate': rate.get('rate')}
            for day in root.iter(_CUBE) if day.get('time')
            for rate in day.iterchildren(_CUBE)
        ], columns=['date', 'currency', 'rate']).set_index(['date', 'currency']))
    except (ET.XMLSyntaxError, SchemaError, SchemaErrors) as e:  # pylint: disable=c-extension-no-member
        raise ValueError('no valid exchange rates in the response') from e
    if rates.empty:
        raise ValueError('no valid exchange rates in the response')

    return rates


def _per_currency(rates: pd.DataFrame) -> DataFrame[ExchangeRateSchema]:
    """The rates with a column per currency as a row per day and currency."""
    return ExchangeRateSchema.validate(rates.rename_axis(index='date', columns='currency').stack().dropna().rename('rate').to_frame())


def _read_cache(cache_file: Path) -> pd.DataFrame:
    try:
        rates = pd.read_csv(cache_file, index_col='date', parse_dates=['date'], dtype='float64')
        _per_currency(rates)
    except (OSError, ValueError, TypeError, SchemaError, SchemaErrors):
        return pd.DataFrame()
    return rates if rates.index.is_unique else pd.DataFrame()


def _write_cache(rates: pd.DataFrame, cache_file: Path) -> None:
    temporary_file = cache_file.with_suffix(f'.{os.getpid()}.tmp')
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        rates.to_csv(temporary_file)
        temporary_file.replace(cache_file)
    except OSError as e:
        log.warning('The exchange rates of the European Central Bank could not be cached: %s', e)
        with contextlib.suppress(OSError):
            temporary_file.unlink(missing_ok=True)


def _is_of_today(cache_file: Path) -> bool:
    return date.fromtimestamp(cache_file.stat().st_mtime) == date.today()


def load_exchange_rates(currencies: set[str], cache_file: Path | None = None) -> DataFrame[ExchangeRateSchema]:
    """The euro reference rates of the European Central Bank, loaded at most once a day and else taken from the cache."""
    global _failed_update_at  # pylint: disable=global-statement
    cache_file = cache_file or _default_cache_file()

    rates = _read_cache(cache_file)
    has_failed_lately = _failed_update_at is not None and time.monotonic() - _failed_update_at < _RETRY_AFTER_SECONDS
    if (rates.empty or not _is_of_today(cache_file)) and not has_failed_lately:
        try:
            log.info('Loading the exchange rates of the European Central Bank from %s', _URL)
            rates = parse_exchange_rates(fetch(_URL, _MAX_FEED_BYTES))['rate'].unstack('currency').sort_index()
            _write_cache(rates, cache_file)
        except (OSError, ValueError, HTTPException) as e:
            _failed_update_at = time.monotonic()
            log.warning('The exchange rates of the European Central Bank could not be updated: %s', e)

    wanted = rates[rates.columns.intersection(sorted(currencies))]
    return _per_currency(wanted) if not wanted.empty else ExchangeRateSchema.empty()


def exchange_rates_of(portfolio: Portfolio, cache_file: Path | None = None) -> DataFrame[ExchangeRateSchema]:
    """The rates to convert the currencies of the portfolio into its base currency, none if there is nothing to convert."""
    currencies = set(pd.concat([
        portfolio.securities_accounts['currency'], portfolio.deposit_accounts['currency'], portfolio.securities['currency'],
        portfolio.securities_account_transactions['currency'], portfolio.deposit_account_transactions['currency'],
    ]).dropna())
    if not currencies - {portfolio.base_currency}:
        return ExchangeRateSchema.empty()

    return load_exchange_rates((currencies | {portfolio.base_currency}) - {REFERENCE_CURRENCY}, cache_file)
