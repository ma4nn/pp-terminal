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
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Coroutine

import pytest
from textual.pilot import Pilot
from textual.widgets import Static

from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.tui import PortfolioTerminalApp

from tests.tui.helpers import FIXTURES, _enter, _output_text, _panel, _settle, _table, _text, _tui, _validation


@pytest.fixture(autouse=True)
def poll_often(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('pp_terminal.tui.app._POLL_SECONDS', 0.05)


@pytest.fixture(name='portfolio_file')
def provide_portfolio_file(tmp_path: Path) -> Path:
    return Path(shutil.copy(FIXTURES / 'kommer.ids.xml', tmp_path / 'depot.xml'))


@pytest.fixture(name='tui')
def provide_tui(portfolio_file: Path) -> PortfolioTerminalApp:
    return _tui(file=portfolio_file)


def _save(file: Path, content: str) -> None:
    mtime = file.stat().st_mtime_ns
    file.write_text(content, encoding='utf-8')
    os.utime(file, ns=(mtime + 1_000_000_000, mtime + 1_000_000_000))  # changed, even on a file system with a coarse mtime


def _save_renamed(file: Path) -> None:
    _save(file, file.read_text(encoding='utf-8').replace('<name>Tagesgeld</name>', '<name>Festgeld</name>'))


def _title(tui: PortfolioTerminalApp) -> str:
    return str(tui.query_one('#title', Static).render())


async def _until(tui: PortfolioTerminalApp, pilot: Pilot[None], is_done: Callable[[], bool]) -> None:
    for _ in range(200):
        await _settle(tui, pilot)
        if is_done():
            return
        await pilot.pause(0.05)
    raise AssertionError('not reloaded in time')


def _drive[T](tui: PortfolioTerminalApp, drive: Callable[[Pilot[None]], Coroutine[Any, Any, T]]) -> T:
    async def run() -> T:
        async with tui.run_test(size=(200, 44)) as pilot:
            await _settle(tui, pilot)
            return await drive(pilot)

    return asyncio.run(run())


def test_saved_file_is_shown_in_all_panels_with_their_lines(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:

    async def drive(pilot: Pilot[None]) -> tuple[list[str], list[str], str]:
        await _enter(tui, pilot, 'view accounts --inactive')
        await pilot.press('f6')
        await _settle(tui, pilot)
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: 'Festgeld' in _text(_panel(tui, 1)) and 'Festgeld' in _text(_panel(tui, 2)))
        return [str(getattr(panel, 'line')) for panel in tui.query('_Panel')], [_text(panel) for panel in tui.query('_Panel')], _title(tui)

    lines, outputs, title = _drive(tui, drive)

    assert lines == ['view accounts --inactive', 'view accounts --inactive']
    assert all('Tagesgeld' not in output for output in outputs)
    assert '│ LIVE ' in title


def test_invalid_save_keeps_the_results_until_saved_again(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:
    content = portfolio_file.read_text(encoding='utf-8')

    async def drive(pilot: Pilot[None]) -> tuple[str, str, str]:
        _save(portfolio_file, content[:len(content) // 2])  # e.g. read while Portfolio Performance writes it
        await _until(tui, pilot, lambda: 'LOAD FAILED' in _title(tui))
        failed = _output_text(tui)
        _save(portfolio_file, content)
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: 'Festgeld' in _output_text(tui))
        return failed, _title(tui), _output_text(tui)

    failed, title, output = _drive(tui, drive)

    assert 'Tagesgeld' in failed
    assert 'LOAD FAILED' not in title and '│ LIVE ' in title
    assert 'Festgeld' in output


def test_validation_is_of_the_saved_file(portfolio_file: Path) -> None:
    tui = _tui({'commands': {'validate': {'accounts': {'rules': [{'type': 'balance-limit', 'value': 100.0}]}}}}, file=portfolio_file)

    async def drive(pilot: Pilot[None]) -> str:
        await _until(tui, pilot, lambda: 'Tagesgeld' in _validation(tui))
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: 'Festgeld' in _validation(tui))
        return _validation(tui)

    validation = _drive(tui, drive)

    assert 'ERR Festgeld' in validation
    assert 'Tagesgeld' not in validation


def test_table_keeps_its_cursor_and_focus_when_reloaded(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:

    async def drive(pilot: Pilot[None]) -> tuple[int, bool]:
        table = _table(tui)
        table.focus()
        table.move_cursor(row=2)
        await _settle(tui, pilot)
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: 'Festgeld' in _output_text(tui) and _table(tui) is not table)
        await pilot.pause()
        return _table(tui).cursor_row, _table(tui).has_focus

    row, has_focus = _drive(tui, drive)

    assert row == 2
    assert has_focus


def test_another_command_starts_at_the_top(tui: PortfolioTerminalApp) -> None:
    async def drive(pilot: Pilot[None]) -> int:
        _table(tui).move_cursor(row=2)
        await _enter(tui, pilot, 'view securities')
        return _table(tui).cursor_row

    assert _drive(tui, drive) == 0


def test_panels_run_once_if_saved_again_while_loading(tui: PortfolioTerminalApp, run_lines: list[str], portfolio_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    construct, loading, release = PpPortfolioBuilder.construct, threading.Event(), threading.Event()

    def slow_construct(builder: PpPortfolioBuilder, file: Path) -> Portfolio:
        loading.set()
        release.wait(10)
        return construct(builder, file)

    async def drive(pilot: Pilot[None]) -> None:
        monkeypatch.setattr(PpPortfolioBuilder, 'construct', slow_construct)
        _save_renamed(portfolio_file)
        while not loading.is_set():
            await pilot.pause(0.05)
        _save(portfolio_file, portfolio_file.read_text(encoding='utf-8').replace('<name>Festgeld</name>', '<name>Sparbuch</name>'))
        await pilot.pause(0.5)  # seen while the first one still loads
        release.set()
        await _until(tui, pilot, lambda: 'Sparbuch' in _output_text(tui))

    _drive(tui, drive)

    assert run_lines == ['view accounts', 'view accounts']  # on start and once loaded again


def test_focus_stays_in_the_active_panel_when_reloaded(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:

    async def drive(pilot: Pilot[None]) -> bool:
        await pilot.press('f6')
        await _settle(tui, pilot)
        await pilot.press('alt+1')
        await _settle(tui, pilot)
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: all('Festgeld' in _text(panel) for panel in tui.query('_Panel')))
        await pilot.pause()
        return tui.focused is not None and _panel(tui) in tui.focused.ancestors

    assert _drive(tui, drive)
