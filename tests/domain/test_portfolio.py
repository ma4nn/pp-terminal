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
import pytest

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import TransactionType, AccountType
from pp_terminal.exceptions import InputError


def test_invalid_transactions_raise_instead_of_being_dropped() -> None:
    transactions = pd.DataFrame([
        [datetime(2024, 3, 1), TransactionType.BUY.value, 10.0, 'sec1', '1', AccountType.SECURITIES.value, 'EUR', 0.0, 0.0],
    ], columns=['date', 'type', 'shares', 'securityId', 'accountId', 'accountType', 'currency', 'taxes', 'fees']).set_index(['date', 'accountId', 'securityId'])

    with pytest.raises(InputError, match='transactions schema invalid'):
        Portfolio(transactions=transactions)
