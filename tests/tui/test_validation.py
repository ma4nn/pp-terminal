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

import asyncio
import logging
import threading
from pathlib import Path
from typing import Any

import pytest
from textual.color import Color
from textual.widgets import Collapsible

from pp_terminal.exceptions import InputError
from pp_terminal.tui import PortfolioTerminalApp
from pp_terminal.utils.helper import format_money

from tests.tui.helpers import _tui, _output_text, _table, _row, _rows, _colored_cells, _backgrounds, _messages, _validation, _settle, _enter, _inspect, _run


def _rules(validated: str, *rules: dict[str, Any]) -> dict[str, Any]:
    return {'commands': {'validate': {validated: {'rules': list(rules)}}}}


def test_validation_results_are_listed() -> None:
    validation = _inspect(_tui(_rules('accounts', {'type': 'balance-limit', 'value': 100.0})), _validation)

    assert 'ERR Tagesgeld' in validation


def test_warnings_logged_by_the_validation_are_listed(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def validate_accounts(*_: object) -> dict[str, object]:
        logging.getLogger('pp_terminal.validation.rules').warning('"Tagesgeld" has invalid date value: someday')
        return {}

    monkeypatch.setattr('pp_terminal.tui.app.validate_accounts', validate_accounts)

    lines = _inspect(tui, _validation).splitlines()

    assert any(line.startswith('WARN') and line.endswith('"Tagesgeld" has invalid date value: someday') for line in lines)


def test_failing_validation_is_listed_instead_of_closing_the_tui(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def validate_accounts(*_: object) -> dict[str, object]:
        raise InputError('broken rule')

    monkeypatch.setattr('pp_terminal.tui.app.validate_accounts', validate_accounts)

    is_running, validation = _inspect(tui, lambda app: (app.is_running, _validation(app)))

    assert is_running
    assert 'ERR' in validation and 'broken rule' in validation


def test_commands_run_while_the_validation_is_pending(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()

    def validate_accounts(*_: object) -> dict[str, object]:
        while not release.wait(0.01):
            logging.warning('logged by the validation')
        return {}

    monkeypatch.setattr('pp_terminal.tui.app.validate_accounts', validate_accounts)

    async def drive() -> tuple[str, str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await pilot.press('f5')
            await pilot.pause()
            while any(not worker.is_finished for worker in tui.workers if worker.group != 'background'):
                await pilot.pause(0.05)
            output, title, messages = _output_text(tui), str(tui.query_one('#notes', Collapsible).title), _messages(tui)
            release.set()
            await _settle(tui, pilot)
            return output, title, messages

    output, title, messages = asyncio.run(drive())

    assert 'ACCOUNTS' in output
    assert 'VALIDATION running…' in title
    assert 'logged by the validation' not in messages


def test_validation_waits_for_the_panels_shown_on_start(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    shown_before: list[bool] = []

    def validate_accounts(*_: object) -> dict[str, object]:
        shown_before.append(bool(tui.query('_Output').first().children))
        return {}

    monkeypatch.setattr('pp_terminal.tui.app.validate_accounts', validate_accounts)

    _run(tui)

    assert shown_before == [True]


def test_hints_and_warnings_are_shown_apart_from_the_output(tui: PortfolioTerminalApp) -> None:
    command = 'simulate pmt-outlook --return 3 --return 5 --expected-return 5 --volatility 15 --end-date 2060-01-01 --tax-rate 25 --paths 10 --seed 1'

    output, messages = _inspect(tui, lambda app: (_output_text(app), _messages(app)), command)

    assert 'AMORTIZATION WITHDRAWAL OUTLOOK ON' in output
    assert 'HINT' not in output
    assert 'Run again with a single --return' in messages


def test_logged_warnings_are_shown_apart_from_the_output(tui: PortfolioTerminalApp) -> None:
    output, messages = _inspect(tui, lambda app: (_output_text(app), _messages(app)), 'validate --rule price-staleness')

    assert 'No rules of type(s) price-staleness configured' in messages
    assert 'No rules' not in output


def test_messages_of_a_previous_result_are_not_counted(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'VAP')
            await _enter(tui, pilot, 'TAX')
            return str(tui.query_one('#notes', Collapsible).title)

    assert 'MESSAGES 0' in asyncio.run(drive())


def test_messages_of_a_row_are_shown_once_it_is_highlighted() -> None:
    tui = _tui(_rules('accounts', {'type': 'balance-limit', 'value': 400.0}))

    async def drive() -> tuple[list[str], list[str], set[str], str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            table = _table(tui)
            markers = [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
            colored, backgrounds = _colored_cells(table), _backgrounds(table)
            table.focus()
            table.move_cursor(row=next(i for i in range(table.row_count) if 'Tagesgeld' in _row(table, i)))
            await pilot.pause()
            detail = str(table.border_subtitle)
            table.move_cursor(row=table.row_count - 1)  # the total
            await pilot.pause()
            return markers, colored, backgrounds, detail, str(table.border_subtitle)

    markers, colored, backgrounds, detail, total_detail = asyncio.run(drive())

    assert '▌' in markers
    assert sorted(colored) == sorted([format_money(2000.0, 'GBP'), format_money(500.0, 'EUR'), format_money(593.87, 'EUR')])  # the balances over the limit, each in the column of its currency
    assert backgrounds == {Color.parse(tui.get_css_variables()['error-muted']).rich_color.name}
    assert 'ERR' in detail and 'exceeds limit' in detail  # in the border of its table
    assert 'ERR' not in total_detail


def test_accounts_with_messages_on_the_first_row_are_shown() -> None:
    assert 'BALANCES ON ACTIVE ACCOUNTS' in _run(_tui(_rules('accounts', {'type': 'balance-limit', 'value': 300.0})))


def test_markers_stay_on_their_rows_when_empty_rows_are_left_out() -> None:
    tui = _tui(_rules('securities', {'type': 'cost-basis-limit', 'value': 1.0}))

    rows = _inspect(tui, lambda app: _rows(_table(app)), 'SEC --inactive --fields Shares,Vap,Messages')

    assert any(row.startswith('▌ 20.0000') for row in rows)  # the one of Amazon, holding shares


def test_only_the_checked_value_is_colored() -> None:
    tui = _tui(_rules('securities', {'type': 'cost-basis-limit', 'value': 1.0, 'severity': 'warning'}))

    def look(app: PortfolioTerminalApp) -> tuple[list[str], list[str], set[str]]:
        table = _table(app)
        return _colored_cells(table), [str(table.get_row_at(i)[2]).strip() for i in range(table.row_count)], _backgrounds(table)

    colored, cost_bases, backgrounds = _inspect(tui, look, 'SEC --in-stock --fields Name,CostBasis,Messages')

    assert colored == cost_bases
    assert backgrounds == {Color.parse(tui.get_css_variables()['warning-muted']).rich_color.name}


def test_vap_of_a_security_with_deviating_paid_tax_is_colored(tmp_path: Path) -> None:
    csv_file = tmp_path / 'paid_taxes.csv'
    csv_file.write_text('isin;year;deemed_income\nUS0231351067;2024;2.4033779\n', encoding='utf-8')  # none of the funds
    tui = _tui({'tax': {'files': [str(csv_file)]}} | _rules('securities', {'type': 'paid-tax-validation', 'severity': 'warning', 'tolerance': 0.001}))

    def look(app: PortfolioTerminalApp) -> tuple[list[str], list[str]]:
        table = _table(app)
        return [cell.split()[-1] for cell in _colored_cells(table)], _rows(table)

    colored, rows = _inspect(tui, look, 'VAP --year 2024 --base-rate 2.29 --tax-rate 26.375')

    marked = [row for row in rows if row.startswith('▌')]
    assert len(marked) == len(rows) - 2  # not the total and the account balance
    assert colored == [row.split()[-1] for row in marked]  # the Vorabpauschale of the security


def test_many_messages_are_scrolled_instead_of_taking_the_place_of_the_results(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def validate(*_: object, **__: object) -> None:
        for number in range(30):
            logging.warning('message %s', number)

    monkeypatch.setattr('pp_terminal.commands.view_accounts.prepare_accounts_df', validate)

    def look(app: PortfolioTerminalApp) -> tuple[str, int, int]:
        area = app.query_one('#messages VerticalScroll')
        return _messages(app), area.size.height, area.max_scroll_y

    messages, height, hidden = _inspect(tui, look)

    assert 'message 29' in messages
    assert 1 < height < 30
    assert height + hidden == 30


def test_messages_stay_while_the_same_command_runs_again(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --by 2024-12-31')
            before = _messages(tui)
            monkeypatch.setattr(tui, 'run_command', lambda *_: None)  # still running
            await pilot.press('f5')
            await pilot.pause()
            return before, _messages(tui)

    before, meanwhile = asyncio.run(drive())

    assert 'HINT' in before
    assert meanwhile == before  # otherwise the panels would change their size with each reload


def test_message_with_invalid_markup_does_not_close_the_tui(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('pp_terminal.commands.view_taxonomies.foreign_currency_items', lambda *_, **__: ['Fund [/EUR]'])

    is_running, output = _inspect(tui, lambda app: (app.is_running, _output_text(app)), 'view taxonomies')

    assert is_running
    assert 'closing tag' in output
