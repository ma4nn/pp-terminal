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

from pp_terminal.domain.price_trend import price_trend
from pp_terminal.domain.schemas import SecurityPriceSchema

AS_OF = datetime(2025, 12, 15)


def _prices(*rows: tuple[datetime, str, float]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=['date', 'securityId', 'price']).set_index(['date', 'securityId'])


def test_samples_the_price_on_the_same_day_of_each_month_oldest_first() -> None:
    prices = _prices(*((datetime(2024, 12 + month, 15) if month <= 0 else datetime(2025, month, 15), 'sec1', 100.0 + month) for month in range(0, 13)))

    trend = price_trend(prices, AS_OF)

    assert trend['sec1'] == tuple(100.0 + month for month in range(0, 13))


def test_a_month_without_a_price_keeps_the_last_one_before() -> None:
    prices = _prices((datetime(2024, 12, 1), 'sec1', 10.0), (datetime(2025, 11, 30), 'sec1', 20.0))

    trend = price_trend(prices, AS_OF)

    assert trend['sec1'] == (10.0,) * 12 + (20.0,)


def test_a_security_priced_only_recently_has_a_shorter_trend() -> None:
    prices = _prices((datetime(2025, 10, 1), 'sec1', 10.0), (datetime(2025, 12, 1), 'sec1', 12.0))

    trend = price_trend(prices, AS_OF)

    assert trend['sec1'] == (10.0, 10.0, 12.0)


def test_a_single_price_makes_no_trend() -> None:
    prices = _prices((datetime(2025, 12, 1), 'sec1', 10.0), (datetime(2024, 1, 1), 'sec2', 5.0))

    trend = price_trend(prices, AS_OF)

    assert 'sec1' not in trend
    assert trend['sec2'] == (5.0,) * 13


def test_no_prices_make_no_trend() -> None:
    assert price_trend(SecurityPriceSchema.empty(), AS_OF).empty
