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
from pathlib import Path
from typing import cast, Any, Annotated

import pandas as pd
import typer
from pandera.typing import DataFrame
from pydantic import Field

from pp_terminal.domain.filters import filter_by_security, filter_by_account
from pp_terminal.domain.cost_basis import SellContext, enrich_fifo_lots_per_security, finalize_sell_lots, lots_to_currency, signed_taxable_gain
from pp_terminal.data.tax import load_prepaid_tax_data, fund_exempt_rates
from pp_terminal.domain.sell_strategy import (
    SellStrategy, FixedSharesStrategy, MinTaxStrategy, TargetGrossStrategy, AllocationPreservingStrategy
)
from pp_terminal.domain.allocation import build_category_map
from pp_terminal.exceptions import InputError
from pp_terminal.utils.config import Config, ConfigModel, command_config
from pp_terminal.utils.helper import FUND_TAXONOMY_HINT, footer, format_percent, format_money
from pp_terminal.utils.options import tax_rate_callback
from pp_terminal.output.column_utils import normalize_columns
from pp_terminal.output.strategy import OutputStrategy, Console
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.portfolio import Portfolio, get_security_by_id, resolve_security
from pp_terminal.domain.schemas import Percent, Money, TaxPaidSchema
from pp_terminal.domain.price_freshness import price_freshness
from pp_terminal.output.table_decorator import TableOptions, format_value, price_freshness_formatter
from pp_terminal.commands.metadata import DrillDown, command_metadata

app = typer.Typer()
console = Console()
log = logging.getLogger(__name__)


class ShareSellConfig(ConfigModel):
    min_amount: Annotated[Money, Field(gt=0)] | None = None


_RESULT_COLUMNS = ['securityName', 'isin', 'account', 'date', 'shares', 'currency', 'purchasePrice', 'costBasis',
                   'fees', 'salePrice', 'salePriceDate', 'grossProceeds', 'capitalGain', 'deemedIncome',
                   'exemptRate', 'taxableGain', 'totalTax', 'taxRatio', 'netProceeds', 'accountId', 'securityId']

_PLAN_GROUP = ['accountId', 'securityId']
_PLAN_SUM_COLUMNS = ['shares', 'costBasis', 'fees', 'grossProceeds', 'capitalGain', 'deemedIncome',
                     'taxableGain', 'totalTax', 'netProceeds']
_PLAN_COLUMNS = ['securityName', 'isin', 'account', 'shares', 'currency', 'purchasePrice', 'costBasis',
                 'fees', 'salePrice', 'salePriceDate', 'grossProceeds', 'capitalGain', 'deemedIncome',
                 'taxableGain', 'totalTax', 'taxRatio', 'netProceeds', 'accountId', 'securityId']

# lean plan for the CLI: identity + order + gain/tax outcome; the cost-basis/tax mechanics stay in the per-lot detail
_PLAN_DISPLAY_COLUMNS = ['securityName', 'isin', 'account', 'shares', 'currency', 'salePrice', 'salePriceDate',
                         'grossProceeds', 'capitalGain', 'totalTax', 'taxRatio', 'netProceeds', 'accountId', 'securityId']

_TAX_RATIO = ('totalTax', 'grossProceeds')
_TABLE_HIDDEN_COLUMNS = ('salePriceDate', 'exemptRate', 'accountId', 'securityId')


def tax_ratio(df: pd.DataFrame) -> pd.Series:
    return df['totalTax'] / df['grossProceeds']


def summarize_sell_plan(lots: pd.DataFrame) -> pd.DataFrame:
    """Collapse the per-lot sell rows into one actionable order per account and security."""
    with_class = 'assetClass' in lots.columns
    with_share = 'classShare' in lots.columns
    group = ['assetClass', *_PLAN_GROUP] if with_class else _PLAN_GROUP
    columns = ['assetClass', *_PLAN_COLUMNS] if with_class else list(_PLAN_COLUMNS)
    aggregations: dict[str, str] = dict.fromkeys(_PLAN_SUM_COLUMNS, 'sum')
    for column in ('securityName', 'isin', 'account', 'currency', 'salePrice', 'salePriceDate'):
        aggregations[column] = 'first'  # constant across the lots of an order
    if with_share:
        aggregations['classShare'] = 'first'  # constant across an asset class
        columns = [*columns, 'classShare']
    grouped = lots.assign(weightedCost=lots['purchasePrice'] * lots['shares']).groupby(group, sort=False)
    plan = grouped.agg({**aggregations, 'weightedCost': 'sum'})
    plan['purchasePrice'] = plan['weightedCost'] / plan['shares']
    plan['taxRatio'] = tax_ratio(plan)
    return plan.reset_index()[columns]


def unoffset_losses(lots: pd.DataFrame, tax_rate: Percent) -> pd.DataFrame:
    """Per currency, the losses of the orders that realize a loss overall, which the simulation does not offset
    against the gains of other securities, and the tax the bank's loss pot could save at most by offsetting them."""
    order = [lots['currency'], lots['accountId'], lots['securityId']]
    orders = pd.DataFrame({
        'loss': lots['deemedIncome'] - lots['capitalGain'],
        'taxableLoss': -signed_taxable_gain(lots),
    }).groupby(order, dropna=False).sum()
    losing = orders[orders['taxableLoss'] > 0].groupby(level=0).sum()
    taxes = lots.groupby('currency')['totalTax'].sum().reindex(losing.index, fill_value=0.0)
    result = pd.DataFrame({'loss': losing['loss'], 'taxSaving': (losing['taxableLoss'] * tax_rate / 100).clip(upper=taxes)})
    return result[result['taxSaving'] > 0.005]


def _loss_offset_hint(lots: pd.DataFrame, tax_rate: Percent) -> str | None:
    losses = unoffset_losses(lots, tax_rate)
    if losses.empty:
        return None
    parts = [f'{format_money(row.loss, str(currency))} (up to {format_money(row.taxSaving, str(currency))} less tax)'
             for currency, row in losses.iterrows()]
    return (f'Losses of {", ".join(parts)} are not offset against the gains of other securities, '
            "as your bank's loss pot would do (stock losses only against stock gains).")


def select_fields(result: pd.DataFrame, fields: str) -> list[str]:
    return normalize_columns(fields.split(','), list(result.columns))


def get_today() -> datetime:
    return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)


def _format_share_sell_value(value: Any, column_name: str, row: pd.Series) -> str:
    if column_name in ('classShare', 'taxRatio'):
        return format_percent(value) if isinstance(value, float) else ''
    return format_value(value, column_name, row)


def _validate_sell_arguments(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        security_id: str | None,
        shares: float | None,
        price: Money | None,
        target_net: Money | None,
        target_gross: Money | None,
        taxonomy: str | None,
        min_amount: Money | None
) -> None:
    """Guard the shared entry point (used by CLI and MCP) against incompatible argument combinations."""
    targets = [name for name, value in (("shares", shares), ("target net", target_net), ("target gross", target_gross)) if value is not None]
    if len(targets) > 1:
        raise InputError(f"{' and '.join(targets)} are mutually exclusive")
    if shares is not None and security_id is None:
        raise InputError("shares require a security")
    if price is not None and security_id is None:
        raise InputError("a price requires a security")
    if taxonomy is not None and target_net is None and target_gross is None:
        raise InputError("preserve-allocation requires a target net or gross proceeds amount")
    if min_amount is not None and taxonomy is None:
        raise InputError("a minimum amount requires preserve-allocation (a taxonomy)")


def prepare_share_sell_df(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        portfolio: Portfolio,
        config: Config,
        date: datetime,
        tax_rate: Percent,
        security_id: str | None = None,
        account_id: str | None = None,
        shares: float | None = None,
        price: Money | None = None,
        target_net: Money | None = None,
        target_gross: Money | None = None,
        taxonomy: str | None = None,
        min_amount: Money | None = None,
        tax_csv_data: DataFrame[TaxPaidSchema] | None = None,
) -> pd.DataFrame:
    _validate_sell_arguments(security_id, shares, price, target_net, target_gross, taxonomy, min_amount)

    snapshot = PortfolioSnapshot(portfolio, date)
    holdings = snapshot.shares

    if security_id:
        holdings = holdings.pipe(filter_by_security, security_id=security_id)

    if holdings.empty:
        return pd.DataFrame()

    all_transactions = snapshot.securities_account_transactions  # kept across all accounts so cost_basis can relocate transferred lots

    if account_id:
        # offer only securities with a positive net share balance in the requested account
        # (snapshot.shares already drops zero/negative balances); the cross-account FIFO below still
        # relocates linked-transfer lots, so a security transferred into the account stays sellable
        holdings = holdings.pipe(filter_by_account, account_id=account_id)

    security_ids = holdings.index.get_level_values('securityId').unique()

    latest_prices = snapshot.latest_prices
    missing_prices = [sid for sid in security_ids if sid not in latest_prices.index]
    if missing_prices:
        raise InputError(f"No price data for: {', '.join(missing_prices)}")

    exempt_rates = fund_exempt_rates(portfolio, config.tax.fund_taxonomy, config.tax.exemption_rates)
    result = enrich_fifo_lots_per_security(all_transactions, {
        sec_id: SellContext(snapshot.date, price if price else latest_prices.loc[sec_id], tax_rate, Percent(exempt_rates.get(sec_id, 0.0)), tax_csv_data)
        for sec_id in security_ids
    })
    if result.empty:
        return pd.DataFrame()
    result = lots_to_currency(result, portfolio.exchange_rates, portfolio.base_currency, snapshot.date)

    # enrichment spans all accounts to resolve transfers; keep only lots residing in the requested account
    if account_id:
        result = result.pipe(filter_by_account, account_id=account_id)
        if result.empty:
            return pd.DataFrame()

    category_by_security = _resolve_categories(portfolio, taxonomy, holdings) if taxonomy else None
    strategy = _build_strategy(shares, target_net, target_gross, category_by_security, min_amount)
    result = finalize_sell_lots(strategy.select_lots(result) if strategy is not None else result)
    if isinstance(strategy, AllocationPreservingStrategy) and strategy.excluded_groups:
        log.warning(
            "Asset classes whose entire sale would fall below the %.2f minimum order were left unsold: %s",
            min_amount, ', '.join(strategy.excluded_groups)
        )
    target, proceeds = (target_net, 'netProceeds') if target_net is not None else (target_gross, 'grossProceeds')
    if min_amount and abs(result[proceeds].sum() - target) > 0.05:
        log.warning("With a minimum of %.2f per order the plan yields %.2f instead of the target of %.2f, change the target or the minimum",
                    min_amount, result[proceeds].sum(), target)

    result = result.reset_index()
    result['taxRatio'] = tax_ratio(result)
    security_info = portfolio.securities.reindex(columns=['name', 'isin'])
    result['securityName'] = result['securityId'].map(security_info['name'])
    result['isin'] = result['securityId'].map(security_info['isin'])
    result['account'] = result['accountId'].map(portfolio.securities_accounts['name']).fillna(result['accountId'])
    result['salePriceDate'] = pd.NaT if price else result['securityId'].map(snapshot.latest_price_dates)  # a given price has no date

    columns, sort_keys = _RESULT_COLUMNS, ['securityName', 'date']
    if taxonomy:
        result['assetClass'] = result['securityId'].map(category_by_security).fillna('(unclassified)')
        class_gross = result.groupby('assetClass')['grossProceeds'].transform('sum')
        result['classShare'] = class_gross / result['grossProceeds'].sum()
        columns, sort_keys = ['assetClass', *_RESULT_COLUMNS, 'classShare'], ['assetClass', *sort_keys]

    return result.sort_values(sort_keys)[columns]


def _resolve_categories(portfolio: Portfolio, taxonomy: str, holdings: pd.Series) -> dict[str, str]:
    category_by_security, multi_category = build_category_map(portfolio.taxonomy_assignments, taxonomy)
    held_ids = list(dict.fromkeys(holdings.index.get_level_values('securityId')))
    held = set(held_ids)

    held_multi = [sid for sid in multi_category if sid in held]
    if held_multi:
        log.warning(
            "Securities span multiple categories in '%s'; using the dominant one (allocation may drift): %s",
            taxonomy, _security_names(portfolio, held_multi)
        )

    unmapped = [sid for sid in held_ids if sid not in category_by_security]
    if unmapped:
        log.warning(
            "Securities are not classified in '%s' and are preserved individually rather than within their asset class: %s",
            taxonomy, _security_names(portfolio, unmapped)
        )

    return category_by_security


def _security_names(portfolio: Portfolio, security_ids: list[str]) -> str:
    return ', '.join(sorted(get_security_by_id(portfolio, sid).name for sid in security_ids))


def _sell_scope(portfolio: Portfolio, security_id: str | None, account_id: str | None) -> str:
    scope = ''
    if security_id:
        scope += f' of {get_security_by_id(portfolio, security_id).name}'
    if account_id:
        scope += f' in {portfolio.securities_accounts["name"].get(account_id, account_id)}'
    return scope


def _sell_introduction(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        scope: str,
        price: Money | None,
        shares: float | None,
        target_net: Money | None,
        target_gross: Money | None,
        taxonomy: str | None,
        min_amount: Money | None,
        tax_rate: Percent,
) -> str:
    """Explain which shares get sold and why, adapting to the active selection strategy."""
    price_clause = f'the given price of {price:.2f}' if price is not None else 'the latest price'
    reach, proceeds_word = None, 'proceeds'
    if target_net is not None:
        reach, proceeds_word = f'net [bold]{target_net:.2f}[/bold]', 'net proceeds'
    elif target_gross is not None:
        reach = f'realize [bold]{target_gross:.2f}[/bold] in gross proceeds'

    if reach is not None and taxonomy is not None:
        floor_clause = (f'; orders below {min_amount:.2f} are consolidated onto larger holdings or left unsold'
                        if min_amount is not None else '')
        selection = (
            f'Sells just enough{scope} to {reach} while [bold]holding your '
            f'{taxonomy} allocation steady[/bold]: every asset class sheds the same fraction of its value, '
            f'drawing the least-taxed securities within each class first (FIFO within each){floor_clause}.'
        )
    elif reach is not None:
        selection = (
            f'Sells just enough{scope} to {reach}, taking the '
            f'[bold]least-taxed lots first[/bold] (lowest tax per euro of {proceeds_word}) to keep the tax bill minimal.'
        )
    elif shares is not None:
        selection = (
            f'Sells [bold]{shares:g} shares[/bold]{scope} at {price_clause}, drawing the '
            '[bold]oldest lots first[/bold] (FIFO) — the order gains are realized in.'
        )
    else:
        selection = f'Sells [bold]every share you hold[/bold]{scope} at {price_clause}, realizing all FIFO lots in full.'

    return (
        f'{selection} Each order is taxed at {tax_rate:g}% on its taxable gain over the [bold]FIFO cost basis[/bold], '
        'crediting any Vorabpauschale already paid and netting the losing against the gaining lots of the same security; '
        'losses are [bold]not[/bold] offset across securities and the Sparerpauschbetrag is [bold]not[/bold] applied, '
        'so the tax is an upper bound. [bold]Tax Ratio[/bold] is the share of the gross proceeds '
        'that goes to tax, [bold]Net Proceeds[/bold] is what reaches '
        'your account after fees and tax.'
    )


def _drill_down(drill_down: DrillDown) -> list[str] | None:
    if drill_down.source_path == 'simulate share-sell':
        return _lots_drill_down(drill_down)
    if drill_down.security_id is not None:
        if drill_down.source_path == 'simulate vap':  # the shares held at the end of the year are the ones taxed
            return [drill_down.security_id, '--date', f"{drill_down.source_params['year'].year}-12-31"]
        return [drill_down.security_id]

    is_securities_account = drill_down.account_id in drill_down.portfolio.securities_accounts.index
    return ['--account-id', str(drill_down.account_id)] if is_securities_account else None


def _lots_drill_down(drill_down: DrillDown) -> list[str] | None:
    params = drill_down.source_params
    if not params['summary']:
        return None

    args = [arg for arg in drill_down.source_args if arg != '--summary']  # a flag, it takes no value along
    # a target spreads over all securities, so their lots only add up to it together
    is_targeted = params['target_net'] is not None or params['target_gross'] is not None
    if drill_down.security_id is not None and not is_targeted:
        if params['security_id'] is None:
            args = [drill_down.security_id, *args]
        account_id = drill_down.row.get('accountId')
        # a number of shares is taken from all accounts, so only their lots together add up to it
        if pd.notna(account_id) and params['account_id'] is None and params['shares'] is None:
            args += ['--account-id', str(account_id)]
    return [*args, '--lots']


@app.command(name="share-sell")
@command_metadata(mnemonic='SELL', title='Share sale', menu_position=6, drill_down=_drill_down)
def simulate_share_sell(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        ctx: typer.Context,
        security_id: Annotated[str | None, typer.Argument(help="Security ID, ISIN or WKN (defaults to all securities)")] = None,
        account_id: Annotated[str | None, typer.Option("--account-id", "-a", help="Securities account ID (defaults to all accounts)")] = None,
        date: Annotated[datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Sale date (defaults to today)")] = None,
        tax_rate: Annotated[Percent, typer.Option(help="Your personal tax rate", min=0, max=100, callback=tax_rate_callback)] = None,  # type: ignore
        shares: Annotated[float | None, typer.Option(help="Number of shares to sell (only with --security-id)", min=0.0001)] = None,
        price: Annotated[Money | None, typer.Option(help="Sale price per share (only with --security-id)", min=0.0001)] = None,
        target_net: Annotated[Money | None, typer.Option("--target-net", help="Target net proceeds to realize (minimizes taxes)", min=0.01)] = None,
        target_gross: Annotated[Money | None, typer.Option("--target-gross", help="Target gross proceeds to realize (matches 'simulate pmt' grossPerYear); least-taxed lots first, or allocation-preserving with a taxonomy", min=0.01)] = None,
        taxonomy: Annotated[str | None, typer.Option("--preserve-allocation", metavar="TAXONOMY", help="Preserve the asset allocation while reaching --target-net/--target-gross using this taxonomy's classes; defaults to config")] = None,
        min_amount: Annotated[Money | None, typer.Option("--min-amount", help="Minimum gross size per sell order; small holdings consolidate within their class or stay unsold (preserve-allocation only); defaults to config", min=0.01)] = None,
        summary: Annotated[bool, typer.Option("--summary/--lots", help="Aggregate the FIFO lots into one order per account and security (an actionable sell plan) or list every lot")] = True,
        fields: Annotated[str | None, typer.Option(help="Comma-separated columns to show, an unknown one lists all available")] = None,
        tax_csv: Annotated[Path | None, typer.Option(help="CSV file with the Vorabpauschale already taxed per share, in the base currency")] = None
) -> None:
    """
    Simulate selling shares: calculate fees, taxes and net proceeds.
    Uses FIFO cost basis and accounts for taxes already paid.
    """
    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)
    config = cast(Config, ctx.obj.config)

    # fall back to the globally configured taxonomy so a target-net/target-gross run preserves the
    # allocation without repeating --preserve-allocation; it has no effect (and no cost) without a target
    if taxonomy is None and (target_net is not None or target_gross is not None):
        taxonomy = config.taxonomy
    # the order floor only makes sense while preserving an allocation, so pull it from config only then
    if min_amount is None and taxonomy is not None:
        min_amount = command_config(config, ShareSellConfig).min_amount

    if security_id:
        security_id = resolve_security(portfolio, security_id)

    if date is None:
        date = get_today()

    tax_files = [tax_csv] if tax_csv else config.tax.files
    tax_csv_data = load_prepaid_tax_data(tax_files, portfolio)

    result = prepare_share_sell_df(
        portfolio, config, date, tax_rate,
        security_id, account_id, shares, price, target_net, target_gross, taxonomy, min_amount, tax_csv_data
    )

    if result.empty:
        console.print(output.empty_result())
        return

    loss_offset_hint = _loss_offset_hint(result, tax_rate)

    if summary:
        result = summarize_sell_plan(result)
        lead = ['assetClass'] if 'assetClass' in result.columns else []
        trail = ['classShare'] if 'classShare' in result.columns else []
        result = result[lead + _PLAN_DISPLAY_COLUMNS + trail]

    title = "Share Sale Plan" if summary else "Share Sale Simulation"
    key = [column for column in ('securityId', 'accountId', 'date') if column in result.columns]
    result.index = pd.Index(list(result[key].itertuples(index=False, name=None)), tupleize_cols=False)  # identifies the rows also without these fields
    freshness = {} if price else {'salePrice': price_freshness(result['salePriceDate'], date)}  # a given price is not stale
    requested = [column.strip().lower() for column in fields.split(',')] if fields is not None else []
    if fields is not None:
        result = result[select_fields(result, fields)]

    console.print(output.introduction(_sell_introduction(
        _sell_scope(portfolio, security_id, account_id), price, shares, target_net, target_gross, taxonomy, min_amount, tax_rate
    )))
    console.print(*output.result_table(
        result,
        TableOptions(title=f"{title} on {date.strftime('%Y-%m-%d')}", show_index=False, show_total=True,
                     keep_columns=tuple(result.columns) if fields is not None else (),
                     table_hidden_columns=tuple(column for column in _TABLE_HIDDEN_COLUMNS if column.lower() not in requested),
                     value_formatter=price_freshness_formatter(_format_share_sell_value, freshness),
                     non_summable_columns=('classShare', 'taxRatio'),
                     ratio_columns={'taxRatio': _TAX_RATIO} if set(_TAX_RATIO) <= set(result.columns) else {})
    ))

    if loss_offset_hint:
        console.print(output.hint(loss_offset_hint))
    if config.tax.fund_taxonomy is None:
        console.print(output.hint(FUND_TAXONOMY_HINT))
    if len(currencies := set(result['currency'])) > 1:
        console.print(output.warning(f"Values in other currencies than {portfolio.base_currency} are added up without conversion: "
                                     f"{', '.join(sorted(currencies - {portfolio.base_currency}))}"))
    console.print(output.text(footer()), style="dim")


def _build_strategy(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        shares: float | None,
        target_net: Money | None,
        target_gross: Money | None,
        category_by_security: dict[str, str] | None,
        min_amount: Money | None
) -> SellStrategy | None:
    if shares is not None:
        return FixedSharesStrategy(shares)
    if target_gross is not None:
        if category_by_security is not None:
            return AllocationPreservingStrategy(
                category_by_security=category_by_security, min_amount=min_amount, target_gross=target_gross
            )
        return TargetGrossStrategy(target_gross)
    if target_net is not None:
        if category_by_security is not None:
            return AllocationPreservingStrategy(target_net, category_by_security, min_amount)
        return MinTaxStrategy(target_net)
    return None
