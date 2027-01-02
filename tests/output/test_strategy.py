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

import pandas as pd
from rich.console import Console

from pp_terminal.output.strategy import RichOutputStrategy, CsvOutputStrategy, JsonOutputStrategy
from pp_terminal.output.table_decorator import TableOptions


def test_rich_renders_error_with_red_tag() -> None:
    result = RichOutputStrategy().render_messages(['too high', 'no price'], is_error=True)

    assert result == '[tag.error] ERR [/tag.error] [message.error]too high; no price[/message.error]'


def test_rich_renders_warning_with_yellow_tag() -> None:
    result = RichOutputStrategy().render_messages(['negative balance'], is_error=False)

    assert result == '[tag.warning] WARN [/tag.warning] [message.warning]negative balance[/message.warning]'


def test_rich_renders_empty_for_no_messages() -> None:
    assert RichOutputStrategy().render_messages([], is_error=True) == ''


def test_csv_omits_icon_markup_and_severity() -> None:
    assert CsvOutputStrategy().render_messages(['too high', 'no price'], is_error=True) == 'too high; no price'
    assert CsvOutputStrategy().render_messages([], is_error=False) == ''


def test_json_carries_structured_severity() -> None:
    assert JsonOutputStrategy().render_messages(['too high', 'no price'], is_error=True) == {'severity': 'error', 'text': 'too high; no price'}
    assert JsonOutputStrategy().render_messages(['stale'], is_error=False) == {'severity': 'warning', 'text': 'stale'}
    assert JsonOutputStrategy().render_messages([], is_error=True) is None


def test_table_hidden_columns_are_left_out_of_the_table_only() -> None:
    df = pd.DataFrame({'securityId': ['sec-1'], 'name': ['Alpha']}, index=pd.Index(['acc-1'], name='accountId'))
    options = TableOptions(show_total=False, table_hidden_columns=('accountId', 'securityId'))

    console = Console(width=200)
    with console.capture() as capture:
        console.print(*RichOutputStrategy().result_table(df, options))
    table = capture.get()
    csv = CsvOutputStrategy().result_table(df, options)[0]

    assert 'Alpha' in table
    assert 'acc-1' not in table and 'sec-1' not in table
    assert 'acc-1' in csv and 'sec-1' in csv


def test_series_of_values_are_kept_in_json_but_left_out_of_csv() -> None:
    df = pd.DataFrame({'name': ['Alpha', 'Beta'], 'priceTrend': [(1.0, 2.0), None]})
    options = TableOptions(show_index=False, show_total=False)

    csv = str(CsvOutputStrategy().result_table(df, options)[0])
    records = json.loads(str(JsonOutputStrategy().result_table(df, options)[0]))

    assert csv.splitlines()[0] == 'name'
    assert records[0]['priceTrend'] == [1.0, 2.0]


def test_json_dates_are_iso_and_plain_dates_without_time() -> None:
    df = pd.DataFrame({
        'priceDate': [pd.Timestamp('2024-12-31'), pd.NaT],
        'validUntil': [pd.Timestamp('2025-06-30'), None],
        'bookedAt': [pd.Timestamp('2024-02-16 07:17:00'), pd.Timestamp('2024-02-17')],
    })

    records = json.loads(str(JsonOutputStrategy().result_table(df, TableOptions(show_index=False))[0]))

    assert records == [
        {'priceDate': '2024-12-31', 'validUntil': '2025-06-30', 'bookedAt': '2024-02-16T07:17:00'},
        {'priceDate': None, 'validUntil': None, 'bookedAt': '2024-02-17T00:00:00'},
    ]


def test_csv_is_as_precise_as_json() -> None:
    df = pd.DataFrame({'name': ['Alpha', 'Beta'], 'shares': [0.00180296, 0.00001234], 'marketValue': [0.1 + 0.2, 20.0]})

    csv = str(CsvOutputStrategy().result_table(df, TableOptions(show_index=False))[0])

    assert csv.splitlines() == ['name,shares,marketValue', 'Alpha,0.00180296,0.3', 'Beta,0.00001234,20.0']
