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

import pytest

from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _tui, _text, _line, _output, _titles, _active_tab, _settle, _enter, _choose_row, _run_panels, _regions, _press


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
            return [any(field.display and field.region.height for field in panel.query('Parameters Input, Parameters Checkbox')) for panel in panels]

    assert asyncio.run(drive()) == [False, True]


def test_parameters_fit_into_one_line_unless_the_panel_is_too_narrow(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[int, int]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            lines = []
            for line in ('ACCT', 'OUTL'):
                await _enter(tui, pilot, line)
                lines.append(len({cell.region.y for cell in tui.query('_Panel.-active Parameters Grid > *')}))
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


def test_chosen_row_is_shown_in_its_own_panel_and_the_others_are_kept(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, str, str]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6')
            await _settle(tui, pilot)
            await pilot.press('f9')
            await _choose_row(tui, pilot, 'Tagesgeld', 1)
            return _text(_output(tui, 1)), _text(_output(tui, 2)), _line(tui)

    first, second, line = asyncio.run(drive())

    assert 'CASH FLOWS' in first
    assert 'BALANCES ON ACTIVE ACCOUNTS' in second
    assert line.startswith('view cash-flows --account')


@pytest.mark.parametrize('keys, active', [
    (('f6', 'f6', 'f9'), 1),  # the next one after the last one
    (('f6', 'f6', 'alt+2'), 2),
])
def test_panel_is_activated_by_the_next_one_or_its_number(tui: PortfolioTerminalApp, keys: tuple[str, ...], active: int) -> None:
    assert _run_panels(tui, *keys)[2] == active


def test_number_of_panels_is_limited(tui: PortfolioTerminalApp) -> None:
    titles, _, _ = _run_panels(tui, *['f6', 'shift+f6', 'f9'] * 4, width=400)

    assert len(titles) == 8


def test_panel_is_not_split_into_too_narrow_ones(tui: PortfolioTerminalApp) -> None:
    titles, _, _ = _run_panels(tui, 'f6', 'f6', 'f6')

    assert len(titles) == 3


def test_closed_panel_is_removed_and_the_last_one_is_kept(tui: PortfolioTerminalApp) -> None:
    titles, _, _ = _run_panels(tui, 'f6', 'f6', 'f8', 'f8', 'f8')

    assert titles == ['1 │ ACCOUNTS']


def test_zoom_shows_only_the_active_panel(tui: PortfolioTerminalApp) -> None:
    _, outputs, active = _run_panels(tui, 'f6', *'SEC', 'enter', 'f7')

    assert len(outputs) == 1
    assert 'ACTIVE SECURITIES' in outputs[0]
    assert active == 2


def test_panels_are_restored_on_the_next_start() -> None:
    async def drive(tui: PortfolioTerminalApp, *keys: str) -> tuple[list[str], str, int, list[tuple[int, int, int, int]]]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _press(tui, pilot, *keys)
            panels = tui.query('_Panel')
            return (_titles(tui), _text(_output(tui, 2)), [panel.has_class('-active') for panel in panels].index(True) + 1,
                    [(panel.region.x, panel.region.y, panel.region.width, panel.region.height) for panel in panels])

    _, _, _, arranged = asyncio.run(drive(_tui(), 'f6', *'SEC', 'enter', 'shift+f6', 'ctrl+w', 'up', 'escape', 'alt+1', 'ctrl+w', 'right', 'escape', 'alt+2'))
    titles, output, active, regions = asyncio.run(drive(_tui()))

    assert titles == ['1 │ ACCOUNTS', '2 │ SECURITIES', '3 │ SECURITIES']
    assert 'ACTIVE SECURITIES' in output
    assert active == 1
    assert regions == arranged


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
            return [bool(getattr(panel.query_one('Parameters'), 'collapsed')) for panel in tui.query('_Panel')]

    assert asyncio.run(drive(_tui(), True)) == [True, True]
    assert asyncio.run(drive(_tui(), False)) == [True, True]


def test_split_panel_shows_the_help_of_a_command(tui: PortfolioTerminalApp) -> None:
    _, outputs, _ = _run_panels(tui, *'view accounts --help', 'enter', 'f6')

    assert 'Usage' in outputs[1]


def test_panels_are_arranged_in_nested_columns_and_rows(tui: PortfolioTerminalApp) -> None:
    left_top, left_bottom, middle, bottom, right = _regions(tui, 'f6', 'alt+1', 'shift+f6', 'alt+1', 'f6', 'alt+1', 'shift+f6')

    assert left_top[0] == left_bottom[0] == bottom[0] == 0
    assert left_top[1] == middle[1] == right[1] < left_bottom[1] < bottom[1]
    assert left_top[2] + middle[2] == bottom[2] == right[2] == 100
    assert left_top[3] + left_bottom[3] == middle[3]
    assert middle[3] + bottom[3] == right[3]


def test_moved_panel_takes_the_place_of_its_neighbour(tui: PortfolioTerminalApp) -> None:
    titles, _, active = _run_panels(tui, 'f6', *'SEC', 'enter', 'shift+f6', 'alt+3', 'ctrl+w', 'shift+left', 'shift+left', 'escape')

    assert titles == ['1 │ SECURITIES', '2 │ SECURITIES', '3 │ ACCOUNTS']
    assert active == 1


def test_arrows_edit_the_command_line_and_resize_in_the_panel_mode(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, list[tuple[int, int]], str]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            await pilot.press('f6', *'view accounts', 'shift+left', 'ctrl+left', 'ctrl+w', 'left', 'escape', 'x')
            return str(getattr(tui.query_one('#command'), 'value')), [(panel.region.x, panel.region.width) for panel in tui.query('_Panel')], type(tui.screen).__name__

    value, regions, screen = asyncio.run(drive())

    assert value == 'view xaccounts'  # the cursor jumped a word, the key after the panel mode is typed again
    assert regions == [(0, 110), (110, 90)]  # the neighbour takes the place
    assert screen == 'Screen'


def test_restored_panels_run_their_commands_in_their_own_width() -> None:
    _run_panels(_tui(), *'view accounts --help', 'enter', 'f6')

    async def drive() -> tuple[int, int]:
        tui = _tui()
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            output = _output(tui, 1)
            return max(len(line) for line in _text(output).splitlines()), getattr(output, 'region').width

    longest, width = asyncio.run(drive())

    assert longest <= width


def test_panel_mode_takes_only_its_keys_and_is_shown_until_it_is_left(tui: PortfolioTerminalApp) -> None:
    def shown_keys() -> set[str]:
        return {binding.description for _, binding, enabled, _ in tui.screen.active_bindings.values() if enabled and binding.show}

    async def drive() -> tuple[list[str], set[str], int, str, list[str], set[str]]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _press(tui, pilot, 'f6', 'ctrl+w')
            arranging, arranging_keys = _titles(tui), shown_keys()
            await _press(tui, pilot, 'v', 'a', 'f8', 'escape')
            return arranging, arranging_keys, len(tui.query('_Panel')), str(getattr(tui.query_one('#command'), 'value')), _titles(tui), shown_keys()

    arranging, arranging_keys, panels, value, left, usual_keys = asyncio.run(drive())

    assert arranging == ['1 │ ACCOUNTS', '2 │ ACCOUNTS │ ARRANGE']
    assert arranging_keys == {'Done', 'Wider', 'Narrower', 'Taller', 'Shorter', 'Swap ⇧+←↑↓→', 'Split beside', 'Split below', 'Zoom', 'Next'}
    assert panels == 3  # split, but neither typed nor closed
    assert not value
    assert left == ['1 │ ACCOUNTS', '2 │ ACCOUNTS', '3 │ ACCOUNTS']
    assert {'Keys', 'Go', 'Split', 'Quit'} <= usual_keys


def test_panel_to_arrange_is_chosen_in_the_panel_mode(tui: PortfolioTerminalApp) -> None:
    async def drive() -> list[list[str]]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _press(tui, pilot, 'f6', 'f6', 'ctrl+w', 'alt+1')
            chosen = [_titles(tui)]
            await _press(tui, pilot, 'tab')
            chosen.append(_titles(tui))
            await pilot.click(tui.query('_Panel')[2])
            await _settle(tui, pilot)
            chosen.append(_titles(tui))
            return chosen

    by_number, by_tab, by_click = asyncio.run(drive())

    assert by_number == ['1 │ ACCOUNTS │ ARRANGE', '2 │ ACCOUNTS', '3 │ ACCOUNTS']
    assert by_tab == ['1 │ ACCOUNTS', '2 │ ACCOUNTS │ ARRANGE', '3 │ ACCOUNTS']
    assert by_click == ['1 │ ACCOUNTS', '2 │ ACCOUNTS', '3 │ ACCOUNTS │ ARRANGE']


@pytest.mark.parametrize('key', ['tab', 'shift+tab'])
def test_tab_key_cycles_through_the_app_without_the_panel_mode(tui: PortfolioTerminalApp, key: str) -> None:
    async def drive() -> list[object]:
        async with tui.run_test(size=(120, 40)) as pilot:
            await _press(tui, pilot, 'ctrl+w', 'escape')  # entered and left before
            focused: list[object] = []
            while tui.focused not in focused:
                focused.append(tui.focused)
                await pilot.press(key)
            return [*focused, tui.focused]

    focused = asyncio.run(drive())

    assert focused[0] is focused[-1]  # back at the start instead of stuck on the way


@pytest.mark.parametrize('keys', [
    ('f6', 'ctrl+w', 'tab', 'escape'),
    ('f6', 'f3', 'f3', 'ctrl+w', 'tab', 'escape'),  # the parameter focused before is hidden then
    ('f3', 'f3', 'ctrl+w', 'v', 'escape'),
])
def test_command_line_is_typed_into_after_the_panel_mode(tui: PortfolioTerminalApp, keys: tuple[str, ...]) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _press(tui, pilot, *keys, 'x')
            return str(getattr(tui.query_one('#command'), 'value'))

    assert asyncio.run(drive()) == 'x'


def test_panels_are_not_arranged_below_a_dialog(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[str, list[str]]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _press(tui, pilot, 'f4', 'ctrl+w')
            return type(tui.screen).__name__, _titles(tui)

    assert asyncio.run(drive()) == ('FieldsDialog', ['1 │ ACCOUNTS'])


def test_click_into_the_command_palette_keeps_the_active_panel(tui: PortfolioTerminalApp) -> None:
    async def drive() -> tuple[int, str]:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _press(tui, pilot, 'f6', 'ctrl+p')
            await pilot.pause(0.5)  # until its commands are listed
            await pilot.click('CommandList', offset=(5, 1))
            await _settle(tui, pilot)
            return [panel.has_class('-active') for panel in tui.query('_Panel')].index(True) + 1, type(tui.screen).__name__

    active, screen = asyncio.run(drive())

    assert screen != 'CommandPalette'  # an entry was chosen
    assert active == 2
