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

from _pytest.fixtures import TopRequest
from textual.widgets import Tab, Tabs

from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _tui, _text, _line, _output, _titles, _settle, _choose_row, _run, _run_panels


def test_split_panel_keeps_its_result_beside_the_following_ones(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[list[str], list[str], list[str], str, str, bool]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press(*'PMT --return 3 --end-date 2050-01-01 --tax-rate 25', 'enter')
            await _settle(tui, pilot)
            await pilot.press('f6')
            await _settle(tui, pilot)
            await pilot.press(*'PMT --return 3 --end-date 2060-01-01 --tax-rate 25', 'enter')
            await _settle(tui, pilot)
            first, second = tui.query('_Panel')
            tables = [str(table.border_title) for table in tui.query('_Panel DataTable')]
            lines = []
            for key in ('alt+1', 'alt+2'):
                await pilot.press(key)
                lines.append(_line(tui))
            return _titles(tui), tables, lines, _text(first), _text(second), first.region.y == second.region.y

    titles, tables, lines, first, second, is_beside = asyncio.run(drive())

    assert titles == ['1 │ WITHDRAWAL PLAN', '2 │ WITHDRAWAL PLAN']  # the command instead of its line
    assert all(table.startswith('AMORTIZATION WITHDRAWAL ON') for table in tables)  # the result
    assert lines == ['simulate pmt --return 3 --end-date 2050-01-01 --tax-rate 25', 'simulate pmt --return 3 --end-date 2060-01-01 --tax-rate 25']
    assert '2050-01-01' in first
    assert '2060-01-01' in second
    assert is_beside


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
            await pilot.press(*'SEC --in-stock', 'enter')
            await _settle(tui, pilot)
            await pilot.click(tui.query('_Panel').first())
            await _settle(tui, pilot)
            menu = tui.query_one('#menu', Tabs)
            return _line(tui), str(menu.query_one(f'#{menu.active}', Tab).label)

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


def test_panels_are_restored_on_the_next_start(request: TopRequest) -> None:
    xml_file = request.path.parent.parent / 'fixtures' / 'kommer.ids.xml'
    _run_panels(_tui(xml_file), 'f6', *'SEC', 'enter')

    titles, outputs, active = _run_panels(_tui(xml_file))

    assert titles == ['1 │ ACCOUNTS', '2 │ SECURITIES']
    assert 'ACTIVE SECURITIES' in outputs[1]
    assert active == 1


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
