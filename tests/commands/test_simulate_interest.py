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
# pylint: disable=duplicate-code

from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from _pytest.fixtures import TopRequest
from pandas.testing import assert_frame_equal
from pandera.typing import DataFrame

from pp_terminal.commands.simulate_interest import calculate_interest, _format_value_wrapper
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.domain.schemas import AccountType, InterestResultSchema, TransactionType
from pp_terminal.utils.helper import format_money


def test_empty_portfolio() -> None:
    portfolio = Portfolio()
    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2022, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2022, 12, 31))

    result = calculate_interest(snapshot_begin, snapshot_end, 2.3)

    assert result.empty


def test_balance_without_a_booking_in_the_period_bears_interest(sample_accounts: pd.DataFrame, sample_transactions: pd.DataFrame) -> None:
    """100,000 lie on the account since 2018, the period has 364 days."""
    portfolio = Portfolio(accounts=sample_accounts, transactions=sample_transactions)
    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2022, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2022, 12, 31))

    result = calculate_interest(snapshot_begin, snapshot_end, 2.3)

    assert result.loc['2', 'meanBalance'] == pytest.approx(100000.0)
    assert result.loc['2', 'simulatedInterest'] == pytest.approx(100000.0 * ((1 + 0.023 / 360) ** 364 - 1))


def test_balance_bears_interest_between_the_bookings_of_the_period(sample_accounts: pd.DataFrame) -> None:
    """1,000 from before the year for 90 days, 4,000 after the deposit on 2023-04-01 for 244 days and 3,000 after the removal on 2023-12-01 for 31 days."""
    portfolio = Portfolio(accounts=sample_accounts, transactions=_deposit_account_transactions(
        (datetime(2022, 3, 1), 1000.0), (datetime(2023, 4, 1, 14, 30), 3000.0), (datetime(2023, 12, 1), -1000.0)
    ))

    result = calculate_interest(PortfolioSnapshot(portfolio, datetime(2023, 1, 1)), PortfolioSnapshot(portfolio, datetime(2023, 12, 31)), 3.6)

    daily = 1 + 0.036 / 360
    assert result.loc['2', 'meanBalance'] == pytest.approx((1000.0 * 90 + 4000.0 * 244 + 3000.0 * 31) / 365)
    assert result.loc['2', 'simulatedInterest'] == pytest.approx(1000.0 * (daily ** 90 - 1) + 4000.0 * (daily ** 244 - 1) + 3000.0 * (daily ** 31 - 1))


def _deposit_account_transactions(*bookings: tuple[datetime, float]) -> pd.DataFrame:
    return pd.DataFrame([
        [date, (TransactionType.DEPOSIT if amount > 0 else TransactionType.REMOVAL).value, amount, 0, None, '2', AccountType.DEPOSIT.value, 'EUR', 0.0, 0.0] for date, amount in bookings
    ], columns=['date', 'type', 'amount', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])


def test_mean_balance_of_an_account_opened_within_the_period_refers_to_the_whole_period(sample_accounts: pd.DataFrame) -> None:
    """3,650 lie on the account for the last 31 of 365 days."""
    portfolio = Portfolio(accounts=sample_accounts, transactions=_deposit_account_transactions((datetime(2023, 12, 1), 3650.0)))

    result = calculate_interest(PortfolioSnapshot(portfolio, datetime(2023, 1, 1)), PortfolioSnapshot(portfolio, datetime(2023, 12, 31)), 3.6)

    assert result.loc['2', 'meanBalance'] == pytest.approx(310.0)
    assert result.loc['2', 'simulatedInterest'] == pytest.approx(3650.0 * ((1 + 0.036 / 360) ** 31 - 1))


def test_account_emptied_before_the_period_bears_no_interest(sample_accounts: pd.DataFrame) -> None:
    """The amounts do not add up to exactly 0 as floats."""
    portfolio = Portfolio(accounts=sample_accounts, transactions=_deposit_account_transactions(
        (datetime(2021, 1, 1), 0.1), (datetime(2021, 2, 1), 0.2), (datetime(2022, 7, 1), -0.3)
    ))

    result = calculate_interest(PortfolioSnapshot(portfolio, datetime(2023, 1, 1)), PortfolioSnapshot(portfolio, datetime(2023, 12, 31)), 3.6)

    assert result.empty


def test_overdrawn_days_bear_no_interest(sample_accounts: pd.DataFrame) -> None:
    """1,000 for 181 days, then overdrawn by 500 for the remaining 184 days of the year."""
    portfolio = Portfolio(accounts=sample_accounts, transactions=_deposit_account_transactions((datetime(2022, 3, 1), 1000.0), (datetime(2023, 7, 1), -1500.0)))

    result = calculate_interest(PortfolioSnapshot(portfolio, datetime(2023, 1, 1)), PortfolioSnapshot(portfolio, datetime(2023, 12, 31)), 3.6)

    assert result.loc['2', 'simulatedInterest'] == pytest.approx(1000.0 * ((1 + 0.036 / 360) ** 181 - 1))


def test_kommer(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml')
    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2021, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2021, 12, 31))

    # Create expected DataFrame with type annotation and runtime validation
    expected_df: DataFrame[InterestResultSchema] = pd.DataFrame([
        ['Wertpapierkonto', 'EUR', 402.73181, 15.29904, np.nan],
        ['Tagesgeld', 'EUR', 500.0, 19.32131, np.nan],  # without a booking in the year
    ], columns=['name', 'currency', 'meanBalance', 'simulatedInterest', 'actualInterest'])
    expected_df.index = pd.Index(['e068fb14-2554-427e-b2d0-30dcc6e15717', 'ea9414e0-1787-46c0-92b3-8e2370eb892e'], name='accountId')
    expected_df = InterestResultSchema.validate(expected_df)

    result = calculate_interest(snapshot_begin, snapshot_end, 3.75)

    assert result is not None
    assert_frame_equal(expected_df, result)


def test_empty_file(request: TopRequest) -> None:
    portfolio = PpPortfolioBuilder().construct(request.path.parent.parent / 'fixtures' / 'empty.ids.xml')
    snapshot_begin = PortfolioSnapshot(portfolio, datetime(2021, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(2021, 12, 31))

    expected_df = InterestResultSchema.empty()

    result = calculate_interest(snapshot_begin, snapshot_end, 0.03)

    assert result is not None
    # check_dtype=False and check_index_type=False only needed for truly empty XML files:
    # - Empty XML: Index([], dtype='object'), columns with dtype='object'
    # - Schema: Index([], dtype='str'), columns with StringDtype
    assert_frame_equal(expected_df, result, check_dtype=False, check_index_type=False)


def _row(actual_interest: float) -> pd.Series:
    return pd.Series({
        'name': 'Testkonto', 'currency': 'EUR', 'meanBalance': 1000.0,
        'simulatedInterest': 20.0, 'actualInterest': actual_interest,
    })


def test_actual_interest_is_colored_against_the_simulated_one() -> None:
    """The comparison keys off the column names, so a rename must not silently drop the coloring."""
    assert _format_value_wrapper(5.0, 'actualInterest', _row(5.0), None).startswith('[negative]')
    assert _format_value_wrapper(25.0, 'actualInterest', _row(25.0), None).startswith('[positive]')


def test_other_columns_are_not_colored() -> None:
    assert _format_value_wrapper(1000.0, 'meanBalance', _row(5.0), None) == format_money(1000.0, 'EUR')
