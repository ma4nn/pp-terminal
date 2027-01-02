"""
    Copyright (C) 2025 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de> and contributors

    This file is part of pp-terminal.

    pp-terminal is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    pp-terminal is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with pp-terminal. If not, see <http://www.gnu.org/licenses/>.
"""

from datetime import datetime

import pandas as pd
import pytest

from pp_terminal.domain.exchange_rates import conversion_factors, frame_to_currency, to_currency
from pp_terminal.domain.schemas import ExchangeRateSchema


def _exchange_rates() -> pd.DataFrame:
    """A euro buys 1.25 USD and 0.80 GBP on Friday, 2.00 USD on Monday."""
    return ExchangeRateSchema.validate(pd.DataFrame([
        [datetime(2024, 1, 5), 'USD', 1.25],
        [datetime(2024, 1, 5), 'GBP', 0.8],
        [datetime(2024, 1, 8), 'USD', 2.0],
    ], columns=['date', 'currency', 'rate']).set_index(['date', 'currency']))


def _balances(rows: list[tuple[str, str, float]]) -> pd.Series:
    index = pd.MultiIndex.from_tuples([(account, currency) for account, currency, _ in rows], names=['accountId', 'currency'])
    return pd.Series([amount for _, _, amount in rows], index=index, name='balance')


@pytest.mark.parametrize('date, expected', [
    (datetime(2024, 1, 5), 80.0),
    (datetime(2024, 1, 7), 80.0),  # the weekend takes the rate of Friday
    (datetime(2024, 1, 8, 12, 30), 50.0),
    (datetime(2024, 3, 1), 50.0),
    (datetime(2023, 12, 1), 80.0),  # like Portfolio Performance, the first rate also counts before
])
def test_values_are_converted_with_the_last_rate_up_to_the_date(date: datetime, expected: float) -> None:
    converted = to_currency(_balances([('dollar', 'USD', 100.0)]), _exchange_rates(), 'EUR', date)

    assert converted.to_dict() == {('dollar', 'EUR'): pytest.approx(expected)}


def test_currencies_are_converted_via_the_euro() -> None:
    converted = to_currency(_balances([('dollar', 'USD', 100.0), ('euro', 'EUR', 100.0)]), _exchange_rates(), 'GBP', datetime(2024, 1, 5))

    assert converted.to_dict() == {('dollar', 'GBP'): pytest.approx(64.0), ('euro', 'GBP'): pytest.approx(80.0)}


def test_an_account_with_several_currencies_is_added_up() -> None:
    converted = to_currency(_balances([('mixed', 'USD', 100.0), ('mixed', 'EUR', 20.0)]), _exchange_rates(), 'EUR', datetime(2024, 1, 5))

    assert converted.to_dict() == {('mixed', 'EUR'): pytest.approx(100.0)}
    assert converted.name == 'balance'


@pytest.mark.parametrize('exchange_rates', [_exchange_rates(), ExchangeRateSchema.empty()])
def test_values_without_a_rate_keep_their_currency(exchange_rates: pd.DataFrame) -> None:
    converted = to_currency(_balances([('franc', 'CHF', 100.0), ('euro', 'EUR', 100.0)]), exchange_rates, 'EUR', datetime(2024, 1, 5))

    assert converted.to_dict() == {('franc', 'CHF'): 100.0, ('euro', 'EUR'): 100.0}


def test_nothing_is_converted_into_a_currency_without_a_rate() -> None:
    converted = to_currency(_balances([('dollar', 'USD', 100.0)]), _exchange_rates(), 'CHF', datetime(2024, 1, 5))

    assert converted.to_dict() == {('dollar', 'USD'): 100.0}


def test_a_rate_published_later_than_another_does_not_hide_it() -> None:
    converted = to_currency(_balances([('pound', 'GBP', 100.0)]), _exchange_rates(), 'EUR', datetime(2024, 1, 8))

    assert converted.to_dict() == {('pound', 'EUR'): pytest.approx(125.0)}


def test_the_money_columns_of_a_frame_are_converted_by_its_currency_column() -> None:
    frame = pd.DataFrame({'currency': ['USD', 'EUR', 'CHF'], 'grossProceeds': [100.0, 100.0, 100.0], 'shares': [1.0, 2.0, 3.0]})

    converted = frame_to_currency(frame, ['grossProceeds'], _exchange_rates(), 'EUR', datetime(2024, 1, 5))

    assert converted['grossProceeds'].tolist() == pytest.approx([80.0, 100.0, 100.0])
    assert converted['currency'].tolist() == ['EUR', 'EUR', 'CHF']
    assert converted['shares'].tolist() == [1.0, 2.0, 3.0]
    assert frame['currency'].tolist() == ['USD', 'EUR', 'CHF']


def test_the_same_currency_needs_no_exchange_rate() -> None:
    factors = conversion_factors(ExchangeRateSchema.empty(), 'USD', pd.Series(['USD', 'GBP']), datetime(2024, 1, 2))

    assert factors.fillna(0).tolist() == [1.0, 0.0]
