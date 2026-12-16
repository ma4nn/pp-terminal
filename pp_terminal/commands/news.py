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

from typing import Annotated, Any, cast

import pandas as pd
import typer
from rich.markup import escape
from pydantic import StringConstraints

from pp_terminal.commands.metadata import DrillDown, Link, command_metadata
from pp_terminal.data.news_feed import load_news
from pp_terminal.output.strategy import OutputStrategy, Console
from pp_terminal.output.table_decorator import TableOptions, format_value
from pp_terminal.utils.config import ConfigModel, command_config

app = typer.Typer()
console = Console()

DEFAULT_FEEDS = ['https://www.onvista.de/news/feed/rss.xml']

FeedUrl = Annotated[str, StringConstraints(pattern=r'^https?://')]


class NewsConfig(ConfigModel):
    feeds: list[FeedUrl] | None = None


def _configured_feeds(ctx: typer.Context, param: typer.CallbackParam, value: list[str] | None) -> list[str]:  # pylint: disable=unused-argument
    return value or command_config(ctx.obj.config, NewsConfig).feeds or DEFAULT_FEEDS


def _format_news(value: Any, column_name: str, row: pd.Series) -> str:
    if column_name == 'date':
        return '' if pd.isna(value) else f'{value:%Y-%m-%d %H:%M}'
    return escape(value) if isinstance(value, str) else format_value(value, column_name, row)  # the feeds are not to be trusted


def _drill_down(drill_down: DrillDown) -> Link | None:
    link = drill_down.row.get('link')
    return Link(str(link)) if drill_down.source_path == 'news' and pd.notna(link) else None


@app.command(name="news")
@command_metadata(mnemonic='NEWS', title='News', menu_position=9, drill_down=_drill_down, flashes_changes=False)
def print_news(
        ctx: typer.Context,
        feed: Annotated[list[str] | None, typer.Option('--feed', help='URL of an RSS or Atom feed (repeatable); defaults to the configured feeds.',
                                                       callback=_configured_feeds)] = None,
        limit: Annotated[int, typer.Option(min=1, help='Maximum number of articles to show.')] = 30,
) -> None:
    """Show the latest stock market news from RSS and Atom feeds."""
    output = cast(OutputStrategy, ctx.obj.output)

    news = load_news(feed or DEFAULT_FEEDS)
    shown = news.head(limit)

    console.print(*output.result_table(shown, TableOptions(
        title='News', caption=f'{len(shown)} of {len(news)} articles', show_index=False, show_total=False,
        table_hidden_columns=('source', 'description', 'link'), value_formatter=_format_news)))
