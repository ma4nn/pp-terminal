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
from typing import Annotated, cast

import pandas as pd
import typer

from pp_terminal.data.filters import filter_by_security, filter_earlier_than, filter_later_than
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import Console, OutputStrategy
from pp_terminal.output.table_decorator import TableOptions
from pp_terminal.utils.helper import footer

app = typer.Typer()
console = Console()


def resolve_security(portfolio: Portfolio, security: str) -> str:
    if security in portfolio.securities.index:
        return security

    isin_matches = portfolio.securities.index[portfolio.securities['isin'] == security]
    if len(isin_matches) == 1:
        return str(isin_matches[0])
    if len(isin_matches) > 1:
        raise InputError(f"ISIN '{security}' matches multiple securities: {list(isin_matches)}")

    wkn_matches = portfolio.securities.index[portfolio.securities['wkn'] == security]
    if len(wkn_matches) == 1:
        return str(wkn_matches[0])
    if len(wkn_matches) > 1:
        raise InputError(f"WKN '{security}' matches multiple securities: {list(wkn_matches)}")

    raise InputError(f"Security '{security}' not found by ID or ISIN or WKN")


def build_price_index(portfolio: Portfolio) -> dict[str, pd.DataFrame]:
    """Group all historical prices by securityId in chronological order for O(1) lookup."""
    if portfolio.prices.empty:
        return {}
    reset_prices = portfolio.prices.reset_index().sort_values('date')
    return {
        str(sec_id): group[['date', 'price']].reset_index(drop=True)
        for sec_id, group in reset_prices.groupby('securityId', sort=False)
    }


def security_currency(portfolio: Portfolio, security_id: str) -> str:
    raw_currency = portfolio.securities.loc[security_id, 'currency']
    return str(raw_currency).strip() if raw_currency is not None and not pd.isna(raw_currency) else ''


def slice_prices_df(
    prices_df: pd.DataFrame | None,
    currency: str,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    """Validate bounds and slice a chronological per-security price DataFrame."""
    if from_date is not None and to_date is not None and from_date.date() > to_date.date():
        raise InputError("from_date must not be after to_date")
    if limit is not None and limit < 1:
        raise InputError("limit must be at least 1")
    if prices_df is None or prices_df.empty:
        return pd.DataFrame(columns=['date', 'price', 'currency'])

    df = prices_df.copy()
    if from_date is not None:
        df = df[df['date'].dt.date >= from_date.date()]
    if to_date is not None:
        df = df[df['date'].dt.date <= to_date.date()]
    if limit is not None:
        df = df.tail(limit)

    df['currency'] = currency
    df['date'] = df['date'].dt.strftime('%Y-%m-%d')
    return df.reset_index(drop=True)


def prepare_prices_df(
    portfolio: Portfolio,
    security_id: str,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    """Return historical prices for `security_id` in chronological order, optionally limited to the N most recent entries."""
    prices = portfolio.prices.pipe(filter_by_security, security_id=security_id)
    if from_date is not None:
        prices = prices.pipe(filter_later_than, target_date=from_date.replace(hour=0, minute=0, second=0, microsecond=0))
    if to_date is not None:
        prices = prices.pipe(filter_earlier_than, target_date=to_date.replace(hour=23, minute=59, second=59, microsecond=999999))

    df = prices.reset_index()[['date', 'price']].sort_values('date')
    return slice_prices_df(df, security_currency(portfolio, security_id), from_date, to_date, limit)


@app.command(name="prices")
def print_prices(
    ctx: typer.Context,
    security: Annotated[str, typer.Argument(help="Security ID, ISIN, or WKN")],
    from_date: Annotated[datetime | None, typer.Option("--from", help="Inclusive start date (YYYY-MM-DD)")] = None,
    to_date: Annotated[datetime | None, typer.Option("--to", help="Inclusive end date (YYYY-MM-DD)")] = None,
    limit: Annotated[int | None, typer.Option("--limit", help="Show only the N most recent entries in chronological order")] = None,
) -> None:
    """Show historical prices for a security."""
    portfolio = cast(Portfolio, ctx.obj.portfolio)
    output = cast(OutputStrategy, ctx.obj.output)

    security_id = resolve_security(portfolio, security)
    security_name = str(portfolio.securities.loc[security_id, 'name'])
    df = prepare_prices_df(portfolio, security_id, from_date, to_date, limit)

    console.print(*output.result_table(
        df, TableOptions(
            title=f"Historical Prices: {security_name}",
            caption=f"{len(df)} entries",
            show_index=False,
            show_total=False,
        )
    ))
    console.print(output.text(footer()), style="dim")
