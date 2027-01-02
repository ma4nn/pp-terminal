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
from pp_terminal.utils.config import load_config
from pp_terminal.validation.engine import validate_securities

_CONFIG = {'commands': {'validate': {'securities': {'rules': [{'type': 'price-staleness', 'value': 30}]}}}}


@pytest.fixture(name='priced_portfolio')
def provide_priced_portfolio() -> Portfolio:
    securities = pd.DataFrame([['Test ETF', 'A0TEST', 'EUR']], columns=['name', 'wkn', 'currency'], index=pd.Index(['sec-1'], name='securityId'))
    prices = pd.DataFrame([
        [datetime(2024, 12, 31), 'sec-1', 100.0],
        [datetime(2025, 6, 30), 'sec-1', 110.0],
    ], columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])
    return Portfolio(securities=securities, prices=prices)


def _violations(portfolio: Portfolio, per_date: datetime) -> list[str]:
    results = validate_securities(portfolio, PortfolioSnapshot(portfolio, per_date), load_config(_CONFIG))
    return results['sec-1'].violation_messages


def test_price_is_as_old_as_of_the_snapshot_date(priced_portfolio: Portfolio) -> None:
    assert not _violations(priced_portfolio, datetime(2025, 1, 10))


def test_later_price_does_not_count_for_an_earlier_snapshot(priced_portfolio: Portfolio) -> None:
    assert _violations(priced_portfolio, datetime(2025, 3, 1)) == ['price is 60 days old (latest: 2024-12-31)']


def test_no_price_before_the_snapshot_date_is_reported(priced_portfolio: Portfolio) -> None:
    assert _violations(priced_portfolio, datetime(2024, 6, 30)) == ['no price data']
