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

import json
from typing import cast
from unittest.mock import Mock, patch

import pandas as pd
import pytest
from typer import Context
from typer.core import TyperCommand
from typer.main import get_command
from typer.testing import CliRunner

from pp_terminal.commands.metadata import DrillDown, Link, get_command_metadata
from pp_terminal.commands.news import NewsConfig, app, print_news
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.output.strategy import JsonOutputStrategy, RichOutputStrategy
from pp_terminal.utils.config import command_config, empty_config
from tests.data.test_news_feed import ATOM, RSS


def _context(output: object, feeds: list[str] | None = None) -> Mock:
    config = empty_config()
    command_config(config, NewsConfig).feeds = feeds
    return Mock(portfolio=None, output=output, config=config)


def test_print_news_shows_the_newest_articles_up_to_the_limit(capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Context(Mock())
    ctx.obj = _context(JsonOutputStrategy())

    with patch('pp_terminal.data.news_feed.fetch_feed', return_value=RSS):
        print_news(ctx, feed=['https://example.com/rss.xml'], limit=2)

    articles = json.loads(capsys.readouterr().out)
    assert [article['title'] for article in articles] == ['Newer article', 'Older article']
    assert articles[0]['link'] == 'https://example.com/newer'


@pytest.mark.parametrize('output', [RichOutputStrategy(), JsonOutputStrategy()])
def test_print_news_shows_titles_with_brackets_as_they_are(output: object, capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Context(Mock())
    ctx.obj = _context(output)

    with patch('pp_terminal.data.news_feed.fetch_feed', return_value=RSS.replace(b'Newer article', b'[/x] Kurs [video] [@click=app.quit]')):
        print_news(ctx, feed=['https://example.com/rss.xml'], limit=30)

    out = capsys.readouterr().out
    assert '[/x] Kurs [video] [@click=app.quit]' in (out if isinstance(output, RichOutputStrategy) else json.loads(out)[0]['title'])


def test_print_news_table_shows_only_date_and_title(capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Context(Mock())
    ctx.obj = _context(RichOutputStrategy())

    with patch('pp_terminal.data.news_feed.fetch_feed', return_value=RSS):
        print_news(ctx, feed=['https://example.com/rss.xml'], limit=30)

    out = capsys.readouterr().out
    assert 'Newer article' in out
    assert 'https://example.com/newer' not in out
    assert 'Example News' not in out
    assert '3 of 3 articles' in out


@pytest.mark.parametrize(('feeds', 'expected'), [
    (None, ['https://www.onvista.de/news/feed/rss.xml']),
    (['https://example.org/atom.xml'], ['https://example.org/atom.xml']),
])
def test_news_reads_the_configured_feeds_by_default(feeds: list[str] | None, expected: list[str]) -> None:
    with patch('pp_terminal.data.news_feed.fetch_feed', return_value=ATOM) as fetch:
        result = CliRunner().invoke(app, [], obj=_context(JsonOutputStrategy(), feeds))

    assert result.exit_code == 0, result.output
    assert [call.args[0] for call in fetch.call_args_list] == expected


def test_news_option_overrides_the_configured_feeds() -> None:
    with patch('pp_terminal.data.news_feed.fetch_feed', return_value=ATOM) as fetch:
        result = CliRunner().invoke(app, ['--feed', 'https://example.com/a', '--feed', 'https://example.com/b'],
                                    obj=_context(JsonOutputStrategy(), ['https://example.org/atom.xml']))

    assert result.exit_code == 0, result.output
    assert [call.args[0] for call in fetch.call_args_list] == ['https://example.com/a', 'https://example.com/b']


@pytest.mark.parametrize(('source_path', 'row', 'expected'), [
    ('news', {'title': 'Older article', 'link': 'https://example.com/older'}, Link('https://example.com/older')),
    ('news', {'title': 'Undated article', 'link': None}, None),
    ('view securities', {'securityId': 'sec-1', 'link': 'https://example.com/older'}, None),
])
def test_a_news_row_leads_to_its_article(source_path: str, row: dict[str, object], expected: Link | None) -> None:
    drill_down = get_command_metadata(cast(TyperCommand, get_command(app))).drill_down
    assert drill_down is not None

    assert drill_down(DrillDown(source_path, [], {}, pd.Series(row), Portfolio())) == expected
