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

from datetime import datetime, time
from functools import cached_property
from typing import cast

import pandas as pd
from pandera.typing import DataFrame

from pp_terminal.domain.filters import filter_earlier_than
from .exchange_rates import to_currency
from .portfolio import Portfolio
from .schemas import TransactionType, TransactionSchema


_OUTBOUND_SECURITIES_ACCOUNT_TRANSACTION_TYPES = [
    TransactionType.SELL,
    TransactionType.DELIVERY_OUTBOUND,
    TransactionType.TRANSFER_OUT,
]
_SHARE_DECIMALS = 8  # as stored by Portfolio Performance


class PortfolioSnapshot:
    """The results are calculated once and shared between all callers, so they must not be changed in place."""

    _per_date: datetime
    _portfolio: Portfolio

    def __init__(self, portfolio: Portfolio, per_date: datetime | None = None):
        self._portfolio = portfolio
        self._per_date = per_date if per_date is not None else datetime.now()

    @property
    def date(self) -> datetime:
        return self._per_date

    @property
    def portfolio(self) -> Portfolio:
        return self._portfolio

    @property
    def _cutoff(self) -> datetime:
        # a date without a time of day stands for the whole day
        return self._per_date.replace(hour=23, minute=59, second=59, microsecond=999999) if self._per_date.time() == time.min else self._per_date

    @cached_property
    def prices(self) -> pd.DataFrame:
        return self._portfolio.prices.pipe(filter_earlier_than, target_date=self._cutoff).sort_index(level='date', ascending=False)

    @cached_property
    def _latest_prices(self) -> pd.DataFrame:
        return self.prices.groupby('securityId').head(1).reset_index('date')

    @cached_property
    def latest_prices(self) -> pd.Series:
        return self._latest_prices['price'].rename('prices')

    @cached_property
    def latest_price_dates(self) -> pd.Series:
        return self._latest_prices['date']

    @cached_property
    def securities_account_transactions(self) -> DataFrame[TransactionSchema]:
        # already validated by the portfolio
        return cast(DataFrame[TransactionSchema], self._portfolio.securities_account_transactions.pipe(filter_earlier_than, target_date=self._cutoff))

    @cached_property
    def deposit_account_transactions(self) -> DataFrame[TransactionSchema]:
        return cast(DataFrame[TransactionSchema], self._portfolio.deposit_account_transactions.pipe(filter_earlier_than, target_date=self._cutoff))

    @cached_property
    def share_balances(self) -> pd.Series:
        """Net share balance per account/security/currency, including negative balances that indicate data errors."""
        transactions = self.securities_account_transactions
        is_outbound = transactions['type'].isin([transaction_type.name for transaction_type in _OUTBOUND_SECURITIES_ACCOUNT_TRANSACTION_TYPES])
        shares = transactions.assign(shares=transactions['shares'].mask(is_outbound, -transactions['shares'])).groupby(['accountId', 'securityId', 'currency'])['shares'].sum()

        return shares.round(_SHARE_DECIMALS)  # sums of fractions leave a residue

    @cached_property
    def shares(self) -> pd.Series:
        shares = self.share_balances

        return shares[shares > 0]

    @cached_property
    def values(self) -> pd.Series:
        shares = self.shares
        if shares.empty or self.latest_prices.empty:
            return pd.Series([], name='balance', index=pd.MultiIndex.from_tuples([], names=['accountId', 'securityId', 'currency']), dtype='float64')

        return (self.latest_prices * shares).groupby(['accountId', 'securityId', 'currency']).sum().rename('balance')

    @cached_property
    def balances(self) -> pd.Series:
        return self.deposit_account_transactions.groupby(['accountId', 'currency'])['amount'].sum().rename('balance')

    def in_base_currency(self, values: pd.Series) -> pd.Series:
        return to_currency(values, self._portfolio.exchange_rates, self._portfolio.base_currency, self._per_date)
