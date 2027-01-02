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
from typing import Any
import logging
import pandas as pd
from pandera.typing import DataFrame

from pp_terminal.data.tax import fund_exempt_rates, load_prepaid_tax_data
from pp_terminal.domain.exchange_rates import conversion_factors
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import TaxPaidSchema, Percent
from pp_terminal.domain.vap import calculate_deemed_income_per_share, get_base_rate_for_year, vap_period_snapshots
from pp_terminal.utils.config import Config
from pp_terminal.validation.base import ValidationRule

log = logging.getLogger(__name__)

_START_YEAR = 2018


def _get_diff_percent(val1: float, val2: float) -> Percent:
    if val2 != 0:
        return abs(val1 - val2) / abs(val2)

    return float('inf') if val1 != 0 else 0


class PaidTaxValidationRule(ValidationRule):
    """Validates calculated VAP deemed income against paid tax data from CSV files."""

    @classmethod
    def provide_context(cls, portfolio: Portfolio, snapshot: PortfolioSnapshot, config: Config) -> dict[str, Any]:
        tax_files = config.tax.files
        tax_csv_data: DataFrame[TaxPaidSchema] | None = load_prepaid_tax_data(tax_files, portfolio) if tax_files else None
        if tax_csv_data is None or tax_csv_data.empty:
            return {'tax_csv_data': tax_csv_data}

        deemed_income_by_year: dict[int, pd.Series] = {}
        unconverted_by_year: dict[int, pd.Index] = {}

        for year in range(_START_YEAR, snapshot.date.year + 1):
            snapshot_begin, snapshot_end = vap_period_snapshots(portfolio, year)
            deemed_income = calculate_deemed_income_per_share(snapshot_begin, snapshot_end, get_base_rate_for_year(year))
            if not deemed_income.empty:
                # the bank taxes it in the base currency once it accrues, on the first working day of the following year
                factors = conversion_factors(portfolio.exchange_rates, portfolio.base_currency, portfolio.securities['currency'].reindex(deemed_income.index),
                                             vap_period_snapshots(portfolio, year + 1)[0].date)
                deemed_income_by_year[year] = deemed_income * factors.fillna(1.0)
                unconverted_by_year[year] = factors.index[factors.isna()]

        return {
            'deemed_income_by_year': deemed_income_by_year,
            'unconverted_by_year': unconverted_by_year,
            'shares_by_year': {year: PortfolioSnapshot(portfolio, datetime(year, 12, 31)).shares.groupby(level='securityId').sum()
                               for year in range(_START_YEAR, snapshot.date.year)},
            'tax_csv_data': tax_csv_data,
            'funds': fund_exempt_rates(portfolio, config.tax.fund_taxonomy, config.tax.exemption_rates).index,
        }

    def validate(self, entity: pd.Series, entity_id: str, context: dict[str, Any]) -> str | None:  # pylint: disable=too-many-locals,too-many-branches
        tax_csv_data: DataFrame[TaxPaidSchema] | None = context.get('tax_csv_data')
        deemed_income_by_year: dict[int, dict[str, Any]] | None = context.get('deemed_income_by_year')
        funds: pd.Index | None = context.get('funds')

        if funds is not None and entity_id not in funds:
            log.debug('Paid tax validation skipped for security %s: no fund', entity_id)
            return None

        if tax_csv_data is None or tax_csv_data.empty:
            log.debug('Paid tax validation skipped for security %s: no tax CSV data', entity_id)
            return None

        if deemed_income_by_year is None:
            log.debug('Paid tax validation skipped for security %s: no pre-calculated deemed income data', entity_id)
            return None

        mismatches = []
        shares_by_year: dict[int, pd.Series] = context['shares_by_year']  # of the past years, the current one is not taxed yet

        for year in context.get('years', shares_by_year):
            if year not in shares_by_year:
                continue

            calculated_value = deemed_income_by_year.get(year, {}).get(entity_id, 0.0)

            # only respect if in portfolio
            if entity_id not in shares_by_year[year]:
                continue

            if (year, entity_id) in tax_csv_data.index:
                csv_value = float(tax_csv_data.loc[(year, entity_id), 'deemed_income'])
            else:
                csv_value = 0.0

            diff_percent = _get_diff_percent(calculated_value, csv_value)
            if diff_percent > self.tolerance:
                unconverted = ', no exchange rate' if entity_id in context.get('unconverted_by_year', {}).get(year, ()) else ''
                mismatches.append(f"{year} (calc: {calculated_value:.2f}, csv: {csv_value:.2f}, {'+' if diff_percent > 0 else ''}{diff_percent*100:.1f}%{unconverted})")
            else:
                log.debug('yield values within tolerance for %d: %s vs. %s', year, calculated_value, csv_value)

        if mismatches:
            return f"unexpected/missing paid tax values: {', '.join(mismatches)}"

        return None
