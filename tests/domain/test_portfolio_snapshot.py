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
from pp_terminal.domain.schemas import TransactionType, AccountType


def _portfolio_with(*bookings: tuple[datetime, TransactionType, float]) -> Portfolio:
    accounts = pd.DataFrame([['Depot', AccountType.SECURITIES.value, 'EUR']], columns=['name', 'type', 'currency'], index=['1'])
    accounts.index.name = 'accountId'
    transactions = pd.DataFrame([
        [date, transaction_type.value, 500.0, shares, 'sec1', '1', AccountType.SECURITIES.value, 'EUR', 0.0, 0.0]
        for date, transaction_type, shares in bookings
    ], columns=['date', 'type', 'amount', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])

    return Portfolio(accounts, transactions)


def test_snapshot_per_date_includes_transactions_later_that_day() -> None:
    snapshot = PortfolioSnapshot(_portfolio_with((datetime(2024, 12, 31, 10), TransactionType.BUY, 10.0)), datetime(2024, 12, 31))

    assert snapshot.shares.sum() == 10.0


def test_snapshot_per_time_of_day_excludes_later_transactions() -> None:
    snapshot = PortfolioSnapshot(_portfolio_with((datetime(2024, 12, 31, 10), TransactionType.BUY, 10.0)), datetime(2024, 12, 31, 9))

    assert snapshot.shares.empty


def test_shares_are_net_of_sales_and_leave_the_transactions_as_booked() -> None:
    snapshot = PortfolioSnapshot(_portfolio_with(
        (datetime(2024, 1, 2), TransactionType.BUY, 10.0),
        (datetime(2024, 2, 1), TransactionType.SELL, 4.0),
    ), datetime(2024, 12, 31))

    assert snapshot.shares.sum() == 6.0
    assert snapshot.securities_account_transactions['shares'].tolist() == [10.0, 4.0]


@pytest.mark.parametrize('purchases', [(0.1, 0.2), (0.7, 0.1)])  # the float sums are slightly above and below the sale
def test_position_sold_completely_has_no_shares_left(purchases: tuple[float, float]) -> None:
    snapshot = PortfolioSnapshot(_portfolio_with(
        (datetime(2024, 1, 2), TransactionType.BUY, purchases[0]),
        (datetime(2024, 2, 1), TransactionType.BUY, purchases[1]),
        (datetime(2024, 3, 1), TransactionType.SELL, round(sum(purchases), 8)),
    ), datetime(2024, 12, 31))

    assert snapshot.share_balances.tolist() == [0.0]
    assert snapshot.shares.empty


def test_smallest_share_of_portfolio_performance_is_held() -> None:
    snapshot = PortfolioSnapshot(_portfolio_with((datetime(2024, 1, 2), TransactionType.BUY, 0.00000001)), datetime(2024, 12, 31))

    assert snapshot.shares.sum() == 0.00000001
