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

import asyncio
import logging
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
from _pytest.fixtures import TopRequest
from textual.color import Color
from textual.widgets import Collapsible, DataTable, Input, Label, Select, SelectionList, Static, Tab, Tabs

from pp_terminal import __version__
from pp_terminal.exceptions import InputError
from pp_terminal.tui import PortfolioTerminalApp
from pp_terminal.utils.helper import format_money

from tests.data.test_news_feed import RSS
from tests.tui.helpers import _tui, _text, _row, _colored_cells, _backgrounds, _line, _output, _panel, _messages, _placeholders, _settle, _open_fields, _choose_row, _run


def test_start_shows_the_accounts(tui: PortfolioTerminalApp) -> None:
    output = _run(tui)

    assert 'BALANCES ON ACTIVE ACCOUNTS' in output
    assert 'Tagesgeld' in output


def test_start_with_an_empty_portfolio_shows_no_data(request: TopRequest) -> None:
    output = _run(_tui(request.path.parent.parent / 'fixtures' / 'empty.ids.xml'))

    assert 'No data' in output


def test_menu_lists_the_commands_by_mnemonic(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return [str(tab.label) for tab in tui.query('#menu Tab').results(Tab)]

    labels = asyncio.run(drive())

    assert labels[:2] == ['ACCT', 'SEC']
    assert 'VAP' in labels
    assert not {'VAL', 'VALIDATE', 'INIT', 'EXPORT', 'MCP'} & set(labels)


def test_clicked_tab_runs_its_command(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.click('#menu-1')
            await _settle(tui, pilot)
            return _line(tui), _text(_output(tui))

    line, output = asyncio.run(drive())

    assert line == 'view securities'
    assert 'ACTIVE SECURITIES' in output


def test_tab_of_a_typed_command_is_selected(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'simulate pmt-outlook --return 4 --end-date 2060-01-01 --expected-return 5 --volatility 15 --paths 10', 'enter')
            await _settle(tui, pilot)
            menu = tui.query_one('#menu', Tabs)
            return str(menu.query_one(f'#{menu.active}', Tab).label)

    assert asyncio.run(drive()) == 'OUTL'


def test_mnemonic_runs_its_command_with_the_given_options(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'sec --in-stock', 'enter')
            await _settle(tui, pilot)
            return _line(tui), tui.query_one('#command', Input).value

    line, command = asyncio.run(drive())

    assert line == 'view securities --in-stock'
    assert command == ''


def test_help_of_a_command_fits_into_the_panel(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'view accounts --help', 'enter')

    assert 'Usage' in output
    assert max(len(line) for line in output.splitlines()) <= 146


def test_brackets_in_a_command_do_not_crash(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *"""view accounts --fields '[/x],[A="'""", 'enter')

    assert "not found" in output


def test_command_without_its_optional_argument_shows_its_output(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'SELL', 'enter')

    assert 'SHARE' in output


def test_prices_are_marked_with_their_freshness(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'SEC --in-stock --fields Name,LatestPrice', 'enter')

    assert f'Amazon.com Inc. {format_money(228.34, "USD")} ●' in output
    assert 'LATEST PRICE DATE' not in output


def test_typed_command_shows_its_output(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'view securities --in-stock', 'enter')

    assert 'ACTIVE SECURITIES' in output
    assert 'NVIDIA Corp. 918422 2.0000' in output
    assert 'TOTAL' in output


def test_function_key_jumps_to_the_command_line(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, 'f2', *'SEC', 'enter')

    assert 'ACTIVE SECURITIES' in output


def test_function_key_hides_the_parameters_and_shows_them_with_the_first_one_focused(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[bool, bool, bool]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            parameters = tui.query_one('_Panel.-active _Parameters')
            await pilot.press('f3')
            await pilot.pause()
            is_hidden = not parameters.display
            await pilot.press('f3')
            await pilot.pause()
            return is_hidden, parameters.display, tui.focused is not None and parameters in tui.focused.ancestors

    assert asyncio.run(drive()) == (True, True, True)


def test_function_key_opens_the_fields(tui: PortfolioTerminalApp) -> None:
    async def drive() -> int:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f4')
            await pilot.pause()
            return len(tui.screen.query(SelectionList))

    assert asyncio.run(drive()) == 1


def test_function_key_reruns_the_command(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []

    async def drive() -> None:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            run_command = tui.run_command

            def recorded(line: str, panel: object) -> object:
                lines.append(line)
                return run_command(line, panel)

            monkeypatch.setattr(tui, 'run_command', recorded)
            await pilot.press('f5')
            await _settle(tui, pilot)

    asyncio.run(drive())

    assert lines == ['view accounts']


def test_unknown_command_is_reported_instead_of_crashing(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'nonsense', 'enter')

    assert "No such command 'nonsense'" in output


def test_unknown_subcommand_is_reported_instead_of_crashing(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'view nonsense', 'enter')

    assert "No such command 'nonsense'" in output


def test_missing_value_without_default_is_reported(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'simulate interest --year 2024', 'enter')

    assert 'Missing: Interest Rate (%), enter it in the parameters (F3)' in output


def test_questions_are_answered_with_their_default(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'VAP', 'enter')
            await _settle(tui, pilot)
            return _text(_output(tui)), _messages(tui)

    output, messages = asyncio.run(drive())

    assert 'ESTIMATED TAXES ON VORABPAUSCHALE' in output
    assert 'Tax Rate' not in output + messages


def test_root_option_is_rejected(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'--version', 'enter')

    assert '"--version" is not available inside the tui' in output


def test_command_taking_over_the_terminal_is_rejected(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'mcp', 'enter')

    assert '"mcp" is not available inside the tui' in output


def test_hints_and_warnings_are_shown_apart_from_the_output(tui: PortfolioTerminalApp) -> None:
    command = 'simulate pmt-outlook --return 3 --return 5 --expected-return 5 --volatility 15 --end-date 2060-01-01 --tax-rate 25 --paths 10 --seed 1'

    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*command, 'enter')
            await _settle(tui, pilot)
            return _text(_output(tui)), _messages(tui)

    output, messages = asyncio.run(drive())

    assert 'AMORTIZATION WITHDRAWAL OUTLOOK ON' in output
    assert 'PER YEAR' not in output  # the question for it is skipped by default
    assert 'HINT' not in output
    assert 'Run again with a single --return' in messages


def test_disclaimer_is_shown_once_instead_of_per_output(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return _text(_output(tui)), str(tui.query_one('#disclaimer', Static).render())

    output, disclaimer = asyncio.run(drive())

    assert 'non-binding' not in output
    assert disclaimer.startswith('All results are non-binding')


def test_validation_results_are_listed(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 100.0}]}}}})

    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return _text(tui.query_one('#validation'))

    validation = asyncio.run(drive())

    assert 'ERR Tagesgeld' in validation


def test_command_and_option_are_completed(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'view sec', 'right', *' --fields Name,Shares --in-', 'right', 'enter')

    assert 'ACTIVE SECURITIES' in output
    assert 'NVIDIA Corp. 2.0000' in output
    assert 'Dow Jones' not in output


def test_header_click_sorts_a_table_and_a_second_click_reverses(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[list[str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            accounts = _output(tui).query(DataTable).first(DataTable)
            orders = []
            for _ in range(2):
                await pilot.click(accounts, offset=(3, 1))
                orders.append([str(accounts.get_row_at(i)[0]).strip() for i in range(accounts.row_count - 1)])  # without the total row
            return orders

    ascending, descending = asyncio.run(drive())

    assert ascending == sorted(ascending)
    assert descending == ascending[::-1]


def test_enter_on_a_deposit_account_shows_its_cash_flows(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Tagesgeld')
            return _text(_output(tui))

    assert 'CASH FLOWS' in asyncio.run(drive())


def test_enter_on_a_security_simulates_its_sale_with_the_security_preset(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, object, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Mercedes')
            return _text(_output(tui)), tui.query('_Panel.-active _Parameters Select').first(Select).value, _line(tui)

    output, security_id, line = asyncio.run(drive())

    assert 'Sells every share you hold of Mercedes Benz Group AG' in output
    assert line == f'simulate share-sell {security_id}'


def test_enter_on_a_total_row_does_nothing(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'VAP', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'TOTAL')
            return _text(_output(tui))

    assert 'ESTIMATED TAXES ON VORABPAUSCHALE' in asyncio.run(drive())


def _run_and_change(tui: PortfolioTerminalApp, command: str, field: str, *keys: str) -> tuple[str, str]:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*command, 'enter')
            await _settle(tui, pilot)
            tui.query(field).last().focus()
            await pilot.press(*keys)
            await _settle(tui, pilot)
            return _line(tui), _text(_output(tui))

    return asyncio.run(drive())


def test_changed_flag_parameter_reruns_the_command(tui: PortfolioTerminalApp) -> None:
    line, output = _run_and_change(tui, 'view securities --in-stock', '_Panel.-active _Parameters Checkbox.-on', 'space')

    assert line == 'view securities'
    assert 'Dow Jones' in output


def test_changed_text_parameter_reruns_the_command(tui: PortfolioTerminalApp) -> None:
    line, output = _run_and_change(tui, 'view securities --in-stock', '_Panel.-active _Parameters Input', *'2024-01-01', 'enter')

    assert line == 'view securities --by 2024-01-01 --in-stock'
    assert 'ACTIVE SECURITIES' in output


def test_chosen_fields_rerun_the_command(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC --in-stock', 'enter')
            await _settle(tui, pilot)
            fields = await _open_fields(tui, pilot)
            fields.select('shares')
            fields.select('name')
            await pilot.press('escape')
            await _settle(tui, pilot)
            return _line(tui), _text(_output(tui))

    line, output = asyncio.run(drive())

    assert line == 'view securities --in-stock --fields name,shares'
    assert 'NVIDIA Corp. 2.0000' in output


def test_unchanged_parameter_does_not_rerun_the_command(tui: PortfolioTerminalApp) -> None:
    line, _ = _run_and_change(tui, 'view securities --in-stock --inactive', '_Panel.-active _Parameters Input', 'tab')

    assert line == 'view securities --in-stock --inactive'


def test_parameters_show_the_defaults_in_use(tui: PortfolioTerminalApp) -> None:
    async def drive() -> dict[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'simulate vap --year 2023', 'enter')
            await _settle(tui, pilot)
            return _placeholders(tui)

    placeholders = asyncio.run(drive())

    assert placeholders['Base rate'] == '2.55'  # the one of the given year
    assert placeholders['Tax rate'] == '26.375'
    assert placeholders['Allowance'] == '1000.0'


def test_parameters_show_the_defaults_of_the_config_file(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {
        'tax': {'rate': 25.0}, 'commands': {'simulate': {'pmt': {'end-date': '2060-01-01', 'expected-return': 5.0, 'volatility': 15.0}}}})

    async def drive() -> dict[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'OUTL --return 4 --paths 10', 'enter')
            await _settle(tui, pilot)
            return _placeholders(tui)

    placeholders = asyncio.run(drive())

    assert placeholders['End date'] == '2060-01-01'
    assert placeholders['Expected return'] == '5.0'
    assert placeholders['Volatility'] == '15.0'
    assert placeholders['Tax rate'] == '25.0'


def test_command_without_parameters_shows_none(tui: PortfolioTerminalApp) -> None:
    async def drive() -> bool:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'TAX', 'enter')
            await _settle(tui, pilot)
            return bool(tui.query_one('_Panel.-active _Parameters').display)

    assert not asyncio.run(drive())


def test_hidden_parameters_stay_hidden_for_the_next_command(tui: PortfolioTerminalApp) -> None:
    async def drive() -> bool:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            await pilot.press('f3', 'f2', *'ACCT', 'enter')
            await _settle(tui, pilot)
            return not tui.query_one('_Panel.-active _Parameters').display

    assert asyncio.run(drive())


def test_commands_run_while_the_validation_is_pending(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()

    def validate_accounts(*_: object) -> dict[str, object]:
        while not release.wait(0.01):
            logging.warning('logged by the validation')
        return {}

    monkeypatch.setattr('pp_terminal.tui.validate_accounts', validate_accounts)

    async def drive() -> tuple[str, str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await pilot.press('f5')
            await pilot.pause()
            while any(not worker.is_finished for worker in tui.workers if worker.group != 'background'):
                await pilot.pause(0.05)
            output, title, messages = _text(_output(tui)), str(tui.query_one('#notes', Collapsible).title), _messages(tui)
            release.set()
            await _settle(tui, pilot)
            return output, title, messages

    output, title, messages = asyncio.run(drive())

    assert 'ACCOUNTS' in output
    assert 'VALIDATION running…' in title
    assert 'logged by the validation' not in messages


def test_configured_theme_colors_the_cells(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'tui': {'theme': 'nord'}})
    _run(tui)

    assert tui.theme == 'nord'
    assert str(tui.console.get_style('negative')) == tui.get_css_variables()['error'].lower()


def test_unknown_theme_is_rejected(request: TopRequest) -> None:
    with pytest.raises(InputError, match='tui theme "bloomberg" not found'):
        _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'tui': {'theme': 'bloomberg'}})


def test_cleared_parameter_shows_the_default_then_in_use(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'tax': {'rate': 20.0}})

    async def drive() -> tuple[str, dict[str, str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'simulate vap --year 2023 --tax-rate 25', 'enter')
            await _settle(tui, pilot)
            tax_rate = next(row.query_one(Input) for row in tui.query('_Panel.-active _Parameters Horizontal') if str(row.query_one(Label).render()) == 'Tax rate')
            tax_rate.focus()
            tax_rate.clear()
            await pilot.press('enter')
            await _settle(tui, pilot)
            return _line(tui), _placeholders(tui)

    line, placeholders = asyncio.run(drive())

    assert line == 'simulate vap --year 2023'
    assert placeholders['Tax rate'] == '20.0'


def test_messages_of_a_previous_result_are_not_counted(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'VAP', 'enter')
            await _settle(tui, pilot)
            await pilot.press(*'TAX', 'enter')
            await _settle(tui, pilot)
            return str(tui.query_one('#notes', Collapsible).title)

    assert 'MESSAGES 0' in asyncio.run(drive())


def test_untouched_parameter_does_not_rerun_a_command_with_a_preset_choice(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[str] = []
    run_command = tui.run_command

    def record(line: str, panel: object) -> object:
        runs.append(line)
        return run_command(line, panel)

    monkeypatch.setattr(tui, 'run_command', record)

    async def drive() -> None:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Mercedes')
            tui.query('_Panel.-active _Parameters Input').first(Input).focus()
            await pilot.press('enter')
            await _settle(tui, pilot)

    asyncio.run(drive())

    assert runs[2:] == [runs[2]]  # only the share sale chosen by the row


def test_logged_warnings_are_shown_apart_from_the_output(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'validate --rule price-staleness', 'enter')
            await _settle(tui, pilot)
            return _text(_output(tui)), _messages(tui)

    output, messages = asyncio.run(drive())

    assert 'No rules of type(s) price-staleness configured' in messages
    assert 'No rules' not in output


def test_messages_of_a_row_are_shown_once_it_is_highlighted(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 400.0}]}}}})

    async def drive() -> tuple[list[str], list[str], str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            table = _output(tui).query(DataTable).first(DataTable)
            markers = [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
            colored = _colored_cells(table)
            assert _backgrounds(table) == {Color.parse(tui.get_css_variables()['error']).rich_color.name}
            table.focus()
            table.move_cursor(row=next(i for i in range(table.row_count) if 'Tagesgeld' in _row(table, i)))
            await pilot.pause()
            detail = str(table.border_subtitle)
            table.move_cursor(row=table.row_count - 1)  # the total
            await pilot.pause()
            return markers, colored, detail, str(table.border_subtitle)

    markers, colored, detail, total_detail = asyncio.run(drive())

    assert '▌' in markers
    assert sorted(colored) == sorted([format_money(2000.0, 'GBP'), format_money(500.0, 'EUR'), format_money(593.87, 'EUR')])  # the balances over the limit, each in the column of its currency
    assert 'ERR' in detail and 'exceeds limit' in detail  # in the border of its table
    assert 'ERR' not in total_detail


def test_tab_restores_the_values_entered_last(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC --in-stock', 'enter')
            await _settle(tui, pilot)
            await pilot.click('#menu-0')
            await _settle(tui, pilot)
            await pilot.click('#menu-1')
            await _settle(tui, pilot)
            return _line(tui)

    assert asyncio.run(drive()) == 'view securities --in-stock'


def test_values_entered_last_are_the_defaults_of_the_next_start(request: TopRequest) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    _run(_tui(xml_file), *'SEC --in-stock', 'enter')

    async def drive(keys: tuple[str, ...]) -> str:
        tui = _tui(xml_file)
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*keys)
            await _settle(tui, pilot)
            return _line(tui)

    assert asyncio.run(drive((*'SEC', 'enter'))) == 'view securities --in-stock'
    assert asyncio.run(drive((*'SEC --inactive', 'enter'))) == 'view securities --inactive'


def test_unreadable_saved_values_are_left_out(request: TopRequest, tmp_path: Path) -> None:
    (tmp_path / 'pp-terminal').mkdir()
    (tmp_path / 'pp-terminal' / 'tui.json').write_text('{"cut off', encoding='utf-8')

    assert 'BALANCES ON ACTIVE ACCOUNTS' in _run(_tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'))


def test_checked_values_are_colored_in_an_ansi_theme(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml',
               {'tui': {'theme': 'ansi-dark'}, 'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 400.0}]}}}})

    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return _colored_cells(_output(tui).query(DataTable).first(DataTable))

    assert format_money(500.0, 'EUR') in asyncio.run(drive())


def test_fields_of_the_start_are_chosen_from_the_list_once_listed(tui: PortfolioTerminalApp) -> None:
    async def drive() -> int:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return len(tui.query('_Panel.-active _Parameters Button'))

    assert asyncio.run(drive()) == 1


def test_enter_on_a_withdrawal_plan_shows_its_outlook(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'PMT --return 3 --return 5 --end-date 2060-01-01 --tax-rate 25', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, '5.00')
            return _line(tui), _text(_output(tui))

    line, output = asyncio.run(drive())

    assert line.startswith('simulate pmt-outlook --end-date 2060-01-01 --tax-rate 25')
    assert line.endswith('--return 5')
    assert 'Missing: Expected Annual Real Return of the Market (%)' in output  # nothing configured for the market


def test_chosen_fields_keep_their_order_and_are_quoted(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'view': {'securities': {'fields': ['shares', 'name']}}}})

    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            fields = await _open_fields(tui, pilot)
            fields.select(next(str(fields.get_option_at_index(i).value) for i in range(fields.option_count) if ' ' in str(fields.get_option_at_index(i).value)))
            await pilot.press('escape')
            await _settle(tui, pilot)
            return _line(tui)

    line = asyncio.run(drive())

    assert line.startswith("view securities --fields 'shares,name,")


def test_fields_configured_by_attribute_id_are_chosen_from_the_list(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml',
               {'commands': {'view': {'securities': {'fields': ['Name', 'c1c24e1e-0901-4cf1-a9af-9d13d50ef63e']}}}})

    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            return (await _open_fields(tui, pilot)).selected

    assert asyncio.run(drive()) == ['name', 'TER']


def test_accounts_with_messages_on_the_first_row_are_shown(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 300.0}]}}}})

    assert 'BALANCES ON ACTIVE ACCOUNTS' in _run(tui)


def test_markers_stay_on_their_rows_when_empty_rows_are_left_out(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'securities': {'rules': [{'type': 'cost-basis-limit', 'value': 1.0}]}}}})

    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC --inactive --fields Shares,Vap,Messages', 'enter')
            await _settle(tui, pilot)
            table = _output(tui).query(DataTable).first(DataTable)
            return [_row(table, i) for i in range(table.row_count)]

    rows = asyncio.run(drive())

    assert any(row.startswith('▌ 20.0000') for row in rows)  # the one of Amazon, holding shares


def test_only_the_checked_value_is_colored(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'securities': {'rules': [
        {'type': 'cost-basis-limit', 'value': 1.0, 'severity': 'warning'}]}}}})

    async def drive() -> tuple[list[str], list[str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC --in-stock --fields Name,CostBasis,Messages', 'enter')
            await _settle(tui, pilot)
            table = _output(tui).query(DataTable).first(DataTable)
            assert _backgrounds(table) == {Color.parse(tui.get_css_variables()['warning']).rich_color.name}
            return _colored_cells(table), [str(table.get_row_at(i)[2]).strip() for i in range(table.row_count - 1)]  # without the total row

    colored, cost_bases = asyncio.run(drive())

    assert colored == cost_bases


def test_enter_on_a_row_below_a_left_out_one_takes_its_own_account(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'transaction_types.ids.xml')

    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'ACCT --inactive --fields AccountId,Balance', 'enter')  # leaves out the depot without a balance
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'sign-account-uuid-001')
            return _line(tui)

    assert asyncio.run(drive()) == 'view cash-flows --account sign-account-uuid-001'


def test_unwritable_state_does_not_stop_the_tui(request: TopRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    not_a_directory = tmp_path / 'state'
    not_a_directory.write_text('', encoding='utf-8')
    monkeypatch.setenv('XDG_STATE_HOME', str(not_a_directory))

    assert 'BALANCES ON ACTIVE ACCOUNTS' in _run(_tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'))


def test_outlook_of_a_withdrawal_plan_takes_neither_its_other_returns_nor_its_allowance(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'PMT --return=3 --return=5 --allowance=200 --end-date 2060-01-01 --tax-rate 25', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, '5.00')
            return _line(tui)

    assert asyncio.run(drive()) == 'simulate pmt-outlook --end-date 2060-01-01 --tax-rate 25 --return 5'


def test_warnings_logged_by_the_validation_are_listed(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def validate_accounts(*_: object) -> dict[str, object]:
        logging.getLogger('pp_terminal.validation.rules').warning('"Tagesgeld" has invalid date value: someday')
        return {}

    monkeypatch.setattr('pp_terminal.tui.validate_accounts', validate_accounts)

    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return _text(tui.query_one('#validation'))

    lines = asyncio.run(drive()).splitlines()

    assert any(line.startswith('WARN') and line.endswith('"Tagesgeld" has invalid date value: someday') for line in lines)


def test_switched_theme_colors_the_cells_already_shown(request: TopRequest) -> None:
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 400.0}]}}}})

    async def drive() -> tuple[set[str], str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            for theme in ('nord', 'gruvbox'):
                tui.theme = theme
                await pilot.pause()
            error = tui.get_css_variables()['error']
            return _backgrounds(_output(tui).query(DataTable).first(DataTable)), error, str(tui.console.get_style('negative'))

    backgrounds, error, negative = asyncio.run(drive())

    assert backgrounds == {Color.parse(error).rich_color.name}
    assert negative == error.lower()


def test_title_shows_the_version(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return str(tui.query_one('#title', Static).render())

    assert asyncio.run(drive()).startswith(f'PP-TERMINAL {__version__} │ kommer.ids.xml')


def test_function_key_shows_and_hides_the_keys(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[int]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            shown = []
            for _ in range(2):
                await pilot.press('f1')
                await pilot.pause()
                shown.append(len(tui.screen.query('HelpPanel')))
            return shown

    assert asyncio.run(drive()) == [1, 0]


def test_failing_validation_is_listed_instead_of_closing_the_tui(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def validate_accounts(*_: object) -> dict[str, object]:
        raise InputError('broken rule')

    monkeypatch.setattr('pp_terminal.tui.validate_accounts', validate_accounts)

    async def drive() -> tuple[bool, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return tui.is_running, _text(tui.query_one('#validation'))

    is_running, validation = asyncio.run(drive())

    assert is_running
    assert 'ERR' in validation and 'broken rule' in validation


def test_failing_field_list_does_not_close_the_tui(tui: PortfolioTerminalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def prepare_accounts_df(*_: object, **__: object) -> None:
        raise InputError('broken accounts')

    monkeypatch.setattr('pp_terminal.commands.view_accounts.prepare_accounts_df', prepare_accounts_df)

    async def drive() -> bool:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return tui.is_running

    assert asyncio.run(drive())


def test_enter_on_a_row_drills_down_from_the_command_shown_not_the_one_queued(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            setattr(_panel(tui), 'line', 'view securities "unbalanced')  # queued while another panel runs, the accounts are still shown
            await _choose_row(tui, pilot, 'Tagesgeld')
            return _text(_output(tui))

    assert 'CASH FLOWS' in asyncio.run(drive())


def test_vap_of_a_security_with_deviating_paid_tax_is_colored(request: TopRequest, tmp_path: Path) -> None:
    csv_file = tmp_path / 'paid_taxes.csv'
    csv_file.write_text('isin;year;deemed_income\nUS0231351067;2024;2.4033779\n', encoding='utf-8')  # only Amazon matches
    tui = _tui(request.path.parent.parent / 'fixtures' / 'kommer.ids.xml', {'tax': {'files': [str(csv_file)]}, 'commands': {'validate': {'securities': {'rules': [
        {'type': 'paid-tax-validation', 'severity': 'warning', 'tolerance': 0.001}]}}}})

    async def drive() -> tuple[list[str], list[str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'VAP --year 2024 --base-rate 2.29 --tax-rate 26.375 --exempt-rate 0 --allowance 0', 'enter')
            await _settle(tui, pilot)
            table = _output(tui).query(DataTable).first(DataTable)
            return [cell.split()[-1] for cell in _colored_cells(table)], [_row(table, i) for i in range(table.row_count)]

    colored, rows = asyncio.run(drive())

    marked = [row for row in rows if row.startswith('▌')]
    assert len(marked) == len(rows) - 3  # not Amazon, the total and the account balance
    assert colored == [row.split()[-1] for row in marked]  # the Vorabpauschale of the security


def test_choosing_a_news_article_opens_it_in_the_browser(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            with patch('pp_terminal.data.news_feed.fetch_feed', return_value=RSS):
                await pilot.press(*'news --feed https://example.com/rss.xml', 'enter')
                await _settle(tui, pilot)
            with patch.object(tui, 'open_url') as open_url:
                await _choose_row(tui, pilot, 'Older article')
                await _choose_row(tui, pilot, 'Undated article')  # without a link
            return [call.args[0] for call in open_url.call_args_list]

    assert asyncio.run(drive()) == ['https://example.com/older']
