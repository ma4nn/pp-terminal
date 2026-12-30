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
import os
import time
from http.client import HTTPException
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from pp_terminal.data.ecb_exchange_rates import exchange_rates_of, load_exchange_rates, parse_exchange_rates
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import AccountType

_FETCH = 'pp_terminal.data.ecb_exchange_rates.fetch'


def _feed(days: dict[str, dict[str, float]]) -> bytes:
    cubes = ''.join(
        f'<Cube time="{day}">' + ''.join(f'<Cube currency="{currency}" rate="{rate}"/>' for currency, rate in rates.items()) + '</Cube>'
        for day, rates in days.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
        '<gesmes:subject>Reference rates</gesmes:subject><gesmes:Sender><gesmes:name>European Central Bank</gesmes:name></gesmes:Sender>'
        f'<Cube>{cubes}</Cube></gesmes:Envelope>'
    ).encode()


_HISTORIC = _feed({'2024-01-08': {'USD': 1.25, 'GBP': 0.8, 'CHF': 0.95}, '2024-01-05': {'USD': 1.2, 'GBP': 0.85, 'CHF': 0.9}})


def _rates(frame: pd.DataFrame) -> dict[tuple[str, str], float]:
    return {(date.strftime('%Y-%m-%d'), currency): rate for (date, currency), rate in frame['rate'].items()}


def test_the_reference_rates_of_each_day_are_parsed() -> None:
    rates = parse_exchange_rates(_HISTORIC)

    assert _rates(rates)[('2024-01-05', 'USD')] == 1.2
    assert _rates(rates)[('2024-01-08', 'GBP')] == 0.8
    assert len(rates) == 6


@pytest.mark.parametrize('content', [
    b'no xml', b'<html><body>Maintenance</body></html>', _feed({}),
    _feed({'2024-01-08': {'USD': 0.0}}), _feed({'2024-01-08': {'USD': float('inf')}}), _feed({'2024-01-08': {'USD': 'N/A'}}),  # type: ignore[dict-item]
    _feed({'someday': {'USD': 1.25}}),
])
def test_a_response_without_rates_is_rejected(content: bytes) -> None:
    with pytest.raises(ValueError, match='no valid exchange rates'):
        parse_exchange_rates(content)


def _age(cache_file: Path) -> None:
    yesterday = time.time() - 86400
    os.utime(cache_file, (yesterday, yesterday))


def test_the_history_is_loaded_and_only_the_needed_currencies_returned(tmp_path: Path) -> None:
    with patch(_FETCH, return_value=_HISTORIC) as fetch:
        rates = load_exchange_rates({'USD', 'GBP'}, tmp_path / 'cache' / 'rates.csv')

    fetch.assert_called_once()
    assert fetch.call_args.args[0] == 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml'
    assert sorted(rates.index.get_level_values('currency').unique()) == ['GBP', 'USD']
    assert len(rates) == 4


def test_only_the_download_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with patch(_FETCH, return_value=_HISTORIC):
        load_exchange_rates({'USD'}, tmp_path / 'rates.csv')
        assert 'Loading the exchange rates of the European Central Bank' in caplog.text

        caplog.clear()
        load_exchange_rates({'USD'}, tmp_path / 'rates.csv')
        assert caplog.text == ''


def test_the_rates_of_today_are_not_loaded_again(tmp_path: Path) -> None:
    with patch(_FETCH, return_value=_HISTORIC) as fetch:
        load_exchange_rates({'USD'}, tmp_path / 'rates.csv')
        rates = load_exchange_rates({'CHF'}, tmp_path / 'rates.csv')

    fetch.assert_called_once()
    assert _rates(rates) == {('2024-01-05', 'CHF'): 0.9, ('2024-01-08', 'CHF'): 0.95}


def test_the_rates_are_loaded_again_the_next_day(tmp_path: Path) -> None:
    cache_file = tmp_path / 'rates.csv'
    with patch(_FETCH, return_value=_HISTORIC):
        load_exchange_rates({'USD'}, cache_file)
    _age(cache_file)

    with patch(_FETCH, return_value=_feed({'2024-01-09': {'USD': 1.3}})) as fetch:
        rates = load_exchange_rates({'USD'}, cache_file)

    fetch.assert_called_once()
    assert _rates(rates) == {('2024-01-09', 'USD'): 1.3}


@pytest.mark.parametrize('error', [OSError('offline'), HTTPException('incomplete'), ValueError('no exchange rates')])
def test_the_cached_rates_are_used_if_they_cannot_be_updated(tmp_path: Path, error: Exception, caplog: pytest.LogCaptureFixture) -> None:
    cache_file = tmp_path / 'rates.csv'
    with patch(_FETCH, return_value=_HISTORIC):
        load_exchange_rates({'USD'}, cache_file)
    _age(cache_file)

    with patch(_FETCH, side_effect=error):
        rates = load_exchange_rates({'USD'}, cache_file)

    assert len(rates) == 2
    assert 'exchange rates of the European Central Bank could not be updated' in caplog.text


def test_no_rates_without_a_cache_and_a_connection(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with patch(_FETCH, side_effect=OSError('offline')):
        rates = load_exchange_rates({'USD'}, tmp_path / 'rates.csv')

    assert rates.empty
    assert 'could not be updated: offline' in caplog.text


@pytest.mark.parametrize('content', [
    'broken', 'date,USD\n2024-01-05,0.0\n', 'date,USD\n2024-01-05,inf\n', 'date,USD\nsomeday,1.2\n', 'date,USD\n2024-01-05,1.2\n2024-01-05,1.3\n',
])
def test_a_broken_cache_file_is_loaded_again(tmp_path: Path, content: str) -> None:
    cache_file = tmp_path / 'rates.csv'
    cache_file.write_text(content, encoding='utf-8')

    with patch(_FETCH, return_value=_HISTORIC) as fetch:
        rates = load_exchange_rates({'USD'}, cache_file)

    fetch.assert_called_once()
    assert len(rates) == 2


def test_a_currency_not_published_every_day_has_no_rate_on_the_others(tmp_path: Path) -> None:
    """Like the rouble, which the European Central Bank suspended in 2022."""
    feed = _feed({'2024-01-08': {'USD': 1.25}, '2024-01-05': {'USD': 1.2, 'RUB': 90.0}})

    with patch(_FETCH, return_value=feed):
        loaded = load_exchange_rates({'USD', 'RUB'}, tmp_path / 'rates.csv')
        cached = load_exchange_rates({'USD', 'RUB'}, tmp_path / 'rates.csv')

    assert _rates(loaded) == _rates(cached) == {('2024-01-05', 'RUB'): 90.0, ('2024-01-05', 'USD'): 1.2, ('2024-01-08', 'USD'): 1.25}


def test_the_loaded_rates_are_used_if_the_cache_cannot_be_written(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / 'cache').write_text('a file in place of the directory', encoding='utf-8')

    with patch(_FETCH, return_value=_HISTORIC):
        rates = load_exchange_rates({'USD'}, tmp_path / 'cache' / 'rates.csv')

    assert len(rates) == 2
    assert 'could not be cached' in caplog.text
    assert not list(tmp_path.glob('**/*.tmp'))


def test_a_failed_update_is_not_tried_again_within_the_hour(tmp_path: Path) -> None:
    with patch(_FETCH, side_effect=OSError('offline')) as fetch, patch('pp_terminal.data.ecb_exchange_rates.time.monotonic', side_effect=[100.0, 1900.0, 7300.0, 7300.0]):
        load_exchange_rates({'USD'}, tmp_path / 'rates.csv')
        load_exchange_rates({'USD'}, tmp_path / 'rates.csv')
        assert fetch.call_count == 1

        load_exchange_rates({'USD'}, tmp_path / 'rates.csv')
        assert fetch.call_count == 2


def _portfolio(account_currencies: list[str], base_currency: str) -> Portfolio:
    accounts = pd.DataFrame(
        [[f'Account {currency}', AccountType.DEPOSIT.value, currency] for currency in account_currencies],
        columns=['name', 'type', 'currency'], index=pd.Index([f'account-{currency}' for currency in account_currencies], name='accountId'))
    portfolio = Portfolio(accounts=accounts)
    portfolio.base_currency = base_currency
    return portfolio


def test_a_portfolio_in_its_base_currency_only_loads_nothing(tmp_path: Path) -> None:
    with patch(_FETCH) as fetch:
        rates = exchange_rates_of(_portfolio(['EUR'], 'EUR'), tmp_path / 'rates.csv')

    fetch.assert_not_called()
    assert rates.empty


@pytest.mark.parametrize('account_currencies, base_currency, expected', [
    (['EUR', 'USD'], 'EUR', ['USD']),
    (['EUR', 'GBP'], 'USD', ['GBP', 'USD']),  # converting into dollars needs their rate as well
])
def test_a_portfolio_loads_the_rates_of_its_currencies(tmp_path: Path, account_currencies: list[str], base_currency: str, expected: list[str]) -> None:
    with patch(_FETCH, return_value=_HISTORIC):
        rates = exchange_rates_of(_portfolio(account_currencies, base_currency), tmp_path / 'rates.csv')

    assert sorted(rates.index.get_level_values('currency').unique()) == expected
