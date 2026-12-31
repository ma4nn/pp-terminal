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

import logging
from datetime import datetime
from typing import Annotated, Any, cast

import pandas as pd
import typer

from pp_terminal.commands.simulate_pmt import PmtConfig, split_return_scenario
from pp_terminal.domain.filters import filter_other_currencies
from pp_terminal.data.tax import category_exempt_rates
from pp_terminal.domain.allocation import allocation_by_category
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import OutputStrategy, Console
from pp_terminal.output.table_decorator import TableOptions, Tree, colorize, format_value
from pp_terminal.utils.config import Config, command_config
from pp_terminal.utils.helper import footer, format_exempt_rate, format_percent, now_if_unset
from pp_terminal.commands.metadata import command_metadata

app = typer.Typer()
console = Console()
log = logging.getLogger(__name__)


_PERCENT_COLUMNS = ('allocation', 'targetAllocation', 'deviation')


def prepare_taxonomies_df(
        portfolio: Portfolio,
        taxonomy: str | None = None,
        return_scenarios: list[dict[str, float]] | None = None,
        by: datetime | None = None,
        exempt_rates: pd.Series | None = None,
) -> pd.DataFrame:
    """Each taxonomy as tree of its categories, with what is assigned to a category or its subcategories, without the empty ones not aimed at."""
    allocation = allocation_by_category(portfolio.taxonomy_categories, portfolio.taxonomy_assignments, item_values(PortfolioSnapshot(portfolio, by)))
    result = allocation.rename(columns={'taxonomyName': 'taxonomy', 'categoryName': 'category'})
    result.insert(result.columns.get_loc('marketValue'), 'currency', portfolio.base_currency)
    result['deviation'] = result['allocation'] - result['targetAllocation']
    result = result[(result['securities'] + result['accounts'] > 0) | (result['targetAllocation'] > 0)]  # a parent has at least the target of its subcategories

    if exempt_rates is not None:
        result['exemptRate'] = exempt_rates.reindex(result.index)

    return _add_return_columns(result, taxonomy, return_scenarios or [])  # indexed by the category ID, unlike its name unique


def _item_values_by_currency(snapshot: PortfolioSnapshot) -> pd.Series:
    """Market value of each security and balance of each deposit account in the base currency, or their own one without an exchange rate."""
    return pd.concat([
        snapshot.in_base_currency(values).groupby([level, 'currency']).sum().rename_axis(['itemId', 'currency'])
        for values, level in ((snapshot.values, 'securityId'), (snapshot.balances, 'accountId'))
    ])


def item_values(snapshot: PortfolioSnapshot) -> pd.Series:
    return _item_values_by_currency(snapshot).groupby('itemId').sum()


def foreign_currency_items(snapshot: PortfolioSnapshot) -> list[str]:
    """Names of the classified securities and accounts with a value that is not converted into the base currency."""
    portfolio = snapshot.portfolio
    if portfolio.taxonomy_assignments.empty:
        return []

    foreign = filter_other_currencies(_item_values_by_currency(snapshot), portfolio.base_currency).index.get_level_values('itemId')
    names = pd.concat([portfolio.securities['name'], portfolio.deposit_accounts['name']])
    return sorted(names[foreign.unique().intersection(portfolio.taxonomy_assignments['itemId'])].astype(str))


def _add_return_columns(df: pd.DataFrame, taxonomy: str | None, scenarios: list[dict[str, float]]) -> pd.DataFrame:
    """Attaches the per-category returns configured for `taxonomy` to the categories without subcategories, those assigned to in
    the simulation, one column per scenario, blank for other taxonomies."""
    if not taxonomy or not scenarios:
        return df

    is_leaf = df['depth'].shift(-1, fill_value=0) <= df['depth']
    in_taxonomy = (df['taxonomy'] == taxonomy) & is_leaf
    for index, scenario in enumerate(scenarios, start=1):
        column = 'expectedReturn' if len(scenarios) == 1 else f'expectedReturn{index}'
        default, overrides = split_return_scenario(scenario)
        rates = df['category'].map(overrides)
        if default is not None:
            rates = rates.fillna(default)
        df[column] = rates.where(in_taxonomy)

    return df


def _format_counts(value: Any, column_name: str, row: pd.Series) -> str:
    if column_name in ('securities', 'accounts'):
        return '' if pd.isna(value) else str(int(value))

    if column_name in _PERCENT_COLUMNS:
        formatted = format_percent(value)
        if column_name != 'deviation' or not formatted:
            return formatted
        return colorize(f'{value * 100:+.2f}%', 'negative' if value < 0 else 'positive')

    if column_name.startswith('expectedReturn'):
        if pd.isna(value):
            return ''
        return f"{float(value):.2f}%"

    return format_value(value, column_name, row)


@app.command(name="taxonomies")
@command_metadata(mnemonic='TXO', title='Taxonomies', menu_position=3)
def print_taxonomies(ctx: typer.Context, by: Annotated[datetime | None, typer.Option(callback=now_if_unset, help="Date of the market values (defaults to today)", show_default=False)] = None) -> None:
    """Show all taxonomies with their categories, assignment counts, allocation, target allocation and any configured per-category returns and exempt rates."""
    by = now_if_unset(by)
    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)
    config = cast(Config, ctx.obj.config)

    scenarios = [entry for entry in (command_config(config, PmtConfig).returns or []) if isinstance(entry, dict)]
    exempt_rates = None
    if config.tax.fund_taxonomy is not None:
        try:
            exempt_rates = category_exempt_rates(portfolio, config.tax.fund_taxonomy, config.tax.exemption_rates)
        except InputError as error:  # the names to configure are looked up here
            log.warning("No exempt rates shown, %s", error)
    df = prepare_taxonomies_df(portfolio, config.taxonomy, scenarios, by, exempt_rates)

    def format_cell(value: Any, column_name: str, row: pd.Series) -> str:
        if column_name == 'exemptRate':
            return format_exempt_rate(value, exempt_rates is not None and row.name in exempt_rates.index)
        return _format_counts(value, column_name, row)

    console.print(*output.result_table(
        df, TableOptions(title="Taxonomies", caption=f"{len(df)} categories per {by.strftime('%Y-%m-%d')}", show_index=False, show_total=False,
                         value_formatter=format_cell, keep_columns=('exemptRate',), table_hidden_columns=('taxonomy', 'depth'), bars=('allocation',), tree=Tree('category', 'depth'))
    ))

    if foreign := foreign_currency_items(PortfolioSnapshot(portfolio, by)):
        console.print(output.warning(f"Values in other currencies than {portfolio.base_currency} are added up without conversion: {', '.join(foreign)}"))

    if any(col.startswith('expectedReturn') and df[col].notna().any() for col in df.columns):
        console.print(output.hint(
            f"Expected Return values are the per-category [command]returns[/command] configured for "
            f"[command]simulate pmt[/command] on the '{config.taxonomy}' taxonomy; blank cells have no rate configured."
        ))

    console.print(output.text(footer()), style="dim")
