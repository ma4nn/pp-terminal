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

from datetime import datetime, date as DateType
import logging
from pathlib import Path
from typing import Any, NamedTuple, cast, Annotated

import numpy as np
import pandas as pd
import typer
from pandera.typing import DataFrame
from pydantic import Field

from pp_terminal.domain.filters import filter_other_currencies, retired_row_labels
from pp_terminal.data.tax import fund_exempt_rates, load_prepaid_tax_data
from pp_terminal.domain.allocation import build_category_map
from pp_terminal.domain.amortization import amortization_factor, taxable_gains
from pp_terminal.domain.cost_basis import SellContext, enrich_fifo_lots_per_security, lots_to_currency
from pp_terminal.domain.portfolio import Portfolio, get_security_by_id
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import Money, Percent, TaxLotSellSchema, TaxPaidSchema
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import OutputStrategy, Console
from pp_terminal.output.table_decorator import TableOptions, format_value
from pp_terminal.utils.config import Config, ConfigModel, command_config
from pp_terminal.utils.helper import FUND_TAXONOMY_HINT, footer
from pp_terminal.utils.options import tax_rate_callback, allowance_callback
from pp_terminal.commands.metadata import command_metadata

app = typer.Typer()
console = Console()
log = logging.getLogger(__name__)


AssumedReturn = Annotated[float, Field(ge=0, le=100)]
MarketReturn = Annotated[float, Field(ge=-99, le=100)]
Volatility = Annotated[float, Field(ge=0, le=100)]


class PmtConfig(ConfigModel):
    returns: list[AssumedReturn | dict[str, AssumedReturn]] | None = None
    end_date: DateType | None = None
    expected_return: MarketReturn | None = None
    volatility: Volatility | None = None
    minimum_net: Annotated[float, Field(ge=0)] | None = None


class WithdrawalBase(NamedTuple):
    start_capital: Money
    lots: DataFrame[TaxLotSellSchema]  # of the securities held

_RESULT_COLUMNS = ['assumedReturn', 'startCapital', 'currency', 'grossPerYear', 'grossRate', 'netPerYear', 'netPerMonth', 'netRate']

# Money and Percent are both plain floats, so the currency column would otherwise put a symbol on the rates too
_PERCENT_COLUMNS = frozenset({'assumedReturn', 'grossRate', 'netRate'})

# reserved key in a per-category returns table that sets the rate for every category not listed explicitly
DEFAULT_RETURN_KEY = '*'


def split_return_scenario(scenario: dict[str, float]) -> tuple[float | None, dict[str, float]]:
    """Splits a per-category returns table into its default rate (the reserved '*' key, if any) and the explicit per-category overrides."""
    overrides = {category: rate for category, rate in scenario.items() if category != DEFAULT_RETURN_KEY}
    return scenario.get(DEFAULT_RETURN_KEY), overrides


def horizon_years(date: datetime, end_date: datetime) -> float:
    years = (end_date - date).days / 365.25
    if years <= 0:
        raise InputError("The end date must be after the snapshot date")
    return years


def _security_categories(portfolio: Portfolio, values: pd.Series, taxonomy: str) -> pd.Index:
    category_by_security, multi_category = build_category_map(portfolio.taxonomy_assignments, taxonomy)
    held_multi = [sid for sid in multi_category if sid in values.index]
    if held_multi:
        log.warning(
            "Securities span multiple categories in '%s'; using the dominant one: %s",
            taxonomy, _security_names(portfolio, held_multi)
        )

    categories = values.index.map(category_by_security)
    unmapped = [str(sid) for sid in values.index[categories.isna()]]
    if unmapped:
        log.warning(
            "Securities are not classified in '%s' and contribute a 0%% return: %s",
            taxonomy, _security_names(portfolio, unmapped)
        )

    return categories


def _security_names(portfolio: Portfolio, security_ids: list[str]) -> str:
    return ', '.join(sorted(get_security_by_id(portfolio, sid).name for sid in security_ids))


def _account_names(portfolio: Portfolio, account_ids: list[str]) -> str:
    names = portfolio.deposit_accounts['name']
    return ', '.join(sorted(str(names.get(account_id, account_id)) for account_id in account_ids))


def _account_categories(portfolio: Portfolio, balances: pd.Series, taxonomy: str) -> pd.Index:
    category_by_account, multi_category = build_category_map(portfolio.taxonomy_assignments, taxonomy, item_type='account')
    if multi_category:
        log.warning(
            "Accounts span multiple categories in '%s'; using the dominant one: %s",
            taxonomy, _account_names(portfolio, multi_category)
        )

    categories = balances.index.map(category_by_account)
    unmapped = [str(account_id) for account_id in balances.index[categories.isna()]]
    if unmapped:
        log.warning(
            "Deposit accounts are not classified in '%s' and contribute a 0%% return: %s",
            taxonomy, _account_names(portfolio, unmapped)
        )

    return categories


def _exclude_retired_accounts[AccountIndexed: (pd.Series, pd.DataFrame)](data: AccountIndexed, accounts: pd.DataFrame) -> AccountIndexed:
    """Drops the rows held in a retired account, which no longer backs a withdrawal."""
    retired = retired_row_labels(accounts)
    if not retired:
        return data
    return data[~data.index.get_level_values('accountId').isin(retired)]


def _active_account_balances(snapshot: PortfolioSnapshot) -> pd.Series:
    return _exclude_retired_accounts(snapshot.in_base_currency(snapshot.balances), snapshot.portfolio.deposit_accounts)


def _active_holdings(snapshot: PortfolioSnapshot) -> pd.Series:
    return _exclude_retired_accounts(snapshot.shares, snapshot.portfolio.securities_accounts)


def _active_security_values(snapshot: PortfolioSnapshot) -> pd.Series:
    return _exclude_retired_accounts(snapshot.in_base_currency(snapshot.values), snapshot.portfolio.securities_accounts)


def blended_return_from_allocation(portfolio: Portfolio, date: datetime, taxonomy: str, returns_by_category: dict[str, float]) -> Percent:
    """Weighted average of the configured per-category real returns over the taxonomy's current allocation,
    covering both securities and deposit accounts; categories without a configured rate fall back to the
    '*' default (if set), and items unclassified in the taxonomy weigh in at 0%."""
    default_return, category_overrides = split_return_scenario(returns_by_category)
    snapshot = PortfolioSnapshot(portfolio, date)
    security_values = _active_security_values(snapshot).groupby('securityId').sum()
    account_values = _active_account_balances(snapshot).groupby('accountId').sum()

    total = security_values.sum() + account_values.sum()
    if total <= 0:
        raise InputError("The portfolio has no positive value to derive a return from")

    category_values = pd.concat([
        security_values.groupby(_security_categories(portfolio, security_values, taxonomy)).sum(),
        account_values.groupby(_account_categories(portfolio, account_values, taxonomy)).sum(),
    ]).groupby(level=0).sum()
    category_returns = pd.Series({str(category): category_overrides.get(str(category), default_return) for category in category_values.index}, dtype='float64')
    missing = sorted(category_returns[category_returns.isna()].index)
    if missing:
        log.warning("No return configured for taxonomy categories, assuming 0%%: %s", ', '.join(missing))

    return Percent(float((category_values * category_returns.fillna(0.0)).sum() / total))


def resolve_return_scenarios(
        portfolio: Portfolio, taxonomy: str | None, date: datetime, scenarios: list[float | dict[str, float]]
) -> list[Percent]:
    """One assumed return per configured scenario: a fixed rate is taken as is, a per-category
    map is blended over the current allocation (which requires a configured taxonomy)."""
    resolved: list[Percent] = []
    for scenario in scenarios:
        if isinstance(scenario, dict):
            if not taxonomy:
                raise InputError("A per-category 'returns' entry requires the 'taxonomy' setting")
            resolved.append(blended_return_from_allocation(portfolio, date, taxonomy, scenario))
        else:
            resolved.append(Percent(scenario))
    return resolved


def _held_lots(
        snapshot: PortfolioSnapshot,
        tax_rate: Percent,
        exempt_rates: pd.Series,
        tax_csv_data: DataFrame[TaxPaidSchema] | None
) -> DataFrame[TaxLotSellSchema]:
    """The FIFO lots of the securities held in active accounts, as if sold today."""
    holdings = _active_holdings(snapshot)
    if holdings.empty:
        return TaxLotSellSchema.empty()

    latest_prices = snapshot.latest_prices
    missing_prices = [sid for sid in holdings.index.get_level_values('securityId').unique() if sid not in latest_prices.index]
    if missing_prices:
        raise InputError(f"No price data for: {', '.join(missing_prices)}")

    lots = enrich_fifo_lots_per_security(snapshot.securities_account_transactions, {
        security_id: SellContext(snapshot.date, latest_prices.loc[security_id], tax_rate, Percent(exempt_rates.get(security_id, 0.0)), tax_csv_data)
        for security_id in holdings.index.get_level_values('securityId').unique()
    })
    lots = lots_to_currency(lots, snapshot.portfolio.exchange_rates, snapshot.portfolio.base_currency, snapshot.date)
    return cast(DataFrame[TaxLotSellSchema], _exclude_retired_accounts(lots, snapshot.portfolio.securities_accounts))


def _warn_about_foreign_currencies(portfolio: Portfolio, security_values: pd.Series, balances: pd.Series) -> None:
    values = pd.concat([security_values.droplevel('accountId'), balances])
    foreign = filter_other_currencies(values, portfolio.base_currency).index.get_level_values(0).unique()
    if not foreign.empty:
        names = pd.concat([portfolio.securities['name'], portfolio.deposit_accounts['name']])
        log.warning("Values in other currencies than %s are added up without conversion: %s", portfolio.base_currency, ', '.join(sorted(names[foreign].astype(str))))


def withdrawal_base(
        portfolio: Portfolio,
        config: Config,
        date: datetime,
        tax_rate: Percent,
        tax_csv_data: DataFrame[TaxPaidSchema] | None = None,
) -> WithdrawalBase:
    snapshot = PortfolioSnapshot(portfolio, date)
    exempt_rates = fund_exempt_rates(portfolio, config.tax.fund_taxonomy, config.tax.exemption_rates)
    lots = _held_lots(snapshot, tax_rate, exempt_rates, tax_csv_data)
    market_value = lots['grossProceeds'].sum()
    balances = _active_account_balances(snapshot)
    cash = Money(balances.sum())
    _warn_about_foreign_currencies(portfolio, _active_security_values(snapshot), balances)

    start_capital = market_value + cash
    if start_capital < 0 or (start_capital == 0 and market_value != 0):
        raise InputError("Negative cash balances cancel out the securities value, nothing left to withdraw")

    return WithdrawalBase(Money(start_capital), lots)


def prepare_pmt_result(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        portfolio: Portfolio,
        config: Config,
        date: datetime,
        tax_rate: Percent,
        assumed_returns: list[Percent],
        end_date: datetime,
        tax_csv_data: DataFrame[TaxPaidSchema] | None = None,
        allowance: Money | None = None,
) -> pd.DataFrame:
    if not assumed_returns:
        return pd.DataFrame()

    years = horizon_years(date, end_date)
    effective_allowance = allowance if allowance is not None else config.tax.allowance

    start_capital, lots = withdrawal_base(portfolio, config, date, tax_rate, tax_csv_data)
    if start_capital == 0:
        return pd.DataFrame()

    rows = []
    for assumed_return in assumed_returns:
        factor = amortization_factor(assumed_return / 100, years)
        gross = start_capital * factor
        taxable_gain = taxable_gains(lots, start_capital, np.array([factor]), np.array([[gross]]))[0, 0]
        tax = max(taxable_gain - effective_allowance, 0) * tax_rate / 100
        net = gross - tax
        rows.append({
            'assumedReturn': Percent(assumed_return),
            'currency': portfolio.base_currency,
            'grossPerYear': Money(gross),
            'grossRate': Percent(gross / start_capital * 100),
            'netPerYear': Money(net),
            'netPerMonth': Money(net / 12),
            'netRate': Percent(net / start_capital * 100),
            'startCapital': Money(start_capital),  # constant per run, but the only way it reaches csv/json output
        })

    return pd.DataFrame(rows)[_RESULT_COLUMNS]


def format_rate(value: Any, column_name: str, row: pd.Series) -> str:
    if pd.isna(value):
        value = 0.0  # the table blanks out zeros, but a 0% plan or a shortfall rate of zero is worth showing
    return format_value(value, column_name, row.drop('currency', errors='ignore'))


def _format_value(value: Any, column_name: str, row: pd.Series) -> str:
    if column_name in _PERCENT_COLUMNS:
        return format_rate(value, column_name, row)
    return format_value(value, column_name, row)


def _next_step_hint(gross: Money | None, cash: Money, gross_rate: Percent | None) -> str:
    if gross is None:
        hint = ('Pick a row and run [command]simulate share-sell --target-gross <grossPerYear>[/command] '
                'to turn that row\'s gross withdrawal into a concrete sell plan per security (its real tax and net follow).')
        if cash > 0:
            hint += ' You may fund part of it from cash, lowering [command]--target-gross[/command] by that amount.'
        return hint

    if cash <= 0:
        return (f'Run [command]simulate share-sell --target-gross {gross:.2f}[/command] '
                'to turn this year\'s gross withdrawal into a concrete sell plan per security (its real tax and net follow).')

    # proportional (plan-consistent) split: draw this year's withdrawal rate from cash too, the rest from securities
    cash_draw = min(cash * (gross_rate or Percent(0)) / 100, gross)
    from_securities = gross - cash_draw
    if from_securities <= 0:
        return (f'Fund the full {gross:.2f} from your cash balance of {cash:.2f} — '
                'no securities need to be sold this year.')

    return (
        f'Plan-consistent split: spend {cash_draw:.2f} from your cash balance of {cash:.2f}, then run '
        f'[command]simulate share-sell --target-gross {from_securities:.2f}[/command] to raise the rest by selling securities. '
        'Drawing more from cash than this is your bad-year buffer — refill it in good years.'
    )


def _parse_end_date(value: str) -> datetime:
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d")
    except ValueError as error:
        raise typer.BadParameter(f"{value} is not a date in the format YYYY-MM-DD") from error


def end_date_callback(ctx: typer.Context, param: typer.CallbackParam, value: datetime | None) -> datetime | None:  # pylint: disable=unused-argument
    end_date = command_config(ctx.obj.config, PmtConfig).end_date
    return value if value is not None or end_date is None else datetime.combine(end_date, datetime.min.time())


def resolve_plan(
        portfolio: Portfolio,
        config: Config,
        date: datetime | None,
        assumed_returns: list[Percent] | None,
        end_date: datetime | None,
) -> tuple[datetime, list[Percent], datetime]:
    pmt = command_config(config, PmtConfig)

    if date is None:
        date = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    if not assumed_returns:
        assumed_returns = resolve_return_scenarios(portfolio, config.taxonomy, date, pmt.returns or [])
    if not assumed_returns:
        assumed_returns = [Percent(typer.prompt("Expected Annual Real Return (%)", type=AssumedReturn))]
    if end_date is None:
        end_date = typer.prompt("End Date (YYYY-MM-DD)", value_proc=_parse_end_date)

    return date, assumed_returns, cast(datetime, end_date)


@app.command(name="pmt")
@command_metadata(mnemonic='PMT', title='Withdrawal plan', menu_position=7)
def simulate_pmt(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        ctx: typer.Context,
        assumed_returns: Annotated[list[Percent] | None, typer.Option("--return", min=0, max=100, help="Expected annual real return in percent; repeat the option to compare several rates (defaults to config)")] = None,
        end_date: Annotated[datetime | None, typer.Option("--end-date", formats=["%Y-%m-%d"], help="Date by which the capital should be depleted (defaults to config)", callback=end_date_callback)] = None,
        date: Annotated[datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Snapshot date (defaults to today)")] = None,
        tax_rate: Annotated[Percent, typer.Option(help="Your personal tax rate", min=0, max=100, callback=tax_rate_callback)] = None,  # type: ignore
        allowance: Annotated[Money, typer.Option("--allowance", help="Sparerpauschbetrag still available this year", min=0, callback=allowance_callback)] = None,  # type: ignore
        tax_csv: Annotated[Path | None, typer.Option(help="CSV file with the Vorabpauschale already taxed per share, in the base currency")] = None
) -> None:
    """
    Simulate an amortization withdrawal (annuity, "ARVA"): the net amount to spend this year so that
    the portfolio reaches zero by the given end date at the assumed real return. Recompute yearly.
    """
    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)
    config = cast(Config, ctx.obj.config)

    date, assumed_returns, end_date = resolve_plan(portfolio, config, date, assumed_returns, end_date)

    tax_files = [tax_csv] if tax_csv else config.tax.files
    tax_csv_data = load_prepaid_tax_data(tax_files, portfolio)

    result = prepare_pmt_result(portfolio, config, date, tax_rate, assumed_returns, end_date, tax_csv_data, allowance)

    if result.empty:
        console.print(output.empty_result())
        return

    rate_clause = (f'a constant real return of {assumed_returns[0]:.2f}% p.a.'
                   if len(assumed_returns) == 1 else 'the constant real return assumed per row.')
    console.print(output.introduction(
        f'Withdrawing the [bold]gross[/bold] amount at the start of each year runs the portfolio down to zero '
        f'by {end_date.strftime("%Y-%m-%d")} ({round(horizon_years(date, end_date) * 12)} months left) at {rate_clause} '
        f'The [bold]net[/bold] amount is what is left to spend after an [bold]estimated[/bold] German tax on the drawn gain '
        f'(up to {allowance:.2f} Sparerpauschbetrag applied). All amounts are in today\'s purchasing power.\n'
        '[dim]Restrictions: the tax (and hence net) assumes that the same share of every holding and of the cash is sold, oldest lots first (FIFO) — '
        'run [command]simulate share-sell[/command] to plan the orders, matching this row\'s gross '
        'with [command]--target-gross[/command] (or its net with [command]--target-net[/command]). Cash is included at par; future '
        'Vorabpauschale and the nominal taxation of real gains are not modeled.[/dim]'
    ))
    console.print(*output.result_table(
        result,
        TableOptions(title=f"Amortization Withdrawal on {date.strftime('%Y-%m-%d')}", show_index=False, show_total=False,
                     value_formatter=_format_value, keep_columns=('assumedReturn',))
    ))

    cash = Money(_active_account_balances(PortfolioSnapshot(portfolio, date)).sum())
    single = result.iloc[0] if len(result) == 1 else None
    gross = Money(single['grossPerYear']) if single is not None else None
    gross_rate = Percent(single['grossRate']) if single is not None else None
    console.print(output.hint(_next_step_hint(gross, cash, gross_rate)))
    console.print(output.hint(
        'Recompute yearly with the actual balance and the remaining horizon — '
        'lower realized returns shrink the next amount instead of causing ruin.'
    ))
    console.print(output.hint(
        'Run [command]simulate pmt-outlook[/command] to see how this plan holds up over random market paths.'
    ))
    if config.tax.fund_taxonomy is None:
        console.print(output.hint(FUND_TAXONOMY_HINT))
    console.print(output.text(footer()), style="dim")
