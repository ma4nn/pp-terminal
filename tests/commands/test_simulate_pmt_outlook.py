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
import pytest

from pp_terminal.commands.simulate_pmt import WithdrawalBase, prepare_pmt_result, withdrawal_base
from pp_terminal.commands.simulate_pmt_outlook import prepare_pmt_outlook_per_year, prepare_pmt_outlook_result
from pp_terminal.domain.amortization import MarketAssumption, TaxAssumption
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import AccountType, TransactionType
from pp_terminal.utils.config import empty_config

from tests.commands.test_simulate_pmt import _savings_plan_portfolio
from tests.helpers import held_lots

_DATE = datetime(2025, 1, 1)
_END_DATE = datetime(2055, 1, 1)
_YEARS = (_END_DATE - _DATE).days / 365.25
_BASE = WithdrawalBase(start_capital=100000.0, lots=held_lots((100000.0, 40000.0)))
_TAX = TaxAssumption(rate=26.375, allowance=1000.0, lots=_BASE.lots)
_MARKET = MarketAssumption(expected_return=4.0, volatility=17.0)


def test_outlook_compares_one_row_per_assumed_return() -> None:
    result = prepare_pmt_outlook_result(_BASE, _YEARS, [2.0, 6.0], _MARKET, _TAX, paths=2000, minimum_net=3000.0)

    assert list(result['assumedReturn']) == [2.0, 6.0]
    low, high = result.iloc[0], result.iloc[1]
    assert high['netFirstYear'] > low['netFirstYear']  # a higher assumed return front-loads the withdrawals
    assert high['netFinalYearP10'] < low['netFinalYearP10']  # ... at the expense of the late years in bad markets
    assert high['shortfallRate'] > low['shortfallRate']
    assert (result['netP10'] < result['netMedian']).all()
    assert (result['netMedian'] < result['netP90']).all()
    assert (result['worstNetChangeP10'] < 0).all()


def test_outlook_omits_the_shortfall_rate_without_a_minimum() -> None:
    result = prepare_pmt_outlook_result(_BASE, _YEARS, [4.0], _MARKET, _TAX, paths=100)

    assert 'shortfallRate' not in result.columns


def test_outlook_per_year_lists_calendar_years_until_the_end_date() -> None:
    result = prepare_pmt_outlook_per_year(_BASE, _DATE, _YEARS, 4.0, _MARKET, _TAX, paths=500, minimum_net=3000.0)

    assert list(result['year']) == list(range(2025, 2055))
    assert result.iloc[0]['capitalP10'] == pytest.approx(100000.0)
    assert result.iloc[-1]['grossRate'] == pytest.approx(100.0)
    assert result.iloc[0]['shortfallRate'] == 0.0


def test_first_year_of_the_outlook_matches_simulate_pmt() -> None:
    accounts = pd.DataFrame([
        ['Cash Account', AccountType.DEPOSIT.value, None, False, 'EUR'],
    ], columns=['name', 'type', 'referenceAccount', 'isRetired', 'currency'], index=['dep-1'])
    accounts.index.name = 'accountId'
    transactions = pd.DataFrame([
        [datetime(2020, 1, 1), 'dep-1', None, TransactionType.DEPOSIT.value, 100000.0, 0.0, AccountType.DEPOSIT.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'accountId', 'securityId', 'type', 'amount', 'shares', 'accountType', 'currency', 'taxes', 'fees'])
    portfolio = Portfolio(accounts=accounts, transactions=transactions.set_index(['date', 'accountId', 'securityId']))

    pmt = prepare_pmt_result(portfolio, empty_config(), _DATE, 26.375, [4.0], _END_DATE, allowance=1000.0)
    outlook = prepare_pmt_outlook_result(
        WithdrawalBase(100000.0, held_lots()), _YEARS, [4.0], _MARKET, TaxAssumption(26.375, 1000.0, held_lots()), paths=100
    )

    # the outlook counts 30 whole withdrawals, simulate pmt 10957 days / 365.25 = 29.9986 years
    assert outlook.iloc[0]['netFirstYear'] == pytest.approx(pmt.iloc[0]['netPerYear'], rel=1e-4)


def test_first_year_of_the_outlook_taxes_the_same_lots_as_simulate_pmt() -> None:
    portfolio, end_date = _savings_plan_portfolio({'etf-x': 90.0, 'etf-y': 100.0}), datetime(2045, 1, 1)  # exactly 20 years

    pmt = prepare_pmt_result(portfolio, empty_config(), _DATE, 26.375, [3.0], end_date, allowance=0.0)
    base = withdrawal_base(portfolio, empty_config(), _DATE, 26.375)
    outlook = prepare_pmt_outlook_result(base, 20, [3.0], _MARKET, TaxAssumption(26.375, 0.0, base.lots), paths=100)

    assert pmt.iloc[0]['netPerYear'] < pmt.iloc[0]['grossPerYear']
    assert outlook.iloc[0]['netFirstYear'] == pytest.approx(pmt.iloc[0]['netPerYear'])
