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
from pathlib import Path

import pytest

from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import _tui, _line, _settle, _enter, _choose_row, _inspect, _run


def test_tab_restores_the_values_entered_last(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SEC --in-stock')
            await pilot.click('#menu-0')
            await _settle(tui, pilot)
            await pilot.click('#menu-1')
            await _settle(tui, pilot)
            return _line(tui)

    assert asyncio.run(drive()) == 'view securities --in-stock'


def test_drill_down_leaves_the_values_entered_last_to_the_tab(tui: PortfolioTerminalApp) -> None:
    async def drive() -> str:
        async with tui.run_test(size=(150, 44)) as pilot:
            await _settle(tui, pilot)
            await _enter(tui, pilot, 'SELL --tax-rate 25')
            await _choose_row(tui, pilot, 'Mercedes')
            await pilot.click('#menu-0')
            await _settle(tui, pilot)
            await pilot.click('#menu-6')
            await _settle(tui, pilot)
            return _line(tui)

    assert asyncio.run(drive()) == 'simulate share-sell --tax-rate 25'


def test_values_entered_last_are_the_defaults_of_the_next_start() -> None:
    _run(_tui(), 'SEC --in-stock')

    assert _inspect(_tui(), _line, 'SEC') == 'view securities --in-stock'
    assert _inspect(_tui(), _line, 'SEC --inactive') == 'view securities --inactive'


def test_saved_values_are_written_in_one_go(tmp_path: Path) -> None:
    _run(_tui(), 'SEC --in-stock')

    assert [path.name for path in (tmp_path / 'pp-terminal').iterdir()] == ['tui.json']  # nothing half-written left over


def test_unreadable_saved_values_are_left_out(tmp_path: Path) -> None:
    (tmp_path / 'pp-terminal').mkdir()
    (tmp_path / 'pp-terminal' / 'tui.json').write_text('{"cut off', encoding='utf-8')

    assert 'BALANCES ON ACTIVE ACCOUNTS' in _run(_tui())


def test_unwritable_state_does_not_stop_the_tui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    not_a_directory = tmp_path / 'state'
    not_a_directory.write_text('', encoding='utf-8')
    monkeypatch.setenv('XDG_STATE_HOME', str(not_a_directory))

    assert 'BALANCES ON ACTIVE ACCOUNTS' in _run(_tui())
