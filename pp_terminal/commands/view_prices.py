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
from typing import Annotated, cast

import pandas as pd
import typer

from pp_terminal.commands.metadata import command_metadata
from pp_terminal.domain.filters import filter_by_security, filter_earlier_than, filter_later_than
from pp_terminal.domain.portfolio import Portfolio, resolve_security
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import Console, OutputStrategy
from pp_terminal.output.table_decorator import TableOptions, Unit
from pp_terminal.utils.helper import footer

app = typer.Typer()
console = Console()


def prepare_prices_df(
    portfolio: Portfolio,
    security_id: str,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    if from_date is not None and to_date is not None and from_date > to_date:
        raise InputError("The start date must not be after the end date")
    if limit is not None and limit < 1:
        raise InputError("The limit must be at least 1")

    prices = portfolio.prices.pipe(filter_by_security, security_id=security_id)
    if from_date is not None:
        prices = prices.pipe(filter_later_than, target_date=from_date)
    if to_date is not None:
        prices = prices.pipe(filter_earlier_than, target_date=to_date)
    prices = prices.reset_index('securityId', drop=True).sort_index()
    if limit is not None:
        prices = prices.tail(limit)

    return prices.reset_index().assign(currency=portfolio.securities.loc[security_id, 'currency'])


@app.command(name="prices")
@command_metadata(is_in_tui=False)  # Portfolio Performance shows them itself
def print_prices(
    ctx: typer.Context,
    security: Annotated[str, typer.Argument(help="Security ID, ISIN or WKN")],
    from_date: Annotated[datetime | None, typer.Option("--from", formats=["%Y-%m-%d"], help="First day (defaults to the first price)")] = None,
    to_date: Annotated[datetime | None, typer.Option("--to", formats=["%Y-%m-%d"], help="Last day (defaults to the latest price)")] = None,
    limit: Annotated[int | None, typer.Option(min=1, help="Show only this many of the most recent prices")] = None,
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
            units={'price': Unit.PRICE, 'date': Unit.DATE}
        )
    ))
    console.print(output.text(footer()), style="dim")
