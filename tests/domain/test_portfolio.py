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

from pp_terminal.domain.portfolio import Portfolio, resolve_security
from pp_terminal.domain.schemas import TransactionType, AccountType
from pp_terminal.exceptions import InputError


def test_invalid_transactions_raise_instead_of_being_dropped() -> None:
    transactions = pd.DataFrame([
        [datetime(2024, 3, 1), TransactionType.BUY.value, 10.0, 'sec1', '1', AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'type', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])

    with pytest.raises(InputError, match='transactions schema invalid'):
        Portfolio(transactions=transactions)


def _securities_listed_twice() -> Portfolio:
    securities = pd.DataFrame([
        ['Test Fund (Xetra)', 'TEST01', 'DE0000000001', 'EUR'],
        ['Test Fund (Tradegate)', 'TEST01', 'DE0000000001', 'EUR'],
    ], columns=['name', 'wkn', 'isin', 'currency'], index=pd.Index(['sec-1', 'sec-2'], name='securityId'))
    return Portfolio(securities=securities)


@pytest.mark.parametrize('security, label', [('DE0000000001', 'ISIN'), ('TEST01', 'WKN')])
def test_resolve_security_rejects_an_isin_or_wkn_of_several_securities(security: str, label: str) -> None:
    with pytest.raises(InputError, match=rf"{label} '{security}' matches multiple securities: \['sec-1', 'sec-2'\]"):
        resolve_security(_securities_listed_twice(), security)


def test_resolve_security_rejects_an_unknown_security() -> None:
    with pytest.raises(InputError, match="Security 'unknown' not found by ID, ISIN or WKN"):
        resolve_security(_securities_listed_twice(), 'unknown')


def test_deferred_exchange_rates_are_loaded_once_they_are_needed_and_again_after_a_failure() -> None:
    rates = pd.DataFrame([[datetime(2024, 1, 5), 'USD', 1.25]], columns=['date', 'currency', 'rate']).set_index(['date', 'currency'])
    calls: list[int] = []

    def load() -> pd.DataFrame:
        calls.append(len(calls))
        if len(calls) == 1:
            raise OSError('not yet')
        return rates

    portfolio = Portfolio()
    portfolio.defer_exchange_rates(load)
    assert not calls

    with pytest.raises(OSError):
        _ = portfolio.exchange_rates
    assert len(portfolio.exchange_rates) == 1
    assert len(portfolio.exchange_rates) == 1
    assert len(calls) == 2
