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
from http.client import IncompleteRead
from unittest.mock import patch

import pandas as pd
import pytest

from pp_terminal.data.news_feed import fetch_feed, load_news, parse_feed
from pp_terminal.exceptions import InputError

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title> Example News </title>
  <item><title>Older article</title><link>https://example.com/older</link><pubDate>Mon, 01 Dec 2025 08:00:00 +0000</pubDate>
    <description>&lt;p&gt;Some &lt;b&gt;bold&lt;/b&gt;   text&lt;/p&gt;</description></item>
  <item><title>Newer article</title><link>https://example.com/newer</link><pubDate>Tue, 02 Dec 2025 08:00:00 +0000</pubDate></item>
  <item><title>Undated article</title><pubDate>not a date</pubDate></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Example Atom</title>
  <entry><title>Atom article</title><link rel="alternate" href="https://example.org/atom"/>
    <updated>2025-12-03T08:00:00+00:00</updated><summary>A summary</summary></entry>
</feed>"""


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(f'{value}+00:00').astimezone().replace(tzinfo=None)


def test_parse_feed_reads_rss_items() -> None:
    news = parse_feed(RSS, 'https://example.com/rss.xml')

    assert list(news['title']) == ['Older article', 'Newer article', 'Undated article']
    assert set(news['source']) == {'Example News'}
    assert news['date'].iloc[0] == _utc('2025-12-01T08:00:00')
    assert news['description'].iloc[0] == 'Some bold text'
    assert news['link'].iloc[1] == 'https://example.com/newer'


def test_parse_feed_leaves_an_invalid_date_empty() -> None:
    news = parse_feed(RSS, 'https://example.com/rss.xml')

    assert news['date'].isna().iloc[2]


def test_parse_feed_leaves_a_description_without_text_empty() -> None:
    content = b"""<?xml version="1.0"?><rss><channel><title>Example</title>
<item><title>Article</title><description><![CDATA[<!-- ad -->]]></description></item></channel></rss>"""

    news = parse_feed(content, 'https://example.com/rss.xml')

    assert news['title'].iloc[0] == 'Article'
    assert pd.isna(news['description'].iloc[0])


def test_parse_feed_reads_atom_entries() -> None:
    news = parse_feed(ATOM, 'https://example.org/atom.xml')

    assert news.iloc[0].to_dict() == {'date': _utc('2025-12-03T08:00:00'), 'source': 'Example Atom', 'title': 'Atom article',
                                      'description': 'A summary', 'link': 'https://example.org/atom'}


def test_parse_feed_rejects_invalid_xml() -> None:
    with pytest.raises(InputError, match='no valid RSS or Atom feed'):
        parse_feed(b'<html><body>', 'https://example.com/broken')


def test_parse_feed_does_not_resolve_entities() -> None:
    content = b"""<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY secret SYSTEM "file:///etc/passwd">]>
<rss><channel><title>Example</title><item><title>&secret;</title></item></channel></rss>"""

    news = parse_feed(content, 'https://example.com/rss.xml')

    assert 'root' not in news['title'].iloc[0]


def test_fetch_feed_rejects_other_schemes() -> None:
    with pytest.raises(InputError, match='not an http'):
        fetch_feed('file:///etc/passwd')


def test_load_news_merges_the_feeds_newest_first() -> None:
    feeds = {'https://example.com/rss.xml': RSS, 'https://example.org/atom.xml': ATOM}

    with patch('pp_terminal.data.news_feed.fetch_feed', side_effect=feeds.__getitem__):
        news = load_news(list(feeds))

    assert list(news['title']) == ['Atom article', 'Newer article', 'Older article', 'Undated article']


@pytest.mark.parametrize('error', [OSError('connection refused'), ValueError('invalid url'), IncompleteRead(b'')])
def test_load_news_warns_about_a_failing_feed_and_keeps_the_others(error: Exception, caplog: pytest.LogCaptureFixture) -> None:
    def fetch(url: str) -> bytes:
        if url == 'https://example.com/down':
            raise error
        return ATOM

    with patch('pp_terminal.data.news_feed.fetch_feed', side_effect=fetch):
        news = load_news(['https://example.com/down', 'https://example.org/atom.xml'])

    assert list(news['title']) == ['Atom article']
    assert 'https://example.com/down' in caplog.text


def test_load_news_returns_an_empty_frame_if_no_feed_loads() -> None:
    with patch('pp_terminal.data.news_feed.fetch_feed', side_effect=OSError('offline')):
        news = load_news(['https://example.com/down'])

    assert news.empty
    assert list(news.columns) == ['date', 'source', 'title', 'description', 'link']
