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
import logging
import threading
from typing import Any, cast, Annotated

import pandas as pd
import typer

from pp_terminal.utils.config import Config
from pp_terminal.utils.helper import get_last_year, footer
from pp_terminal.utils.options import tax_rate_callback, exempt_rate_callback, allowance_callback
from pp_terminal.output.strategy import OutputStrategy, Console
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import Percent, Money, PriceFreshness
from pp_terminal.domain.price_freshness import price_freshness
from pp_terminal.data.tax import fund_exempt_rates
from pp_terminal.domain.vap import calculate_vap, get_base_rate_for_year, add_account_balances, apply_allowance_to_vap
from pp_terminal.output.table_decorator import TableOptions, format_value, colorize
from pp_terminal.commands.metadata import command_metadata
from pp_terminal.validation.engine import ValidationResult, configured_rule_types, validate_securities

app = typer.Typer()
console = Console()
log = logging.getLogger(__name__)

_begin = threading.local()  # the year of the default base rate, per thread for the tui


def set_begin(value: datetime | None) -> datetime | None:
    if value is not None:
        _begin.value = value

    return value


def _get_base_rate_percent_by_year() -> Percent | None:
    begin = getattr(_begin, 'value', None)
    return None if begin is None else get_base_rate_for_year(begin.year)


@app.command(name="vap")
@command_metadata(mnemonic='VAP', title='Vorabpauschale', menu_position=4)
def print_tax_table(  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments
        ctx: typer.Context,
        year: Annotated[datetime, typer.Option(formats=["%Y"], help="The year to calculate the preliminary tax for", prompt=True, callback=set_begin, default_factory=get_last_year)],
        base_rate: Annotated[Percent, typer.Option(help="The base rate (Basiszinssatz)", min=-100, max=100, prompt="Base Rate (%)", prompt_required=True, default_factory=_get_base_rate_percent_by_year)],
        tax_rate: Annotated[Percent, typer.Option(help="Your personal tax rate", min=0, max=100, callback=tax_rate_callback)] = None,  # type: ignore
        exempt_rate: Annotated[Percent, typer.Option(help="Exemption rate (Teilfreistellung) of all securities, unless a fund taxonomy is configured.", min=0, max=100, callback=exempt_rate_callback)] = None,  # type: ignore
        allowance: Annotated[Money, typer.Option("--allowance", help="Sparerpauschbetrag still available this year", min=0, callback=allowance_callback)] = None  # type: ignore
) -> None:
    """
    Show a detailed table with calculated German preliminary tax values ("Vorabpauschale"/VAP) for a specified year, per each security and account.
    """
    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)
    config = cast(Config, ctx.obj.config)

    if config.tax.fund_taxonomy is None:
        console.print(output.hint(f'Every security is treated as a fund with an exempt rate of {exempt_rate:g}%. To exclude stocks and set the exempt rate per fund, '
                                  'classify the funds in a taxonomy in Portfolio Performance and configure it as [command]fund-taxonomy[/command].'))

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(year.year, 1, 2))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(year.year, 12, 31))

    result = calculate_vap(snapshot_begin, snapshot_end, base_rate, tax_rate, fund_exempt_rates(portfolio, exempt_rate, config.tax.fund_taxonomy, config.tax.exemption_rates))
    result = apply_allowance_to_vap(result, allowance, tax_rate)
    for snapshot in (snapshot_begin, snapshot_end):
        _warn_on_outdated_prices(result, snapshot)

    vap_totals = {}
    if not result.empty:
        account_columns = [col for col in result.columns if col not in ['wkn', 'name', 'currency']]
        vap_totals = result[account_columns].sum().to_dict()
        if 'paid-tax-validation' in configured_rule_types(config):
            # the valid-months of the rule refer to the reporting date, today, not to the year simulated
            result['messages'] = _paid_tax_messages(result[account_columns], validate_securities(
                portfolio, PortfolioSnapshot(portfolio), config, rule_types={'paid-tax-validation'}, context={'years': [year.year]}), output)
        result = add_account_balances(result, portfolio, snapshot_end)

    def format_value_with_balance_check(value: Any, index: str, row: pd.Series) -> str:
        if 'name' in row.index and row['name'] == 'Related Account Balance' and isinstance(value, Money) and index in vap_totals:
            color = 'negative' if value < vap_totals[index] else 'positive'
            return colorize(format_value(value, index, row), color)
        return format_value(value, index, row)

    console.print(*output.result_table(
        result,
        TableOptions(
            title=f"Estimated Taxes on Vorabpauschale {year.year} (§18 InvStG)",
            show_index=False,
            footer_lines=1,
            value_formatter=format_value_with_balance_check
        )
    ))

    allowance_note = f'Applies your Sparerpauschbetrag of up to {allowance:.2f}. ' if allowance > 0 else ''
    console.print(output.warning(f'{allowance_note}This simulation assumes that all amounts are in EUR. Banks use the redemption price of the fund company, results based on stock exchange prices may slightly deviate.'))
    console.print(output.text(footer()), style="dim")


def _paid_tax_messages(vap: pd.DataFrame, validation_results: dict[str, ValidationResult], output: OutputStrategy) -> list[Any]:
    """The paid tax that deviates from the Vorabpauschale of the year marks the cells of the security."""
    messages = []
    for security_id, row in vap.iterrows():
        result = validation_results.get(str(security_id), ValidationResult.empty())
        messages.append(output.render_violations(result.violation_messages, result.has_errors,
                                                 {str(account): result.has_errors for account in row.dropna().index}))
    return messages


def _warn_on_outdated_prices(result: pd.DataFrame, snapshot: PortfolioSnapshot) -> None:
    price_dates = snapshot.latest_price_dates.reindex(result.index)
    outdated = price_dates[price_freshness(price_dates, snapshot.date) == PriceFreshness.OUTDATED]
    if outdated.empty:
        return

    securities = ', '.join(sorted(f"{result.at[security_id, 'name']} ({date.strftime('%Y-%m-%d') if pd.notna(date) else 'no price'})"
                                  for security_id, date in outdated.items()))
    log.warning('The Vorabpauschale is based on outdated prices on %s, update them in Portfolio Performance: %s',
                snapshot.date.strftime('%Y-%m-%d'), securities)
