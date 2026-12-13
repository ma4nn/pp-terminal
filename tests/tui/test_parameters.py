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

from textual.widgets import Input, Label, SelectionList

from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _tui, _output_text, _line, _placeholders, _settle, _enter, _open_fields, _choose_row, _inspect


def _parameters_shown(tui: PortfolioTerminalApp) -> bool:
    return bool(tui.query_one('_Panel.-active _Parameters').display)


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


def _run_and_change(tui: PortfolioTerminalApp, command: str, field: str, *keys: str) -> tuple[str, str]:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, command)
            tui.query(field).last().focus()
            await pilot.press(*keys)
            await _settle(tui, pilot)
            return _line(tui), _output_text(tui)

    return asyncio.run(drive())


def test_changed_flag_parameter_reruns_the_command(tui: PortfolioTerminalApp) -> None:
    line, output = _run_and_change(tui, 'view securities --in-stock', '_Panel.-active _Parameters Checkbox.-on', 'space')

    assert line == 'view securities'
    assert 'Dow Jones' in output


def test_changed_text_parameter_reruns_the_command(tui: PortfolioTerminalApp) -> None:
    line, output = _run_and_change(tui, 'view securities --in-stock', '_Panel.-active _Parameters Input', *'2024-01-01', 'enter')

    assert line == 'view securities --by 2024-01-01 --in-stock'
    assert 'ACTIVE SECURITIES' in output


def test_unchanged_parameter_does_not_rerun_the_command(tui: PortfolioTerminalApp) -> None:
    line, _ = _run_and_change(tui, 'view securities --in-stock --inactive', '_Panel.-active _Parameters Input', 'tab')

    assert line == 'view securities --in-stock --inactive'


def test_untouched_parameter_does_not_rerun_a_command_with_a_preset_choice(tui: PortfolioTerminalApp, run_lines: list[str]) -> None:
    async def drive() -> None:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC')
            await _choose_row(tui, pilot, 'Mercedes')
            tui.query('_Panel.-active _Parameters Input').first(Input).focus()
            await pilot.press('enter')
            await _settle(tui, pilot)

    asyncio.run(drive())

    assert run_lines[2:] == [run_lines[2]]  # only the share sale chosen by the row


def test_cleared_parameter_shows_the_default_then_in_use() -> None:
    tui = _tui({'tax': {'rate': 20.0}})

    async def drive() -> tuple[str, dict[str, str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'simulate vap --year 2023 --tax-rate 25')
            tax_rate = next(row.query_one(Input) for row in tui.query('_Panel.-active _Parameters Horizontal') if str(row.query_one(Label).render()) == 'Tax rate')
            tax_rate.focus()
            tax_rate.clear()
            await pilot.press('enter')
            await _settle(tui, pilot)
            return _line(tui), _placeholders(tui)

    line, placeholders = asyncio.run(drive())

    assert line == 'simulate vap --year 2023'
    assert placeholders['Tax rate'] == '20.0'


def test_parameters_show_the_defaults_in_use(tui: PortfolioTerminalApp) -> None:
    placeholders = _inspect(tui, _placeholders, 'simulate vap --year 2023')

    assert placeholders['Base rate'] == '2.55'  # the one of the given year
    assert placeholders['Tax rate'] == '26.375'
    assert placeholders['Allowance'] == '1000.0'


def test_parameters_show_the_defaults_of_the_config_file() -> None:
    tui = _tui({'tax': {'rate': 25.0}, 'commands': {'simulate': {'pmt': {'end-date': '2060-01-01', 'expected-return': 5.0, 'volatility': 15.0}}}})

    placeholders = _inspect(tui, _placeholders, 'OUTL --return 4 --paths 10')

    assert placeholders['End date'] == '2060-01-01'
    assert placeholders['Expected return'] == '5.0'
    assert placeholders['Volatility'] == '15.0'
    assert placeholders['Tax rate'] == '25.0'


def test_command_without_parameters_shows_none(tui: PortfolioTerminalApp) -> None:
    assert not _inspect(tui, _parameters_shown, 'TAX')


def test_hidden_parameters_stay_hidden_for_the_next_command(tui: PortfolioTerminalApp) -> None:
    async def drive() -> bool:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC')
            await pilot.press('f3', 'f2')
            await _enter(tui, pilot, 'ACCT')
            return _parameters_shown(tui)

    assert not asyncio.run(drive())


def test_chosen_fields_rerun_the_command(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --in-stock')
            fields = await _open_fields(tui, pilot)
            fields.select('shares')
            fields.select('name')
            await pilot.press('escape')
            await _settle(tui, pilot)
            return _line(tui), _output_text(tui)

    line, output = asyncio.run(drive())

    assert line == 'view securities --in-stock --fields name,shares'
    assert 'NVIDIA Corp. 2.0000' in output


def test_chosen_fields_keep_their_order_and_are_quoted() -> None:
    tui = _tui({'commands': {'view': {'securities': {'fields': ['shares', 'name']}}}})

    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC')
            fields = await _open_fields(tui, pilot)
            fields.select(next(str(fields.get_option_at_index(i).value) for i in range(fields.option_count) if ' ' in str(fields.get_option_at_index(i).value)))
            await pilot.press('escape')
            await _settle(tui, pilot)
            return _line(tui)

    assert asyncio.run(drive()).startswith("view securities --fields 'shares,name,")


def test_moved_fields_change_the_column_order() -> None:
    tui = _tui({'commands': {'view': {'securities': {'fields': ['name', 'shares']}}}})

    async def drive() -> tuple[str, list[str]]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --in-stock')
            fields = await _open_fields(tui, pilot)
            fields.highlighted = 1
            await pilot.press('shift+up', 'shift+up')  # the second one stops at the top
            await pilot.press('escape')
            await _settle(tui, pilot)
            line = _line(tui)
            fields = await _open_fields(tui, pilot)
            return line, [str(fields.get_option_at_index(index).value) for index in range(2)]

    line, reopened = asyncio.run(drive())

    assert line == 'view securities --in-stock --fields shares,name'
    assert reopened == ['shares', 'name']


def test_fields_configured_by_attribute_id_are_chosen_from_the_list() -> None:
    tui = _tui({'commands': {'view': {'securities': {'fields': ['Name', 'c1c24e1e-0901-4cf1-a9af-9d13d50ef63e']}}}})

    async def drive() -> list[str]:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC')
            return (await _open_fields(tui, pilot)).selected

    assert asyncio.run(drive()) == ['name', 'TER']
