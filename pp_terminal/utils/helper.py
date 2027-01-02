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

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Any

import babel.numbers
import pandas as pd
from babel import Locale
from babel.numbers import format_currency, format_decimal

from pp_terminal.domain.schemas import Money

_PRECISION: int = 4


def set_precision(precision: int) -> None:
    global _PRECISION  # pylint: disable=global-statement
    _PRECISION = precision


def currency_exists(currency_code: str, locale: str | None = None) -> bool:
    return currency_code in Locale(str(locale)).currencies


def format_money(value: Money, currency: str | None = None, locale: str | None = babel.numbers.LC_NUMERIC, whole: bool = False) -> str:
    if pd.isna(value) or not isinstance(value, Money):
        return ''

    try:
        currency = currency if not currency is None and not pd.isna(currency) and currency_exists(currency, locale) else ''

        if whole:
            value = float(Decimal(str(value)).quantize(Decimal(1), ROUND_HALF_UP)) + 0.0  # + 0.0 turns -0.0 into 0.0
            pattern = Locale.parse(locale).currency_formats['standard'].pattern.replace('.00', '')
            return format_currency(value, currency, format=pattern, locale=locale, currency_digits=False)

        return format_currency(value, currency, locale=locale)
    except Exception:  # pylint: disable=broad-exception-caught
        # fallback e.g. if system locale is None/not set, or currency does not exist
        return f"{value:.0f}" if whole else f"{value:.2f}"


def format_shares(value: float) -> str:
    if pd.isna(value) or not isinstance(value, float):
        return ''

    return f"{float(value):.{_PRECISION}f}"


def format_percent(value: float, locale: str | None = babel.numbers.LC_NUMERIC) -> str:
    if pd.isna(value) or not isinstance(value, float):
        return ''

    try:
        return f"{format_decimal(value * 100, '0.00', locale=locale)}%"
    except Exception:  # pylint: disable=broad-exception-caught
        return f"{value * 100:.2f}%"  # e.g. if the system locale is not set


def format_exempt_rate(value: float, is_fund: bool) -> str:  # tables blank out zeros, but a fund without exemption is worth showing
    if not is_fund:
        return ''

    return f'{0 if pd.isna(value) else value:g}%'


def enum_list_to_values(enum_list: List[Any]) -> List[Any]:
    return [item.value for item in enum_list]


def now_if_unset(value: datetime | None) -> datetime:
    return value if value is not None else datetime.now()


def get_last_year() -> str:
    return str(date.today().year - 1)


FUND_TAXONOMY_HINT = ('Every security is treated as a fund without partial exemption (Teilfreistellung), so the tax is an upper bound: '
                      'classify the funds in a taxonomy in Portfolio Performance and configure it as [command]fund-taxonomy[/command] '
                      'with its [command]exemption-rates[/command].')


def footer() -> str:
    return 'All results are non-binding and provided without any guarantee. Actual values may differ.'
