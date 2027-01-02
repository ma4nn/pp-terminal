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
from typing import Annotated, Any, cast

import numpy as np
import pandas as pd
import typer
from pandera.typing import DataFrame

from pp_terminal.domain.filters import filter_later_than, filter_by_type
from pp_terminal.utils.helper import get_last_year, footer
from pp_terminal.output.strategy import Console, OutputStrategy
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.schemas import Percent, TransactionType, Money, InterestResultSchema
from pp_terminal.output.table_decorator import TableOptions, Unit, format_value, colorize
from pp_terminal.commands.metadata import command_metadata

app = typer.Typer()
console = Console()
log = logging.getLogger(__name__)


_DAYS_PER_YEAR = 360


def calculate_interest(snapshot_begin: PortfolioSnapshot, snapshot_end: PortfolioSnapshot, interest_rate: Percent) -> DataFrame[InterestResultSchema]:
    transactions = snapshot_end.deposit_account_transactions
    begin = pd.Timestamp(snapshot_begin.date).normalize()
    end = pd.Timestamp(snapshot_end.date).normalize() + pd.Timedelta(days=1)  # the last day bears interest as well

    account = ['accountId', 'currency']
    bookings = transactions.reset_index(level='date')
    bookings['date'] = bookings['date'].dt.normalize()
    df = bookings.groupby([*account, 'date'])['amount'].sum().groupby(account).cumsum().round(2).rename('balance').reset_index('date')  # an emptied account is at 0

    # each balance bears interest from its booking until the next one, as far as within the period
    until = df.groupby(account)['date'].shift(-1).fillna(end)
    df['days'] = (until - df['date'].clip(lower=begin)).dt.days.clip(lower=0)
    df['weightedBalance'] = df['balance'] * df['days']
    df['simulatedInterest'] = df['balance'].clip(lower=0) * (np.power(1 + interest_rate / 100 / _DAYS_PER_YEAR, df['days']) - 1)

    df = df.groupby(account)[['simulatedInterest', 'weightedBalance']].sum()
    df['meanBalance'] = df['weightedBalance'] / (end - begin).days

    df = df.reset_index(level='currency')

    interest_transactions = (transactions.pipe(filter_by_type, transaction_types=[TransactionType.INTEREST, TransactionType.INTEREST_CHARGE])
                             .pipe(filter_later_than, target_date=snapshot_begin.date)
                             .reset_index(level='date'))
    interest_transactions['amount'] = interest_transactions['amount'] + interest_transactions['taxes']

    actual_interest_df = interest_transactions.groupby(['accountId', 'currency'])['amount'].sum().fillna(0).reset_index(level='currency')
    actual_interest_df = actual_interest_df.rename(columns={'amount': 'actualInterest'})

    # Merge actual interest into main dataframe
    df = df.merge(actual_interest_df, left_index=True, right_index=True, how='left', suffixes=('', '_drop'))
    # Handle potential duplicate currency columns from merge
    if 'currency_drop' in df.columns:
        df = df.drop(columns=['currency_drop'])

    # Merge with account names - deposit_accounts also has currency, so we'll get currency_x and currency_y
    interest_per_account = (pd.merge(snapshot_end.portfolio.deposit_accounts, df, left_index=True, right_index=True, how="right", validate='one_to_one', suffixes=('_account', ''))
                .sort_values(by='simulatedInterest'))

    # Keep the currency from df (interest calculations), drop the one from accounts
    if 'currency_account' in interest_per_account.columns:
        interest_per_account = interest_per_account.drop(columns=['currency_account'])

    result = interest_per_account[interest_per_account['simulatedInterest'] > 0][['name', 'currency', 'meanBalance', 'simulatedInterest', 'actualInterest']]
    return InterestResultSchema.validate(result)


def _format_value_wrapper(value: Any, index: str, row: pd.Series, unit: Unit | None) -> str:
    if index == 'actualInterest' and isinstance(value, Money):
        color = 'negative' if value < row['simulatedInterest'] else 'positive'
        return colorize(format_value(value, index, row, unit), color)

    return format_value(value, index, row, unit)


@app.command(name="interest")
@command_metadata(mnemonic='INT', title='Interest tax', menu_position=5)
def simulate_interest_rate(
        ctx: typer.Context,
        interest_rate: Annotated[Percent, typer.Option(min=0, max=100, prompt="Interest Rate (%)", prompt_required=True)],
        year: Annotated[datetime, typer.Option(formats=["%Y"], help="The year to calculate the preliminary tax for", prompt=True, default_factory=get_last_year)],
) -> None:
    """
    Simulate a given interest rate for a deposit account.
    """

    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)

    snapshot_begin = PortfolioSnapshot(portfolio, datetime(year.year, 1, 1))
    snapshot_end = PortfolioSnapshot(portfolio, datetime(year.year, 12, 31))

    df = calculate_interest(snapshot_begin, snapshot_end, interest_rate)
    df.insert(3, 'interestRate', f"{interest_rate}%")

    console.print(*output.result_table(
        df, TableOptions(title='Simulated Interest on Accounts', caption=f"for {year.strftime("%Y")}, excl. taxes", show_index=False, show_total=False, value_formatter=_format_value_wrapper)
    ))
    console.print(output.text(footer()), style="dim")
