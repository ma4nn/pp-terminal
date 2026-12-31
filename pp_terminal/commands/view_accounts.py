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
# pylint: disable=duplicate-code

import logging
from datetime import datetime
from typing import Annotated, cast

import pandas as pd
import typer

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.output.column_utils import normalize_columns
from pp_terminal.domain.filters import clean_for_display, unstack_column_by_currency, pivot_taxonomy_columns, retired_row_labels, \
    filter_not_retired
from pp_terminal.utils.helper import footer, now_if_unset
from pp_terminal.output.strategy import OutputStrategy, Console
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import AccountType
from pp_terminal.output.table_decorator import TableOptions, attribute_value_formatter, non_summable_attribute_columns
from pp_terminal.commands.message_column import messages_renderer
from pp_terminal.validation.engine import validate_accounts
from pp_terminal.utils.config import Config, ConfigModel, command_config
from pp_terminal.commands.metadata import command_metadata

app = typer.Typer()
console = Console()
log = logging.getLogger(__name__)


class ViewAccountsConfig(ConfigModel):
    fields: list[str] | None = None


def _prepare_df_for_display(
    df: pd.DataFrame,
    selected_columns_preunstack: list[str],
    snapshot: PortfolioSnapshot,
    unstack_balance: bool
) -> pd.DataFrame:
    """Prepare DataFrame for display with optional balance unstacking."""
    if unstack_balance:
        cols_before_unstack = set(df.columns)
        df = df.pipe(unstack_column_by_currency, column='balance', base_currency=snapshot.portfolio.base_currency)
        currency_cols = [col for col in df.columns if col not in cols_before_unstack]
    else:
        currency_cols = []

    df = df.reset_index()

    selected_fields = []
    for col in selected_columns_preunstack:
        if col == 'balance' and currency_cols:
            selected_fields.extend(currency_cols)
        elif col in df.columns:
            selected_fields.append(col)

    return df.set_index('accountId')[[field for field in selected_fields if field != 'accountId']]  # identifies the row also if not shown


def _pad_accounts_without_entries(sums: pd.Series, accounts: pd.DataFrame, base_currency: str) -> pd.Series:
    """Add zero rows for accounts that have no transactions or no open positions at all."""
    missing = accounts.index.difference(sums.index.get_level_values('accountId'))
    if missing.empty:
        return sums

    zeros = pd.Series(0.0, name=sums.name, index=pd.MultiIndex.from_arrays(
        [missing, accounts.loc[missing, 'currency'].fillna(base_currency)],
        names=['accountId', 'currency']
    ))

    return pd.concat([sums, zeros])


def _merge_accounts_with_sums(accounts: pd.DataFrame, sums: pd.Series, base_currency: str, include_inactive: bool) -> pd.DataFrame:
    if not include_inactive:
        accounts = accounts.pipe(filter_not_retired)
        sums = sums[sums.index.get_level_values('accountId').isin(accounts.index)]

    merged = (pd.merge(accounts, _pad_accounts_without_entries(sums, accounts, base_currency),
                       left_index=True, right_on='accountId', how="right", validate='one_to_many')
              .sort_values(by='balance'))

    # Drop columns that are not useful for display
    cols_to_drop = [col for col in merged.columns if col in ['referenceAccount', 'isRetired']]
    if cols_to_drop:
        merged = merged.drop(columns=cols_to_drop)
    return merged


def calculate_deposit_accounts_sum(snapshot: PortfolioSnapshot, include_inactive: bool = False) -> pd.DataFrame:
    return _merge_accounts_with_sums(snapshot.portfolio.deposit_accounts, snapshot.balances,
                                     snapshot.portfolio.base_currency, include_inactive)


def calculate_securities_accounts_sum(snapshot: PortfolioSnapshot, include_inactive: bool = False) -> pd.DataFrame:
    return _merge_accounts_with_sums(snapshot.portfolio.securities_accounts,
                                     snapshot.values.groupby(['accountId', 'currency']).sum(),
                                     snapshot.portfolio.base_currency, include_inactive)


def prepare_accounts_df(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    portfolio: Portfolio,
    config: Config,
    output: OutputStrategy,
    by: datetime,
    account_type: AccountType | None = None,
    include_inactive: bool = False,
    with_balance_only: bool = False
) -> pd.DataFrame:
    snapshot = PortfolioSnapshot(portfolio, by)

    df1 = None
    if account_type == AccountType.DEPOSIT or account_type is None:
        df1 = calculate_deposit_accounts_sum(snapshot, include_inactive)

    df2 = None
    if account_type == AccountType.SECURITIES or account_type is None:
        df2 = calculate_securities_accounts_sum(snapshot, include_inactive)

    df = pd.concat([df1, df2])
    if with_balance_only:
        df = df[df['balance'].round(2) != 0]

    validation_results = validate_accounts(portfolio, snapshot, config)
    render = messages_renderer(validation_results, output)
    attribute_columns = {uuid: attribute.column for uuid, attribute in portfolio.account_attributes.items()}
    df['messages'] = [render(account_id, {**attribute_columns, 'balance': currency})
                      for account_id, currency in zip(df.index.get_level_values('accountId'), df.index.get_level_values('currency'))]

    # currency exists both as index level (from balances) and column (from accounts); drop the column
    if 'currency' in df.columns:
        df = df.drop(columns=['currency'])

    df = df.pipe(pivot_taxonomy_columns, portfolio.taxonomy_assignments, 'accountId', 'account')
    return df.pipe(clean_for_display, portfolio.account_attributes)


def available_fields(portfolio: Portfolio, config: Config, output: OutputStrategy) -> list[str]:
    return ['accountId', *prepare_accounts_df(portfolio, config, output, datetime.now(), include_inactive=True).columns]


def _configured_fields(ctx: typer.Context, param: typer.CallbackParam, value: str | None) -> str | None:  # pylint: disable=unused-argument
    return value if value is not None else ','.join(command_config(ctx.obj.config, ViewAccountsConfig).fields or []) or None


@app.command(name="accounts")
@command_metadata(mnemonic='ACCT', title='Accounts', menu_position=0, available_fields=available_fields)
def print_accounts(  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments
    ctx: typer.Context,
    type: AccountType | None = None,  # pylint: disable=redefined-builtin
    by: Annotated[datetime | None, typer.Option(callback=now_if_unset, help="Date of the balances (defaults to today)", show_default=False)] = None,
    inactive: Annotated[bool, typer.Option("--inactive", help="Include retired (inactive) accounts")] = False,
    with_balance: Annotated[bool, typer.Option("--with-balance", help="Only show accounts with a balance (hides empty accounts, keeps overdrawn ones)")] = False,
    fields: Annotated[str | None, typer.Option(callback=_configured_fields)] = None
) -> None:
    """
    Show a detailed table with the current balance per deposit account.
    """
    by = now_if_unset(by)

    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)
    config = cast(Config, ctx.obj.config)

    requested_by_user = fields is not None
    if fields is None:
        fields = 'AccountId,Name,Type,Balance,Messages'

    df = prepare_accounts_df(portfolio, config, output, by, type, inactive, with_balance)
    snapshot = PortfolioSnapshot(portfolio, by)

    uuid_to_name = {uuid: attr.column for uuid, attr in portfolio.account_attributes.items()}
    requested_columns = [uuid_to_name.get(col.strip(), col.strip()) for col in fields.split(',')]

    # Available columns before unstacking - need to account for accountId which will be from the index
    available_before_unstack = list(set(df.columns) - {'balance'}) + ['accountId']
    if 'balance' in df.columns:
        available_before_unstack.append('balance')

    selected_columns_preunstack = normalize_columns(requested_columns, available_before_unstack, portfolio.account_attributes)

    df = _prepare_df_for_display(
        df, selected_columns_preunstack, snapshot,
        unstack_balance='balance' in selected_columns_preunstack and 'balance' in df.columns
    )

    retired_ids = retired_row_labels(pd.concat([portfolio.deposit_accounts, portfolio.securities_accounts]))

    console.print(*output.result_table(
        df, TableOptions(
            title=f"Balances on {'All ' if inactive else 'Active '}Accounts",
            caption=f"{len(df)} entries per {by.strftime("%Y-%m-%d")}",
            keep_columns=tuple(df.columns) if requested_by_user else (),
            show_index='accountId' in selected_columns_preunstack,
            table_hidden_columns=() if requested_by_user else ('accountId',),
            value_formatter=attribute_value_formatter(portfolio.account_attributes),
            non_summable_columns=non_summable_attribute_columns(portfolio.account_attributes),
            dimmed_rows=retired_ids
        )
    ))
    console.print(output.text(footer()), style="dim")
