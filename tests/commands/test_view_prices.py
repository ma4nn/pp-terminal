"""
    Copyright (C) 2025-26 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de>

    This file is part of pp-terminal.

    pp-terminal is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.
"""

import json
from datetime import datetime

import pandas as pd
import pytest
from _pytest.fixtures import TopRequest
from typer.testing import CliRunner

from pp_terminal.commands.view_prices import build_price_index, prepare_prices_df, resolve_security, slice_prices_df
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.exceptions import InputError
from pp_terminal.main import app


def _portfolio() -> Portfolio:
    securities = pd.DataFrame(
        [
            ['Euro ETF', '111111', 'IE00TEST0001', 'EUR', False],
            ['Index Ohne Waehrung', None, None, None, False],
        ],
        columns=['name', 'wkn', 'isin', 'currency', 'isRetired'],
        index=['sec-1', 'sec-2'],
    )
    securities.index.name = 'securityId'

    prices = pd.DataFrame(
        [
            [datetime(2025, 1, 3), 'sec-1', 102.5],
            [datetime(2025, 1, 1), 'sec-1', 100.0],
            [datetime(2025, 1, 2), 'sec-1', 101.0],
            [datetime(2025, 1, 1), 'sec-2', 5000.0],
        ],
        columns=['date', 'securityId', 'price'],
    ).set_index(['date', 'securityId'])

    return Portfolio(securities=securities, prices=prices)


def test_prepare_prices_df_sorts_filters_and_limits_chronologically() -> None:
    portfolio = _portfolio()

    full = prepare_prices_df(portfolio, 'sec-1')
    assert full.to_dict('records') == [
        {'date': '2025-01-01', 'price': 100.0, 'currency': 'EUR'},
        {'date': '2025-01-02', 'price': 101.0, 'currency': 'EUR'},
        {'date': '2025-01-03', 'price': 102.5, 'currency': 'EUR'},
    ]

    limited = prepare_prices_df(portfolio, 'sec-1', from_date=datetime(2025, 1, 1), to_date=datetime(2025, 1, 3), limit=2)
    assert limited.to_dict('records') == [
        {'date': '2025-01-02', 'price': 101.0, 'currency': 'EUR'},
        {'date': '2025-01-03', 'price': 102.5, 'currency': 'EUR'},
    ]


def test_prepare_prices_df_handles_missing_currency_and_invalid_bounds() -> None:
    portfolio = _portfolio()

    index_prices = prepare_prices_df(portfolio, 'sec-2')
    assert index_prices.to_dict('records') == [
        {'date': '2025-01-01', 'price': 5000.0, 'currency': ''},
    ]

    with pytest.raises(InputError, match="from_date must not be after to_date"):
        prepare_prices_df(portfolio, 'sec-1', from_date=datetime(2025, 2, 1), to_date=datetime(2025, 1, 1))
    with pytest.raises(InputError, match="limit must be at least 1"):
        prepare_prices_df(portfolio, 'sec-1', limit=0)


def test_resolve_security_supports_id_isin_and_wkn() -> None:
    portfolio = _portfolio()

    assert resolve_security(portfolio, 'sec-1') == 'sec-1'
    assert resolve_security(portfolio, 'IE00TEST0001') == 'sec-1'
    assert resolve_security(portfolio, '111111') == 'sec-1'
    with pytest.raises(InputError, match="not found"):
        resolve_security(portfolio, 'UNKNOWN')


def test_cli_view_prices_outputs_json_and_csv(request: TopRequest) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    runner = CliRunner()

    json_result = runner.invoke(app, [
        '--no-cache', '--output', 'json', '--file', str(xml_file),
        'view', 'prices', 'DE0007100000', '--from', '2025-01-15', '--to', '2025-01-20', '--limit', '2',
    ])
    assert json_result.exit_code == 0, json_result.output
    rows = json.loads(json_result.stdout)
    assert len(rows) == 2
    assert rows[-1] == {'date': '2025-01-20', 'price': 56.37, 'currency': 'EUR'}

    csv_result = runner.invoke(app, [
        '--no-cache', '--output', 'csv', '--file', str(xml_file),
        'view', 'prices', 'f52d3250-9a9f-4fd5-b4e4-5bcf705e0a15', '--limit', '1',
    ])
    assert csv_result.exit_code == 0, csv_result.output
    assert 'date,price,currency' in csv_result.stdout
    assert '2025-01-21' in csv_result.stdout


def test_build_price_index_and_slice_prices_df() -> None:
    portfolio = _portfolio()
    index = build_price_index(portfolio)

    assert set(index) == {'sec-1', 'sec-2'}
    sliced = slice_prices_df(index['sec-1'], 'EUR', limit=2)
    assert sliced.to_dict('records') == [
        {'date': '2025-01-02', 'price': 101.0, 'currency': 'EUR'},
        {'date': '2025-01-03', 'price': 102.5, 'currency': 'EUR'},
    ]
    assert slice_prices_df(None, 'EUR').empty
