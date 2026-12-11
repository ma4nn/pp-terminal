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
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typer
from _pytest.fixtures import TopRequest
from textual.pilot import Pilot
from textual.dom import DOMNode
from textual.widgets import Collapsible, DataTable, Input, Label, Select, SelectionList, Static, Tab, Tabs
from typer.main import get_command

from pp_terminal.exceptions import InputError
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.main import app
from pp_terminal.output.strategy import RichOutputStrategy
from pp_terminal.tui import PortfolioTerminalApp
from pp_terminal.utils.config import load_config


def _tui(xml_file: Path, config: dict[str, Any] | None = None) -> PortfolioTerminalApp:
    obj = SimpleNamespace(source_file=xml_file, portfolio=PpPortfolioBuilder().construct(xml_file),
                          output=RichOutputStrategy(), config=load_config(config or {}))
    return PortfolioTerminalApp(typer.Context(get_command(app), obj=obj))


@pytest.fixture(name='tui')
def provide_tui(request: TopRequest) -> PortfolioTerminalApp:
    return _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml')


def _text(container: DOMNode) -> str:
    lines = []
    for widget in container.query('Static, DataTable'):
        if isinstance(widget, DataTable):
            lines.append(str(widget.border_title))
            lines.extend(' '.join(str(cell) for cell in widget.get_row_at(i)) for i in range(widget.row_count))
        else:
            lines.append(str(widget.render()))

    return '\n'.join(lines)


def _line(tui: PortfolioTerminalApp) -> str:
    return str(tui.query_one('#parameters').border_title).removeprefix('PARAMETERS │ ')


def _messages(tui: PortfolioTerminalApp) -> str:
    return _text(tui.query_one('#messages'))


def _placeholders(tui: PortfolioTerminalApp) -> dict[str, str]:
    return {str(row.query_one(Label).render()): str(row.query_one(Input).placeholder) for row in tui.query('#parameters Horizontal') if row.query(Input)}


async def _settle(tui: PortfolioTerminalApp, pilot: Pilot[None]) -> None:
    await pilot.pause()
    while any(not worker.is_finished for worker in tui.workers):
        await pilot.pause(0.05)
    await pilot.pause()


async def _open_fields(tui: PortfolioTerminalApp, pilot: Pilot[None]) -> SelectionList[str]:
    await pilot.click('#parameters Button')
    await pilot.pause()
    return tui.screen.query_one(SelectionList)


async def _choose_row(tui: PortfolioTerminalApp, pilot: Pilot[None], text: str) -> None:
    table = tui.query('#output DataTable').first(DataTable)
    table.focus()
    table.move_cursor(row=next(i for i in range(table.row_count) if text in ' '.join(str(cell) for cell in table.get_row_at(i))))
    await pilot.press('enter')
    await _settle(tui, pilot)


def _run(tui: PortfolioTerminalApp, *keys: str, overlapping_commands: tuple[str, ...] = ()) -> str:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)  # the accounts shown on start
            await pilot.press(*keys)
            for command in overlapping_commands:  # the pilot would wait for each command to finish
                tui.action_execute(command)
            await _settle(tui, pilot)
            return _text(tui.query_one('#output'))

    return asyncio.run(drive())


def test_start_shows_the_accounts(tui: PortfolioTerminalApp) -> None:
    output = _run(tui)

    assert 'BALANCES ON ACTIVE ACCOUNTS' in output
    assert 'Tagesgeld' in output


def test_start_with_an_empty_portfolio_shows_no_data(request: TopRequest) -> None:
    output = _run(_tui(request.path.parent / 'fixtures' / 'empty.ids.xml'))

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
            return _line(tui), _text(tui.query_one('#output'))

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


def test_help_fits_into_the_output_panel(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, 'f1')

    assert max(len(line) for line in output.splitlines()) <= 146


def test_brackets_in_a_command_do_not_crash(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *"""view accounts --fields '[/x],[A="'""", 'enter')

    assert "not found" in output


def test_typed_command_shows_its_output(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'view securities --in-stock', 'enter')

    assert 'ACTIVE SECURITIES' in output
    assert 'NVIDIA Corp. 918422 2.0000' in output
    assert 'TOTAL' in output


def test_function_key_runs_a_command(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, 'f3')

    assert 'ACTIVE SECURITIES' in output


def test_unknown_command_is_reported_instead_of_crashing(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'nonsense', 'enter')

    assert "No such command 'nonsense'" in output


def test_unknown_subcommand_is_reported_instead_of_crashing(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'view nonsense', 'enter')

    assert "No such command 'nonsense'" in output


def test_missing_value_without_default_is_reported(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'simulate interest --year 2024', 'enter')

    assert 'Missing: Interest Rate (%), enter it in the parameters' in output


def test_questions_are_answered_with_their_default(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'VAP', 'enter')
            await _settle(tui, pilot)
            return _text(tui.query_one('#output')), _messages(tui)

    output, messages = asyncio.run(drive())

    assert 'ESTIMATED TAXES ON VORABPAUSCHALE' in output
    assert 'Tax Rate' not in output + messages


def test_root_option_is_rejected(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'--version', 'enter')

    assert '"--version" is not available inside the tui' in output


def test_command_is_ignored_while_another_one_is_running(tui: PortfolioTerminalApp) -> None:
    stdin = sys.stdin

    output = _run(tui, overlapping_commands=('view accounts', 'view securities'))

    assert 'ACTIVE SECURITIES' not in output
    assert sys.stdin is stdin


def test_hints_and_warnings_are_shown_apart_from_the_output(tui: PortfolioTerminalApp) -> None:
    command = 'simulate pmt-outlook --return 3 --return 5 --expected-return 5 --volatility 15 --end-date 2060-01-01 --tax-rate 25 --paths 10 --seed 1'

    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*command, 'enter')
            await _settle(tui, pilot)
            return _text(tui.query_one('#output')), _messages(tui)

    output, messages = asyncio.run(drive())

    assert 'AMORTIZATION WITHDRAWAL OUTLOOK ON' in output
    assert 'PER YEAR' not in output  # the question for it is skipped by default
    assert 'HINT' not in output
    assert 'Run again with a single --return' in messages


def test_disclaimer_is_shown_once_instead_of_per_output(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return _text(tui.query_one('#output')), str(tui.query_one('#disclaimer', Static).render())

    output, disclaimer = asyncio.run(drive())

    assert 'non-binding' not in output
    assert disclaimer.startswith('All results are non-binding')


def test_validation_results_are_listed(request: TopRequest) -> None:
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 100.0}]}}}})

    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            return _text(tui.query_one('#validation'))

    validation = asyncio.run(drive())

    assert 'ERR  Tagesgeld' in validation


def test_command_and_option_are_completed(tui: PortfolioTerminalApp) -> None:
    output = _run(tui, *'view sec', 'right', *' --fields Name,Shares --in-', 'right', 'enter')

    assert 'ACTIVE SECURITIES' in output
    assert 'NVIDIA Corp. 2.0000' in output
    assert 'Dow Jones' not in output


def test_header_click_sorts_a_table_and_a_second_click_reverses(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[list[str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            accounts = tui.query('#output DataTable').first(DataTable)
            orders = []
            for _ in range(2):
                await pilot.click(accounts, offset=(3, 1))
                orders.append([str(accounts.get_row_at(i)[0]) for i in range(accounts.row_count - 1)])  # without the total row
            return orders

    ascending, descending = asyncio.run(drive())

    assert ascending == sorted(ascending)
    assert descending == ascending[::-1]


def test_enter_on_a_deposit_account_shows_its_cash_flows(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Tagesgeld')
            return _text(tui.query_one('#output'))

    assert 'CASH FLOWS' in asyncio.run(drive())


def test_enter_on_a_security_simulates_its_sale_with_the_security_preset(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, object, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Mercedes')
            return _text(tui.query_one('#output')), tui.query('#parameters Select').first(Select).value, _line(tui)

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
            return _text(tui.query_one('#output'))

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
            return _line(tui), _text(tui.query_one('#output'))

    return asyncio.run(drive())


def test_changed_flag_parameter_reruns_the_command(tui: PortfolioTerminalApp) -> None:
    line, output = _run_and_change(tui, 'view securities --in-stock', '#parameters Checkbox.-on', 'space')

    assert line == 'view securities'
    assert 'Dow Jones' in output


def test_changed_text_parameter_reruns_the_command(tui: PortfolioTerminalApp) -> None:
    line, output = _run_and_change(tui, 'view securities --in-stock', '#parameters Input', *'2024-01-01', 'enter')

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
            return _line(tui), _text(tui.query_one('#output'))

    line, output = asyncio.run(drive())

    assert line == 'view securities --in-stock --fields name,shares'
    assert 'NVIDIA Corp. 2.0000' in output


def test_unchanged_parameter_does_not_rerun_the_command(tui: PortfolioTerminalApp) -> None:
    line, _ = _run_and_change(tui, 'view securities --in-stock --inactive', '#parameters Input', 'tab')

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
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {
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
            await pilot.press('f4')
            await _settle(tui, pilot)
            return bool(tui.query_one('#parameters').display)

    assert not asyncio.run(drive())


def test_configured_theme_colors_the_cells(request: TopRequest) -> None:
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'tui': {'theme': 'nord'}})
    _run(tui)

    assert tui.theme == 'nord'
    assert str(tui.console.get_style('negative')) == tui.get_css_variables()['error'].lower()


def test_unknown_theme_is_rejected(request: TopRequest) -> None:
    with pytest.raises(InputError, match='tui theme "bloomberg" not found'):
        _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'tui': {'theme': 'bloomberg'}})


def test_cleared_parameter_shows_the_default_then_in_use(request: TopRequest) -> None:
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'tax': {'rate': 20.0}})

    async def drive() -> tuple[str, dict[str, str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'simulate vap --year 2023 --tax-rate 25', 'enter')
            await _settle(tui, pilot)
            tax_rate = next(row.query_one(Input) for row in tui.query('#parameters Horizontal') if str(row.query_one(Label).render()) == 'Tax rate')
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

    def record(line: str) -> object:
        runs.append(line)
        return run_command(line)

    monkeypatch.setattr(tui, 'run_command', record)

    async def drive() -> None:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Mercedes')
            tui.query('#parameters Input').first(Input).focus()
            await pilot.press('enter')
            await _settle(tui, pilot)

    asyncio.run(drive())

    assert runs[2:] == [runs[2]]  # only the share sale chosen by the row


def test_tab_chosen_while_a_command_runs_is_not_selected(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            busy = tui.run_worker(asyncio.sleep(5))  # stands for a command still running
            await pilot.click('#menu-1')
            await pilot.pause()
            menu = tui.query_one('#menu', Tabs)
            busy.cancel()
            return str(menu.query_one(f'#{menu.active}', Tab).label)

    assert asyncio.run(drive()) == 'ACCT'


def test_logged_warnings_are_shown_apart_from_the_output(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'validate --rule price-staleness', 'enter')
            await _settle(tui, pilot)
            return _text(tui.query_one('#output')), _messages(tui)

    output, messages = asyncio.run(drive())

    assert 'No rules of type(s) price-staleness configured' in messages
    assert 'No rules' not in output


def test_messages_of_a_row_are_shown_once_it_is_highlighted(request: TopRequest) -> None:
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 400.0}]}}}})

    async def drive() -> tuple[list[str], str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            table = tui.query('#output DataTable').first(DataTable)
            markers = [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
            table.focus()
            table.move_cursor(row=next(i for i in range(table.row_count) if 'Tagesgeld' in str(table.get_row_at(i)[1])))
            await pilot.pause()
            return markers, str(tui.query_one('#detail', Static).render())

    markers, detail = asyncio.run(drive())

    assert '●' in markers
    assert 'ERR' in detail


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


def test_enter_on_a_withdrawal_plan_shows_its_outlook(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'PMT --return 3 --return 5 --end-date 2060-01-01 --tax-rate 25', 'enter')
            await _settle(tui, pilot)
            await _choose_row(tui, pilot, '5.00')
            return _line(tui), _text(tui.query_one('#output'))

    line, output = asyncio.run(drive())

    assert line.startswith('simulate pmt-outlook --end-date 2060-01-01 --tax-rate 25')
    assert line.endswith('--return 5')
    assert 'Missing: Expected Annual Real Return of the Market (%)' in output  # nothing configured for the market


def test_chosen_fields_keep_their_order_and_are_quoted(request: TopRequest) -> None:
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'view': {'securities': {'fields': ['shares', 'name']}}}})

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
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml',
               {'commands': {'view': {'securities': {'fields': ['Name', 'c1c24e1e-0901-4cf1-a9af-9d13d50ef63e']}}}})

    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC', 'enter')
            await _settle(tui, pilot)
            return (await _open_fields(tui, pilot)).selected

    assert asyncio.run(drive()) == ['name', 'TER']


def test_accounts_with_messages_on_the_first_row_are_shown(request: TopRequest) -> None:
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 300.0}]}}}})

    assert 'BALANCES ON ACTIVE ACCOUNTS' in _run(tui)


def test_markers_stay_on_their_rows_when_empty_rows_are_left_out(request: TopRequest) -> None:
    tui = _tui(request.path.parent / 'fixtures' / 'kommer.ids.xml', {'commands': {'validate': {'securities': {'rules': [{'type': 'cost-basis-limit', 'value': 1.0}]}}}})

    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'SEC --inactive --fields Shares,Vap,Messages', 'enter')
            await _settle(tui, pilot)
            table = tui.query('#output DataTable').first(DataTable)
            return [' '.join(str(cell) for cell in table.get_row_at(i)) for i in range(table.row_count)]

    rows = asyncio.run(drive())

    assert any(row.startswith('● 20.0000') for row in rows)  # the one of Amazon, holding shares
