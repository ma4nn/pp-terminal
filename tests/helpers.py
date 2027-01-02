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
from typing import cast

import pandas as pd
from pandera.typing import DataFrame

from pp_terminal.domain.schemas import TaxLotSellSchema


def held_lots(*lots: tuple[float, float], exempt_rate: float = 0.0, deemed_income: float = 0.0, security_id: str = 'sec-1') -> DataFrame[TaxLotSellSchema]:
    """The lots of one holding, oldest first, each with its market value and its capital gain; only the columns a withdrawal is taxed by."""
    index = pd.MultiIndex.from_tuples([(datetime(2020 + year, 1, 1), 'acc-1', security_id) for year in range(len(lots))],
                                      names=['date', 'accountId', 'securityId'])
    return cast(DataFrame[TaxLotSellSchema], pd.DataFrame({
        'grossProceeds': [market_value for market_value, _ in lots], 'capitalGain': [capital_gain for _, capital_gain in lots],
        'deemedIncome': deemed_income, 'exemptRate': exempt_rate,
    }, index=index))
