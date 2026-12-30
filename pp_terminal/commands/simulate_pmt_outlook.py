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
import sys
from pathlib import Path
from typing import Any, Callable, cast, Annotated

import numpy as np
import pandas as pd
import typer

from pp_terminal.commands.simulate_pmt import (
    MarketReturn, PmtConfig, Volatility, WithdrawalBase, end_date_callback, format_rate, horizon_years, resolve_plan, withdrawal_base,
)
from pp_terminal.data.tax import load_prepaid_tax_data
from pp_terminal.domain.amortization import (
    HIGH_QUANTILE, LOW_QUANTILE, AmortizationPaths, MarketAssumption, TaxAssumption,
    shortfall_rate, simulate_amortization, summarize_paths_per_year,
)
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import Money, Percent
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import OutputStrategy, RichOutputStrategy, Console
from pp_terminal.output.table_decorator import Chart, TableOptions, format_value
from pp_terminal.utils.config import Config, command_config
from pp_terminal.utils.helper import FUND_TAXONOMY_HINT, footer, format_money
from pp_terminal.utils.options import tax_rate_callback, allowance_callback
from pp_terminal.commands.metadata import DrillDown, command_metadata

app = typer.Typer()
console = Console()

_PERCENT_COLUMNS = frozenset({'assumedReturn', 'grossRate', 'shortfallRate'})
_PLAIN_COLUMNS = frozenset({'year'})
_ZERO_IS_A_RESULT = ('assumedReturn', 'shortfallRate')
_MAX_PATHS = 1_000_000
_DISPLAY_TOLERANCE = 0.005  # the returns are shown with two decimals
_COURSE_CHARTS = (
    Chart('Net Withdrawal', 'year', ('netP10', 'netMedian', 'netP90')),
    Chart('Capital', 'year', ('capitalP10', 'capitalMedian', 'capitalP90')),
)


def summarize_scenario(assumed_return: Percent, simulation: AmortizationPaths, minimum_net: Money | None) -> dict[str, Any]:
    low, median, high = np.quantile(simulation.net, [LOW_QUANTILE, 0.5, HIGH_QUANTILE])
    row: dict[str, Any] = {
        'assumedReturn': Percent(assumed_return),
        'netFirstYear': Money(simulation.net[0].mean()),
        'netP10': Money(low),
        'netMedian': Money(median),
        'netP90': Money(high),
        'netFinalYearP10': Money(np.quantile(simulation.net[-1], LOW_QUANTILE)),
    }
    if minimum_net is not None:
        row['shortfallRate'] = shortfall_rate(simulation.net, minimum_net)

    return row


def prepare_pmt_outlook_result(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        base: WithdrawalBase,
        years: float,
        assumed_returns: list[Percent],
        market: MarketAssumption,
        tax: TaxAssumption,
        paths: int,
        seed: int = 0,
        minimum_net: Money | None = None,
) -> pd.DataFrame:
    return pd.DataFrame([
        summarize_scenario(
            assumed_return,
            simulate_amortization(base.start_capital, years, assumed_return, market, tax, paths, seed),
            minimum_net
        )
        for assumed_return in assumed_returns
    ])


def prepare_pmt_outlook_per_year(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        base: WithdrawalBase,
        date: datetime,
        years: float,
        assumed_return: Percent,
        market: MarketAssumption,
        tax: TaxAssumption,
        paths: int,
        seed: int = 0,
        minimum_net: Money | None = None,
) -> pd.DataFrame:
    simulation = simulate_amortization(base.start_capital, years, assumed_return, market, tax, paths, seed)
    result = summarize_paths_per_year(simulation, minimum_net)
    result['year'] = result['year'] + date.year - 1

    return result


def _format_value(value: Any, column_name: str, row: pd.Series) -> str:
    if column_name in _PLAIN_COLUMNS:
        return str(int(value))
    if column_name in _PERCENT_COLUMNS:
        return format_rate(value, column_name, row)
    if isinstance(value, Money):
        return format_money(float(value), row.get('currency'), whole=True)
    return format_value(value, column_name, row)


def _table_options(title: str, charts: tuple[Chart, ...] = ()) -> TableOptions:
    return TableOptions(title=title, show_index=False, show_total=False, value_formatter=_format_value, keep_columns=_ZERO_IS_A_RESULT, charts=charts)


def is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _match_scenario(answer: str, assumed_returns: list[Percent]) -> Percent | None:
    try:
        wanted = float(answer.replace(',', '.'))
    except ValueError:
        return None

    nearest = min(assumed_returns, key=lambda assumed_return: abs(assumed_return - wanted))
    return nearest if abs(nearest - wanted) <= _DISPLAY_TOLERANCE else None


def _select_scenario(assumed_returns: list[Percent]) -> Percent | None:
    if len(assumed_returns) == 1:
        return assumed_returns[0]
    if not is_interactive():
        return None

    choices = ', '.join(f'{assumed_return:.2f}' for assumed_return in assumed_returns)
    while True:
        answer = typer.prompt(
            f"Show the course over the years for which assumed return ({choices}; Enter to skip)?",
            default='', show_default=False
        ).strip().rstrip('%').strip()
        if not answer:
            return None
        selected = _match_scenario(answer, assumed_returns)
        if selected is not None:
            return selected
        typer.echo(f"Error: {answer} is none of {choices}")


def _pmt_config_callback(ctx: typer.Context, param: typer.CallbackParam, value: Any) -> Any:
    return value if value is not None else getattr(command_config(ctx.obj.config, PmtConfig), str(param.name))


def _resolve_market(expected_return: Percent | None, volatility: Percent | None) -> MarketAssumption:
    if expected_return is None:
        expected_return = Percent(typer.prompt("Expected Annual Real Return of the Market (%)", type=MarketReturn))
    if volatility is None:
        volatility = Percent(typer.prompt("Annual Volatility (%)", type=Volatility))

    return MarketAssumption(expected_return, volatility)


def _print_comparison(output: OutputStrategy, comparison: pd.DataFrame, title: str, assumed_returns: list[Percent], course: Callable[[Percent], Any]) -> None:
    console.print(*output.result_table(comparison, _table_options(title)))

    selected = _select_scenario(assumed_returns) if isinstance(output, RichOutputStrategy) else None
    if selected is not None:
        console.print(*course(selected))
    else:
        console.print(output.hint(
            'Run again with a single [command]--return[/command] to see how that plan develops over the years.'
        ))


def _drill_down(drill_down: DrillDown) -> list[str] | None:
    assumed_return = drill_down.row.get('assumedReturn')
    if pd.isna(assumed_return):
        return None

    if drill_down.source_path == 'simulate pmt':
        # the plan's allowance is this year's rest, the outlook's one per year
        return [*drill_down.source_args_without('--return', '--allowance'), '--return', f'{assumed_return:g}']
    if drill_down.source_path == 'simulate pmt-outlook':
        return [*drill_down.source_args_without('--return', '--per-year'), '--return', f'{assumed_return:g}', '--per-year']
    return None


@app.command(name="pmt-outlook")
@command_metadata(mnemonic='OUTL', title='Withdrawal outlook', menu_position=8, drill_down=_drill_down)
def simulate_pmt_outlook(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        ctx: typer.Context,
        assumed_returns: Annotated[list[Percent] | None, typer.Option("--return", min=0, max=100, help="Annual real return in percent the withdrawal plan assumes; repeat the option to compare several plans (defaults to config)")] = None,
        expected_return: Annotated[Percent | None, typer.Option(min=-99, max=100, help="Expected annual real return of the market in percent (defaults to config)", callback=_pmt_config_callback)] = None,
        volatility: Annotated[Percent | None, typer.Option(min=0, max=100, help="Annual volatility of the real return in percent (defaults to config)", callback=_pmt_config_callback)] = None,
        minimum_net: Annotated[Money | None, typer.Option(min=0, help="Net amount needed per year, to report how often a withdrawal falls short of it (defaults to config)", callback=_pmt_config_callback)] = None,
        end_date: Annotated[datetime | None, typer.Option("--end-date", formats=["%Y-%m-%d"], help="Date by which the capital should be depleted (defaults to config)", callback=end_date_callback)] = None,
        date: Annotated[datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Snapshot date (defaults to today)")] = None,
        tax_rate: Annotated[Percent, typer.Option(help="Your personal tax rate", min=0, max=100, callback=tax_rate_callback)] = None,  # type: ignore
        allowance: Annotated[Money, typer.Option("--allowance", help="Sparerpauschbetrag available per year", min=0, callback=allowance_callback)] = None,  # type: ignore
        tax_csv: Annotated[Path | None, typer.Option(help="CSV file with the Vorabpauschale already taxed per share, in the base currency")] = None,
        paths: Annotated[int, typer.Option(min=1, max=_MAX_PATHS, help="Number of simulated market paths")] = 5000,
        seed: Annotated[int, typer.Option(min=0, help="Seed of the random market paths, to make a run reproducible")] = 0,
        per_year: Annotated[bool, typer.Option("--per-year", help="Show only the course over the years for a single assumed return, e.g. for csv or json output")] = False,
) -> None:
    """
    Simulate how the yearly recomputed amortization withdrawal ("simulate pmt") holds up over random market paths:
    the range of the net withdrawals to expect and how often they fall short of what you need.
    """
    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)
    config = cast(Config, ctx.obj.config)
    pmt = command_config(config, PmtConfig)

    if per_year and len(assumed_returns or pmt.returns or []) > 1:
        raise InputError("--per-year shows a single withdrawal plan, select it with exactly one --return")
    date, assumed_returns, end_date = resolve_plan(portfolio, config, date, assumed_returns, end_date)
    market = _resolve_market(expected_return, volatility)

    tax_csv_data = load_prepaid_tax_data([tax_csv] if tax_csv else config.tax.files, portfolio)
    base = withdrawal_base(portfolio, config, date, tax_rate, tax_csv_data)
    years = horizon_years(date, end_date)
    tax = TaxAssumption(tax_rate, allowance, base.lots)

    if base.start_capital == 0:
        console.print(output.empty_result())
        return

    def course(assumed_return: Percent) -> Any:
        result = prepare_pmt_outlook_per_year(base, date, years, assumed_return, market, tax, paths, seed, minimum_net)
        result.insert(1, 'currency', portfolio.base_currency)
        return output.result_table(result, _table_options(f"Amortization Withdrawal Outlook per Year at {assumed_return:.2f}% Assumed Return", _COURSE_CHARTS))

    console.print(output.introduction(
        f'[bold]Assumptions:[/bold] {paths} random market paths with a real return of {market.expected_return:.2f}% ± {market.volatility:.2f}% p.a., '
        f'starting from {format_money(base.start_capital, portfolio.base_currency, whole=True)} '
        f'and withdrawing until {end_date.strftime("%Y-%m-%d")}.\n'
        '[dim]The plan is recomputed every year from the capital then left, so a bad market lowers the withdrawals instead of '
        'depleting the capital early. P10 and P90 are the 10% and 90% quantiles; all amounts are net of the estimated German tax '
        'and in today\'s purchasing power. Restrictions: one return distribution for the whole capital (lognormal, independent '
        'years), every withdrawal sells the same share of every holding (oldest lots first) and of the cash, which is not kept apart as a buffer, the allowance and tax rate stay constant, future Vorabpauschale and the '
        'nominal taxation of real gains are not modeled.[/dim]'
    ))
    if per_year:
        console.print(*course(assumed_returns[0]))
    else:
        comparison = prepare_pmt_outlook_result(base, years, assumed_returns, market, tax, paths, seed, minimum_net)
        comparison.insert(1, 'currency', portfolio.base_currency)
        _print_comparison(output, comparison, f"Amortization Withdrawal Outlook on {date.strftime('%Y-%m-%d')}", assumed_returns, course)
    if minimum_net is None:
        console.print(output.hint(
            'Pass [command]--minimum-net[/command] with the net amount you need per year to see how often the withdrawals fall short of it.'
        ))
    if config.tax.fund_taxonomy is None:
        console.print(output.hint(FUND_TAXONOMY_HINT))
    console.print(output.text(footer()), style="dim")
