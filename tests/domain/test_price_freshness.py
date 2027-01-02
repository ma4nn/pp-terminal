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

from pp_terminal.domain.price_freshness import price_freshness
from pp_terminal.domain.schemas import PriceFreshness

MONDAY = datetime(2026, 12, 14)


@pytest.mark.parametrize('price_date, freshness', [
    ('2026-12-14', PriceFreshness.CURRENT),  # of the same day
    ('2026-12-11', PriceFreshness.CURRENT),  # of Friday, the last trading day
    ('2026-12-12', PriceFreshness.CURRENT),  # of the weekend, e.g. a crypto currency
    ('2026-12-10', PriceFreshness.RECENT),
    ('2026-12-07', PriceFreshness.RECENT),  # a week ago
    ('2026-12-04', PriceFreshness.OUTDATED),
    (None, PriceFreshness.OUTDATED),  # no price at all
])
def test_freshness_counts_the_trading_days_since_the_price(price_date: str | None, freshness: PriceFreshness) -> None:
    assert price_freshness(pd.Series(pd.to_datetime([price_date])), MONDAY).tolist() == [freshness]


def test_freshness_keeps_the_row_labels() -> None:
    result = price_freshness(pd.Series(pd.to_datetime(['2026-12-11']), index=['sec1']), MONDAY)

    assert result.to_dict() == {'sec1': PriceFreshness.CURRENT}
