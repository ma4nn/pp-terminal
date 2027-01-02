"""
    Copyright (C) 2025 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de> and contributors

    This file is part of pp-terminal.

    pp-terminal is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.
"""

import json

import pytest
from _pytest.fixtures import TopRequest
from typer.testing import CliRunner

from pp_terminal.main import app


def _view_prices(request: TopRequest, output: str, *arguments: str) -> str:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    result = CliRunner().invoke(app, ['--output', output, '--file', str(xml_file), 'view', 'prices', 'US0231351067', *arguments])

    assert result.exit_code == 0, result.output
    return result.stdout


def test_prices_are_limited_to_the_latest_ones(request: TopRequest) -> None:
    assert json.loads(_view_prices(request, 'json', '--from', '2025-01-15', '--to', '2025-01-20', '--limit', '1')) \
        == [{'date': '2025-01-17', 'price': 225.94, 'currency': 'USD'}]


@pytest.mark.parametrize('output, expected', [('table', 'No data.'), ('json', '[]'), ('csv', 'date,price,currency')])
def test_no_prices_in_the_date_range(request: TopRequest, output: str, expected: str) -> None:
    assert _view_prices(request, output, '--from', '2030-01-01').startswith(expected)
