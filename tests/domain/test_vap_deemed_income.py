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

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import AccountType, TransactionType
from pp_terminal.domain.vap import calculate_deemed_income_per_share, get_base_rate_for_year, vap_period_snapshots


@pytest.fixture(name='minimal_accounts')
def provide_minimal_accounts() -> pd.DataFrame:
    accounts = pd.DataFrame([
        ['Test Account', AccountType.SECURITIES.value, 'EUR', None]
    ], columns=['name', 'type', 'currency', 'referenceAccount'], index=['acc-1'])
    accounts.index.name = 'accountId'
    return accounts


@pytest.fixture(name='minimal_securities')
def provide_minimal_securities() -> pd.DataFrame:
    securities = pd.DataFrame([
        ['Security 1', 'WKN1', 'EUR']
    ], columns=['name', 'wkn', 'currency'], index=['sec-1'])
    securities.index.name = 'securityId'
    return securities


def test_outcome_less_than_base_yield(minimal_accounts: pd.DataFrame, minimal_securities: pd.DataFrame) -> None:
    prices = pd.DataFrame([
        [datetime(2024, 1, 1), 'sec-1', 100.0],
        [datetime(2024, 12, 31), 'sec-1', 101.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = Portfolio(
        minimal_accounts,
        None,
        minimal_securities,
        prices
    )

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2024, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2024, 12, 31))

    result = calculate_deemed_income_per_share(snapshot_begin, snapshot_end, 2.29)

    # outcome = 101 - 100 = 1.0
    # base_yield = 100 * 0.7 * 2.29 / 100 = 1.603
    # min(1.0, 1.603) = 1.0
    assert result['sec-1'] == pytest.approx(1.0)


def test_outcome_greater_than_base_yield(minimal_accounts: pd.DataFrame, minimal_securities: pd.DataFrame) -> None:
    prices = pd.DataFrame([
        [datetime(2024, 1, 1), 'sec-1', 100.0],
        [datetime(2024, 12, 31), 'sec-1', 120.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = Portfolio(
        minimal_accounts,
        None,
        minimal_securities,
        prices
    )

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2024, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2024, 12, 31))

    result = calculate_deemed_income_per_share(snapshot_begin, snapshot_end, 2.29)

    # outcome = 120 - 100 = 20.0
    # base_yield = 100 * 0.7 * 2.29 / 100 = 1.603
    # min(20.0, 1.603) = 1.603
    assert result['sec-1'] == pytest.approx(1.603)


def test_negative_base_rate(minimal_accounts: pd.DataFrame, minimal_securities: pd.DataFrame) -> None:
    prices = pd.DataFrame([
        [datetime(2024, 1, 1), 'sec-1', 100.0],
        [datetime(2024, 12, 31), 'sec-1', 105.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = Portfolio(
        minimal_accounts,
        None,
        minimal_securities,
        prices
    )

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2024, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2024, 12, 31))

    result = calculate_deemed_income_per_share(snapshot_begin, snapshot_end, -0.45)

    # outcome = 105 - 100 = 5.0
    # base_yield = 100 * 0.7 * max(-0.45, 0) / 100 = 0
    # min(5.0, 0) = 0
    assert result['sec-1'] == pytest.approx(0.0)


def test_price_decrease(minimal_accounts: pd.DataFrame, minimal_securities: pd.DataFrame) -> None:
    prices = pd.DataFrame([
        [datetime(2024, 1, 1), 'sec-1', 100.0],
        [datetime(2024, 12, 31), 'sec-1', 90.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = Portfolio(
        minimal_accounts,
        None,
        minimal_securities,
        prices
    )

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2024, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2024, 12, 31))

    result = calculate_deemed_income_per_share(snapshot_begin, snapshot_end, 2.29)

    # outcome = max(90 - 100, 0) = 0
    # base_yield = 100 * 0.7 * 2.29 / 100 = 1.603
    # min(0, 1.603) = 0
    assert result['sec-1'] == pytest.approx(0.0)


def test_zero_base_rate(minimal_accounts: pd.DataFrame, minimal_securities: pd.DataFrame) -> None:
    prices = pd.DataFrame([
        [datetime(2024, 1, 1), 'sec-1', 100.0],
        [datetime(2024, 12, 31), 'sec-1', 110.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])

    portfolio = Portfolio(
        minimal_accounts,
        None,
        minimal_securities,
        prices
    )

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2024, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2024, 12, 31))

    result = calculate_deemed_income_per_share(snapshot_begin, snapshot_end, 0.0)

    # outcome = 110 - 100 = 10.0
    # base_yield = 100 * 0.7 * 0.0 / 100 = 0
    # min(10.0, 0) = 0
    assert result['sec-1'] == pytest.approx(0.0)


# redemption prices of the fund company, the gross distributions per share (0.59, 0.20 and 1.0627 + 1.1485, booked for 100 shares
# with an assumed split into credited amount and taxes) and the deemed income per share DWS published for 2025 in its "Tax Info" of February 2026
# @see https://download.dws.com/download/asset/cd8184fb-37f1-49d9-87ab-87d324a6d8f6 (deemed income)
# @see https://www.ariva.de/fonds/dws-vermoegensbildungsfonds-i-ld, https://www.ariva.de/dws_covered_bond_fund_ld-fonds
# and https://www.ariva.de/etf/xtrackers-ii-eurozone-government-bond-1-3-ucits-etf-1d/kurse/historische-kurse (prices of trading venue "Fondsgesellschaft", distributions)
@pytest.mark.parametrize('price_begin, price_end, distributions, expected', [
    pytest.param(315.84, 343.03, [(datetime(2025, 12, 5), 48.11, 10.89)], 5.0035264, id='DWS Vermögensbildungsfonds I LD (DE0008476524)'),
    pytest.param(50.25, 50.78, [(datetime(2025, 12, 5), 14.72, 5.28)], 0.53, id='DWS Covered Bond Fund LD (DE0008476532), capped at price increase plus distribution'),
    pytest.param(
        158.3372, 159.5457, [(datetime(2025, 3, 6), 78.24, 28.03), (datetime(2025, 9, 4), 84.56, 30.29)], 0.5929518,
        id='Xtrackers II Eurozone Government Bond 1-3 1D (LU0614173549), two distributions'
    ),
])
def test_distributing_fund_matches_deemed_income_published_by_fund_company(
        minimal_securities: pd.DataFrame,
        price_begin: float,
        price_end: float,
        distributions: list[tuple[datetime, float, float]],
        expected: float
) -> None:
    accounts = pd.DataFrame([['Konto', AccountType.DEPOSIT.value, 'EUR']], columns=['name', 'type', 'currency'], index=['acc-2'])
    accounts.index.name = 'accountId'
    prices = pd.DataFrame([
        [datetime(2025, 1, 2), 'sec-1', price_begin],
        [datetime(2025, 12, 30), 'sec-1', price_end],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    transactions = pd.DataFrame([
        [date, TransactionType.DIVIDENDS.value, credited, 100.0, 'sec-1', 'acc-2', AccountType.DEPOSIT.value, 'EUR', taxes, 0.0]
        for date, credited, taxes in distributions
    ], columns=['date', 'type', 'amount', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])

    portfolio = Portfolio(accounts, transactions, minimal_securities, prices)

    result = calculate_deemed_income_per_share(
        PortfolioSnapshot(portfolio, datetime(2025, 1, 2)),
        PortfolioSnapshot(portfolio, datetime(2025, 12, 31)),
        get_base_rate_for_year(2025))

    assert result['sec-1'] == pytest.approx(expected, abs=1e-7)


@pytest.mark.parametrize('prices, expected', [
    ([(datetime(2026, 12, 31), 40.0), (datetime(2027, 1, 4), 50.0)], 1.12),  # the 2nd of January is a Saturday
    ([(datetime(2026, 12, 31), 50.0), (datetime(2027, 1, 5), 40.0)], 1.12),  # without a price on the first weekday the latest one before counts
    ([(datetime(2027, 6, 10), 50.0), (datetime(2027, 6, 11), 60.0)], 1.12),  # no price before the fund was launched
])
def test_base_yield_is_based_on_the_first_price_of_the_year(
        minimal_accounts: pd.DataFrame,
        minimal_securities: pd.DataFrame,
        prices: list[tuple[datetime, float]],
        expected: float
) -> None:
    portfolio = Portfolio(minimal_accounts, None, minimal_securities, pd.DataFrame(
        [[date, 'sec-1', price] for date, price in [*prices, (datetime(2027, 12, 30), 70.0)]],
        columns=['date', 'securityId', 'price']).set_index(['date', 'securityId']))

    result = calculate_deemed_income_per_share(*vap_period_snapshots(portfolio, 2027), base_rate_percent=3.2)

    assert result['sec-1'] == pytest.approx(expected)
