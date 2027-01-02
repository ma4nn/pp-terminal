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

import logging
from datetime import datetime
from functools import partial
from typing import Annotated, cast

import typer
import pandas as pd
from pp_terminal.domain.filters import clean_for_display, pivot_taxonomy_columns, retired_row_labels
from pp_terminal.data.tax import fund_exempt_rates
from pp_terminal.domain.cost_basis import summarize_lots_by_security
from pp_terminal.domain.vap import calculate_vap_by_security
from pp_terminal.output.column_utils import normalize_columns
from pp_terminal.utils.config import Config, ConfigModel, command_config
from pp_terminal.utils.helper import footer, now_if_unset
from pp_terminal.output.strategy import OutputStrategy, Console
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.price_freshness import price_freshness
from pp_terminal.domain.price_trend import price_trend
from pp_terminal.output.table_decorator import TableOptions, Unit, attribute_units, price_freshness_formatter
from pp_terminal.commands.message_column import messages_renderer
from pp_terminal.validation.engine import validate_securities
from pp_terminal.commands.metadata import command_metadata

app = typer.Typer()
console = Console()
log = logging.getLogger(__name__)


class ViewSecuritiesConfig(ConfigModel):
    fields: list[str] | None = None


def prepare_securities_df(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    portfolio: Portfolio,
    config: Config,
    output: OutputStrategy,
    by: datetime,
    include_inactive: bool = False,
    in_stock: bool = False
) -> pd.DataFrame:
    securities = portfolio.securities
    snapshot = PortfolioSnapshot(portfolio, by)
    shares = snapshot.shares

    df = securities.reset_index()

    if not shares.empty:
        shares_by_security = shares.groupby('securityId').sum()
        df = df.merge(shares_by_security, left_on='securityId', right_index=True, how='left', validate='one_to_one')
        df['shares'] = df['shares'].fillna(0.0)
    else:
        df['shares'] = 0.0

    latest_prices = pd.DataFrame({'latestPrice': snapshot.latest_prices, 'latestPriceDate': snapshot.latest_price_dates})
    df = df.merge(latest_prices, left_on='securityId', right_index=True, how='left')
    df['priceTrend'] = df['securityId'].map(price_trend(snapshot.prices, by))

    if not include_inactive and 'isRetired' in df.columns:
        df = df[~df['isRetired']]

    if in_stock:
        df = df[df['shares'] > 0]

    validation_results = validate_securities(portfolio, snapshot, config)
    df['messages'] = df['securityId'].map(partial(messages_renderer(validation_results, output),
                                                  column_names={uuid: attribute.column for uuid, attribute in portfolio.security_attributes.items()}))

    df = df.merge(summarize_lots_by_security(snapshot.securities_account_transactions), left_on='securityId', right_index=True, how='left')
    df['costBasis'] = df['costBasis'].fillna(0.0)
    df['oldestPurchaseDate'] = df['oldestPurchaseDate'].dt.normalize()

    df['marketValue'] = df['latestPrice'] * df['shares']
    df['unrealizedGains'] = df['marketValue'] - df['costBasis']

    vap_by_security = calculate_vap_by_security(
        portfolio,
        by.year,
        config.tax.rate,
        fund_exempt_rates(portfolio, config.tax.fund_taxonomy, config.tax.exemption_rates)
    )
    df['vap'] = df['securityId'].map(vap_by_security) if not vap_by_security.empty else None

    df = df.pipe(pivot_taxonomy_columns, portfolio.taxonomy_assignments, 'securityId', 'security')
    return df.pipe(clean_for_display, portfolio.security_attributes)


def available_fields(portfolio: Portfolio, config: Config, output: OutputStrategy) -> list[str]:
    return list(prepare_securities_df(portfolio, config, output, datetime.now(), include_inactive=True).columns)


def _configured_fields(ctx: typer.Context, param: typer.CallbackParam, value: str | None) -> str | None:  # pylint: disable=unused-argument
    return value if value is not None else ','.join(command_config(ctx.obj.config, ViewSecuritiesConfig).fields or []) or None


@app.command(name="securities")
@command_metadata(mnemonic='SEC', title='Securities', menu_position=1, available_fields=available_fields)
def print_securities(  # pylint: disable=too-many-locals
    ctx: typer.Context,
    by: Annotated[datetime | None, typer.Option(callback=now_if_unset, help="Date of the market values (defaults to today)", show_default=False)] = None,
    inactive: Annotated[bool, typer.Option("--inactive", help="Include retired (inactive) securities")] = False,
    in_stock: bool = False,
    fields: Annotated[str | None, typer.Option(callback=_configured_fields)] = None
) -> None:
    """Show a detailed table with all securities."""
    by = now_if_unset(by)

    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)
    config = cast(Config, ctx.obj.config)

    requested_by_user = fields is not None
    if fields is None:
        fields = 'SecurityId,Name,Wkn,Currency,Shares,Messages'

    df = prepare_securities_df(portfolio, config, output, by, inactive, in_stock)

    uuid_to_name = {uuid: attr.column for uuid, attr in portfolio.security_attributes.items()}
    requested_columns = [uuid_to_name.get(col.strip(), col.strip()) for col in fields.split(',')]
    selected_columns = normalize_columns(requested_columns, list(df.columns))
    if 'securityId' not in selected_columns:  # identifies the row for the drill-down, not part of the output
        df = df.set_index('securityId')

    is_summable = df['currency'].nunique() <= 1  # values in several currencies cannot be added up
    retired_ids = retired_row_labels(df)
    freshness = price_freshness(df['latestPriceDate'], by)  # in the tables marks the latest price instead of its date
    df = df[selected_columns]

    if 'isRetired' in df.columns and 'isRetired' not in fields:
        df = df.drop(columns=['isRetired'])

    df = df.sort_values(by='name') if 'name' in df.columns else df

    console.print(*output.result_table(
        df, TableOptions(
            title=f"{'All ' if inactive else 'Active '}Securities",
            caption=f"{len(df)} entries per {by.strftime("%Y-%m-%d")}",
            keep_columns=tuple(df.columns) if requested_by_user else (),
            show_index=False,
            show_total=is_summable,
            table_hidden_columns=() if requested_by_user else ('securityId',),
            row_key=('securityId',),
            value_formatter=price_freshness_formatter({'latestPrice': freshness}),
            units={'shares': Unit.SHARES, 'latestPrice': Unit.PRICE, 'oldestPurchaseDate': Unit.DATE, **attribute_units(portfolio.security_attributes)},
            dimmed_rows=retired_ids
        )
    ))
    if not is_summable:
        console.print(output.hint('No total, as the listed securities have several currencies.'))
    console.print(output.text(footer()), style="dim")
