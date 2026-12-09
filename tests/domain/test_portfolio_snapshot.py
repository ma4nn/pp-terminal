"""
    Copyright (C) 2025-26 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de>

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

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import TransactionType, AccountType


def _portfolio_with_buy_at(date: datetime) -> Portfolio:
    accounts = pd.DataFrame([['Depot', AccountType.SECURITIES.value, 'EUR']], columns=['name', 'type', 'currency'], index=['1'])
    accounts.index.name = 'accountId'
    transactions = pd.DataFrame([
        [date, TransactionType.BUY.value, 500.0, 10.0, 'sec1', '1', AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'type', 'amount', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])

    return Portfolio(accounts, transactions)


def test_snapshot_per_date_includes_transactions_later_that_day() -> None:
    snapshot = PortfolioSnapshot(_portfolio_with_buy_at(datetime(2024, 12, 31, 10)), datetime(2024, 12, 31))

    assert snapshot.shares.sum() == 10.0


def test_snapshot_per_time_of_day_excludes_later_transactions() -> None:
    snapshot = PortfolioSnapshot(_portfolio_with_buy_at(datetime(2024, 12, 31, 10)), datetime(2024, 12, 31, 9))

    assert snapshot.shares.empty
