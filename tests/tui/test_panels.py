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

from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _tui, _text, _line, _output, _titles, _active_tab, _settle, _enter, _choose_row, _run, _run_panels, _regions


def test_split_panel_keeps_its_result_beside_the_following_ones(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[list[str], list[str], list[str], str, str, bool]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'PMT --return 3 --end-date 2050-01-01 --tax-rate 25')
            await pilot.press('f6')
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'PMT --return 3 --end-date 2060-01-01 --tax-rate 25')
            first, second = tui.query('_Panel')
            tables = [str(table.border_title) for table in tui.query('_Panel DataTable')]
            lines = []
            for key in ('alt+1', 'alt+2'):
                await pilot.press(key)
                lines.append(_line(tui))
            return _titles(tui), tables, lines, _text(_output(tui, 1)), _text(_output(tui, 2)), first.region.y == second.region.y

    titles, tables, lines, first, second, is_beside = asyncio.run(drive())

    assert titles == ['1 │ WITHDRAWAL PLAN', '2 │ WITHDRAWAL PLAN']  # the command instead of its line
    assert all(table.startswith('AMORTIZATION WITHDRAWAL ON') for table in tables)  # the result
    assert lines == ['simulate pmt --return 3 --end-date 2050-01-01 --tax-rate 25', 'simulate pmt --return 3 --end-date 2060-01-01 --tax-rate 25']
    assert '2050-01-01' in first
    assert '2060-01-01' in second
    assert is_beside


def test_only_the_active_panel_shows_its_parameter_fields(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[bool]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6')
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --in-stock')
            panels = tui.query('_Panel')
            return [any(field.display and field.region.height for field in panel.query('_Parameters Input, _Parameters Checkbox')) for panel in panels]

    assert asyncio.run(drive()) == [False, True]


def test_parameters_fit_into_one_line_unless_the_panel_is_too_narrow(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[int, int]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            lines = []
            for line in ('ACCT', 'OUTL'):
                await _enter(tui, pilot, line)
                lines.append(len({cell.region.y for cell in tui.query('_Panel.-active _Parameters Grid > *')}))
            return lines[0], lines[1]

    in_one_line, in_several_lines = asyncio.run(drive())

    assert in_one_line == 1
    assert in_several_lines > 1


def test_activated_panel_without_a_table_takes_the_focus(tui: PortfolioTerminalApp) -> None:
    async def drive() -> bool:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6')
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'view securities --unknown')
            await pilot.press('alt+1')
            await pilot.press('alt+2')
            await pilot.pause()
            return tui.focused is _output(tui, 2)

    assert asyncio.run(drive())


def test_panels_are_stacked_on_a_narrow_screen(tui: PortfolioTerminalApp) -> None:
    async def drive() -> bool:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6')
            await _settle(tui, pilot)
            first, second = tui.query('_Panel')
            return first.region.x == second.region.x and first.region.y < second.region.y

    assert asyncio.run(drive())


def test_clicked_panel_shows_its_parameters(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6')
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --in-stock')
            await pilot.click(tui.query('_Panel').first())
            await _settle(tui, pilot)
            return _line(tui), _active_tab(tui)

    assert asyncio.run(drive()) == ('view accounts', 'ACCT')


def test_chosen_row_is_shown_in_the_next_panel(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str, str]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6')
            await _settle(tui, pilot)
            await pilot.press('f9')
            await _choose_row(tui, pilot, 'Tagesgeld', 1)
            return _text(_output(tui, 1)), _text(_output(tui, 2)), _line(tui)

    first, second, line = asyncio.run(drive())

    assert 'BALANCES ON ACTIVE ACCOUNTS' in first
    assert 'CASH FLOWS' in second
    assert line == 'view accounts'  # the first panel stays the active one


def test_next_panel_follows_the_last_one_with_the_first(tui: PortfolioTerminalApp) -> None:
    _, _, active = _run_panels(tui, 'f6', 'f6', 'f9')

    assert active == 1


def test_panel_number_activates_its_panel(tui: PortfolioTerminalApp) -> None:
    _, _, active = _run_panels(tui, 'f6', 'f6', 'alt+2')

    assert active == 2


def test_number_of_panels_is_limited(tui: PortfolioTerminalApp) -> None:
    titles, _, active = _run_panels(tui, *['f6'] * 5)

    assert len(titles) == 4
    assert active == 4


def test_closed_panel_is_removed_and_the_last_one_is_kept(tui: PortfolioTerminalApp) -> None:
    titles, _, _ = _run_panels(tui, 'f6', 'f6', 'f8', 'f8', 'f8')

    assert titles == ['1 │ ACCOUNTS']


def test_zoom_shows_only_the_active_panel(tui: PortfolioTerminalApp) -> None:
    _, outputs, active = _run_panels(tui, 'f6', *'SEC', 'enter', 'f7')

    assert len(outputs) == 1
    assert 'ACTIVE SECURITIES' in outputs[0]
    assert active == 2


def test_panels_are_restored_on_the_next_start() -> None:
    _run_panels(_tui(), 'f6', *'SEC', 'enter')

    titles, outputs, active = _run_panels(_tui())

    assert titles == ['1 │ ACCOUNTS', '2 │ SECURITIES']
    assert 'ACTIVE SECURITIES' in outputs[1]
    assert active == 1


def test_hidden_parameters_are_hidden_in_all_panels_and_on_the_next_start() -> None:
    async def drive(tui: PortfolioTerminalApp, hide: bool) -> list[bool]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            if hide:
                await pilot.press('f6')
                await _settle(tui, pilot)
                await pilot.press('f3')
                await pilot.press('f9')
                await _settle(tui, pilot)
            return [bool(getattr(panel.query_one('_Parameters'), 'collapsed')) for panel in tui.query('_Panel')]

    assert asyncio.run(drive(_tui(), True)) == [True, True]
    assert asyncio.run(drive(_tui(), False)) == [True, True]


def test_chosen_row_of_a_zoomed_panel_is_shown_in_the_same_panel(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            for key in ('f6', 'f9', 'f7'):
                await pilot.press(key)
                await _settle(tui, pilot)
            await _choose_row(tui, pilot, 'Tagesgeld')
            return _text(_output(tui, 1)), _text(_output(tui, 2))

    first, second = asyncio.run(drive())

    assert 'CASH FLOWS' in first
    assert 'BALANCES ON ACTIVE ACCOUNTS' in second


def test_command_chosen_while_another_one_runs_follows_it(tui: PortfolioTerminalApp) -> None:
    stdin = sys.stdin

    output = _run(tui, overlapping_commands=('view accounts', 'view securities'))

    assert 'ACTIVE SECURITIES' in output
    assert sys.stdin is stdin


def test_split_panel_shows_the_help_of_a_command(tui: PortfolioTerminalApp) -> None:
    _, outputs, _ = _run_panels(tui, *'view accounts --help', 'enter', 'f6')

    assert 'Usage' in outputs[1]



def test_wide_panel_spans_all_columns_above_the_others(tui: PortfolioTerminalApp) -> None:
    wide, second, third = _regions(tui, 'f6', 'f6', 'alt+1', 'ctrl+w')

    assert wide[1] < second[1] == third[1]
    assert wide[0] == second[0]
    assert wide[2] == second[2] + third[2]


def test_wide_panel_between_others_fills_the_row_before_it(tui: PortfolioTerminalApp) -> None:
    first, wide, last = _regions(tui, 'f6', 'f6', 'alt+2', 'ctrl+w')

    assert first[1] < wide[1] < last[1]
    assert first[2] == wide[2] == last[2]


def test_moved_panel_takes_the_place_of_its_neighbour(tui: PortfolioTerminalApp) -> None:
    titles, _, active = _run_panels(tui, *'SEC', 'enter', 'f6', *'ACCT', 'enter', 'alt+2', 'ctrl+left', 'ctrl+left')

    assert titles == ['1 │ ACCOUNTS', '2 │ SECURITIES']
    assert active == 1


def test_panel_keys_leave_the_command_line_to_editing(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, int]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6', *'view accounts', 'ctrl+w')
            return str(getattr(tui.query_one('#command'), 'value')), tui.query_one('_Panel.-active').region.width

    value, width = asyncio.run(drive())

    assert value == 'view '
    assert width < 200


def test_wide_panels_are_restored_on_the_next_start() -> None:
    _run_panels(_tui(), 'f6', 'alt+1', 'ctrl+w')

    first, second = _regions(_tui())

    assert first[1] < second[1]
