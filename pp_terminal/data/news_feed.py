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

import logging
from http.client import HTTPException
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import lxml.etree as ET  # pylint: disable=c-extension-no-member
import lxml.html
import pandas as pd
from pandera.typing import DataFrame

from pp_terminal import __version__
from pp_terminal.domain.schemas import NewsSchema
from pp_terminal.exceptions import InputError

log = logging.getLogger(__name__)

_ATOM = '{http://www.w3.org/2005/Atom}'
_TIMEOUT_SECONDS = 10
_MAX_FEED_BYTES = 5 * 1024 * 1024


def fetch_feed(url: str) -> bytes:
    if urlparse(url).scheme not in ('http', 'https'):
        raise InputError(f'news feed "{url}" is not an http(s) url')

    request = Request(url, headers={'User-Agent': f'pp-terminal/{__version__}'})
    with urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # nosec B310  # the scheme is checked above
        return bytes(response.read(_MAX_FEED_BYTES))


def _local_time(value: datetime) -> datetime:
    return value.astimezone().replace(tzinfo=None)


def _rss_date(text: str | None) -> datetime | None:
    try:
        return _local_time(parsedate_to_datetime(text)) if text else None
    except (TypeError, ValueError):
        return None


def _atom_date(text: str | None) -> datetime | None:
    try:
        return _local_time(datetime.fromisoformat(text)) if text else None
    except ValueError:
        return None


def _plain_text(markup: str | None) -> str | None:
    if not markup or not markup.strip():
        return None
    try:
        return ' '.join(lxml.html.fromstring(markup).text_content().split())
    except ET.ParserError:  # e.g. only a comment  # pylint: disable=c-extension-no-member
        return None


def _atom_link(entry: ET._Element) -> str | None:  # pylint: disable=c-extension-no-member,protected-access
    links = entry.findall(f'{_ATOM}link')
    link = next((link for link in links if link.get('rel', 'alternate') == 'alternate'), links[0] if links else None)
    return link.get('href') if link is not None else None


def parse_feed(content: bytes, url: str) -> DataFrame[NewsSchema]:
    parser = ET.XMLParser(resolve_entities=False, no_network=True)  # pylint: disable=c-extension-no-member
    try:
        root = ET.fromstring(content, parser)  # pylint: disable=c-extension-no-member
    except ET.XMLSyntaxError as e:  # pylint: disable=c-extension-no-member
        raise InputError(f'news feed "{url}" is no valid RSS or Atom feed: {e}') from e

    source = (root.findtext('channel/title') or root.findtext(f'{_ATOM}title') or urlparse(url).netloc).strip()
    items = [{'date': _rss_date(item.findtext('pubDate')), 'title': item.findtext('title'),
              'description': _plain_text(item.findtext('description')), 'link': item.findtext('link')}
             for item in root.iter('item')]
    items += [{'date': _atom_date(entry.findtext(f'{_ATOM}updated') or entry.findtext(f'{_ATOM}published')),
               'title': entry.findtext(f'{_ATOM}title'), 'description': _plain_text(entry.findtext(f'{_ATOM}summary')),
               'link': _atom_link(entry)}
              for entry in root.iter(f'{_ATOM}entry')]

    df = pd.DataFrame(items, columns=['date', 'title', 'description', 'link'])
    df['title'] = df['title'].fillna('').str.strip()
    df.insert(1, 'source', source)

    return NewsSchema.validate(df)


def load_news(urls: list[str]) -> DataFrame[NewsSchema]:
    feeds = []
    for url in urls:
        try:
            feeds.append(parse_feed(fetch_feed(url), url))
        except (OSError, ValueError, HTTPException, InputError) as e:  # a feed that is down must not hide the others
            log.warning('News feed "%s" could not be loaded: %s', url, e)

    if not feeds:
        return NewsSchema.validate(pd.DataFrame(columns=list(NewsSchema.to_schema().columns)))

    news = pd.concat(feeds, ignore_index=True).sort_values('date', ascending=False, na_position='last', kind='stable')
    return NewsSchema.validate(news.reset_index(drop=True))
