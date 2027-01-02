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
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Coroutine

import pandas as pd
import pytest
from textual.app import App, ComposeResult
from textual.color import Color
from textual.pilot import Pilot
from textual.widgets import DataTable, SelectionList, Static

from pp_terminal.commands.view_cash_flows import resolve_deposit_account
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.output.table_decorator import TableOptions
from pp_terminal.tui import PortfolioTerminalApp
from pp_terminal.tui.widgets import ResultTable
from pp_terminal.utils.helper import format_money

from tests.tui.helpers import FIXTURES, _backgrounds, _colored_cells, _line, _output, _row, _enter, _output_text, _panel, _settle, _table, _text, _tui, _validation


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
    assert '│ LOADED ' in title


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
    assert 'LOAD FAILED' not in title and '│ LOADED ' in title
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


def test_table_keeps_its_cursor_row_focus_and_sorting_when_reloaded(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:
    async def drive(pilot: Pilot[None]) -> tuple[bool, list[str], str, str, int, bool]:
        table = _table(tui)
        await pilot.click(table, offset=(3, 1))  # sorted by name
        table.focus()
        table.move_cursor(row=2)
        await _settle(tui, pilot)
        chosen = _row(table, 2)
        _save_renamed(portfolio_file)  # sorted before the row chosen now
        await _until(tui, pilot, lambda: 'Festgeld' in _output_text(tui))
        names = [str(table.get_row_at(i)[0]).strip() for i in range(table.row_count - 1)]  # without the total row
        return _table(tui) is table, names, chosen, _row(table, table.cursor_row), table.cursor_row, table.has_focus

    is_same_table, names, chosen, cursor_row, row, has_focus = _drive(tui, drive)

    assert is_same_table
    assert names == sorted(names) and 'Festgeld' in names
    assert cursor_row == chosen and row == 3  # moved down by the renamed one
    assert has_focus


@pytest.fixture(name='long_flash')
def flash_long(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('pp_terminal.tui.widgets._FLASH_SECONDS', 60.0)  # not over before checked, also on a slow machine


def _flashes(tui: PortfolioTerminalApp, portfolio_file: Path, saved: str) -> tuple[list[str], set[str], dict[str, str]]:
    async def drive(pilot: Pilot[None]) -> tuple[list[str], set[str], dict[str, str]]:
        content = portfolio_file.read_text(encoding='utf-8')
        _save(portfolio_file, content.replace('<amount>50000</amount>', saved) if saved.startswith('<amount>') else content.replace('<name>Tagesgeld</name>', saved))
        await _until(tui, pilot, lambda: bool(_colored_cells(_table(tui))))
        colors = {name: Color.parse(tui.get_css_variables()[name]).rich_color.name for name in ('success', 'error', 'accent')}
        return _colored_cells(_table(tui)), _backgrounds(_table(tui)), colors

    return _drive(tui, drive)


@pytest.mark.usefixtures('long_flash')
def test_risen_value_flashes_green(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:
    cells, backgrounds, colors = _flashes(tui, portfolio_file, '<amount>70000</amount>')

    assert any('700' in cell for cell in cells)
    assert backgrounds == {colors['success']}


@pytest.mark.usefixtures('long_flash')
def test_fallen_value_flashes_red(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:
    cells, backgrounds, colors = _flashes(tui, portfolio_file, '<amount>30000</amount>')

    assert any('300' in cell for cell in cells)
    assert backgrounds == {colors['error']}


@pytest.mark.usefixtures('long_flash')
def test_only_the_changed_text_flashes(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:
    cells, backgrounds, colors = _flashes(tui, portfolio_file, '<name>Festgeld</name>')

    assert cells == ['Festgeld']
    assert backgrounds == {colors['accent']}


@pytest.mark.usefixtures('long_flash')
def test_news_do_not_flash(tui: PortfolioTerminalApp, portfolio_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    titles = ['Old article']
    monkeypatch.setattr('pp_terminal.commands.news.load_news', lambda _: pd.DataFrame(
        {'date': pd.Timestamp('2026-01-01'), 'source': 'Example', 'title': titles, 'description': None, 'link': None}))

    async def drive(pilot: Pilot[None]) -> list[str]:
        await _enter(tui, pilot, 'news')
        titles[0] = 'New article'
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: 'New article' in _output_text(tui))
        return _colored_cells(_table(tui))

    assert not _drive(tui, drive)


def test_flash_ends(tui: PortfolioTerminalApp, portfolio_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('pp_terminal.tui.widgets._FLASH_SECONDS', 0.2)

    async def drive(pilot: Pilot[None]) -> list[str]:
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: 'Festgeld' in _output_text(tui))
        await pilot.pause(0.5)
        return _colored_cells(_table(tui))

    assert not _drive(tui, drive)


def test_output_of_another_structure_is_replaced(tui: PortfolioTerminalApp, portfolio_file: Path) -> None:
    async def drive(pilot: Pilot[None]) -> tuple[str, int]:
        await _enter(tui, pilot, 'view cash-flows --account Tagesgeld')
        _save_renamed(portfolio_file)  # the account is not found anymore
        await _until(tui, pilot, lambda: 'not found' in _output_text(tui))
        return _output_text(tui), len(_output(tui).query(DataTable))

    output, tables = _drive(tui, drive)

    assert "Deposit account 'Tagesgeld' not found" in output
    assert tables == 0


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


def test_fields_chosen_while_reloaded_are_applied(tui: PortfolioTerminalApp, run_lines: list[str], portfolio_file: Path) -> None:
    async def drive(pilot: Pilot[None]) -> str:
        _table(tui).focus()
        await pilot.press('f4')
        await pilot.pause()
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: len(run_lines) == 2)
        fields = tui.screen.query_one(SelectionList)
        fields.deselect_all()
        fields.select('name')
        await pilot.press('escape')
        await _settle(tui, pilot)
        return _line(tui)

    assert _drive(tui, drive) == 'view accounts --fields name'


class _TableApp(App[None]):
    def __init__(self, table: ResultTable) -> None:
        super().__init__()
        self.table = table

    def compose(self) -> ComposeResult:
        yield self.table


@pytest.mark.usefixtures('long_flash')
def test_inserted_row_flashes_alone_if_the_rows_are_keyed_by_a_column() -> None:
    options = TableOptions(show_index=False, show_total=False, row_key=('currency',))
    before = pd.DataFrame({'currency': ['EUR', 'USD'], 'totalDeposits': [100.0, 200.0]})
    after = pd.DataFrame({'currency': ['CHF', 'EUR', 'USD'], 'totalDeposits': [50.0, 100.0, 200.0]})
    table = ResultTable(before, options)

    async def drive() -> list[str]:
        async with _TableApp(table).run_test() as pilot:
            table.update(ResultTable(after, options))
            await pilot.pause()
            return _colored_cells(table)

    assert asyncio.run(drive()) == [format_money(50.0, 'CHF')]  # the new row only


def test_panel_closed_while_updated_does_not_stop_the_others(tui: PortfolioTerminalApp, portfolio_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resolve, running, release = resolve_deposit_account, threading.Event(), threading.Event()

    def slow_resolve(portfolio: Portfolio, account: str) -> str:
        running.set()
        release.wait(10)
        return resolve(portfolio, account)

    async def drive(pilot: Pilot[None]) -> tuple[bool, str]:
        await _enter(tui, pilot, 'view cash-flows --account Tagesgeld')
        await pilot.press('f6')
        await _settle(tui, pilot)
        monkeypatch.setattr('pp_terminal.commands.view_cash_flows.resolve_deposit_account', slow_resolve)
        _save_renamed(portfolio_file)  # the output is an error instead of the table then
        while not running.is_set():
            await pilot.pause(0.05)
        await pilot.press('alt+1', 'f8')  # the first panel runs
        release.set()
        await _until(tui, pilot, lambda: 'not found' in _output_text(tui))
        return tui.is_running, _output_text(tui)

    is_running, output = _drive(tui, drive)

    assert is_running
    assert "Deposit account 'Tagesgeld' not found" in output


def _flashed_cells(table: ResultTable) -> dict[str, str]:
    return {str(cell): str(cell.style).partition(' on ')[2] for i in range(table.row_count) for cell in table.get_row_at(i) if ' on ' in str(cell.style)}


@pytest.mark.usefixtures('long_flash')
def test_total_and_footer_lines_flash_by_their_own_change() -> None:
    options = TableOptions(show_index=False, footer_lines=1, row_key=('item',))
    before = pd.DataFrame({'item': ['A', 'B', 'Balance'], 'amount': [100.0, 200.0, 50.0]})
    after = pd.DataFrame({'item': ['A', 'B', 'Balance'], 'amount': [100.0, 150.0, 80.0]})
    table = ResultTable(before, options)

    async def drive() -> tuple[dict[str, str], dict[str, str]]:
        app = _TableApp(table)
        async with app.run_test() as pilot:
            table.update(ResultTable(after, options))
            await pilot.pause()
            return _flashed_cells(table), {name: Color.parse(app.get_css_variables()[name]).rich_color.name for name in ('success', 'error')}

    flashed, colors = asyncio.run(drive())

    assert flashed == {format_money(150.0): colors['error'], format_money(250.0): colors['error'], format_money(80.0): colors['success']}  # B, the total, the footer line


@pytest.mark.parametrize('keys', [(), ('ctrl+w',)])  # also while the panels are arranged
def test_parameters_show_the_choices_of_the_saved_file(tui: PortfolioTerminalApp, portfolio_file: Path, keys: tuple[str, ...]) -> None:
    accounts = PpPortfolioBuilder().construct(portfolio_file).deposit_accounts
    account_id = str(accounts.index[accounts['name'] == 'Tagesgeld'][0])

    def parameters() -> str:
        return _text(tui.query_one('_Panel.-active Parameters'))

    async def drive(pilot: Pilot[None]) -> str:
        await _enter(tui, pilot, f'view cash-flows --account {account_id}')
        shown = parameters()
        _table(tui).focus()
        await pilot.press(*keys)
        _save_renamed(portfolio_file)
        await _until(tui, pilot, lambda: 'Festgeld' in parameters())
        return shown

    assert 'Tagesgeld' in _drive(tui, drive)


def test_error_of_another_line_replaces_the_one_shown(tui: PortfolioTerminalApp) -> None:
    async def drive(pilot: Pilot[None]) -> str:
        await _enter(tui, pilot, 'view cash-flows --account first')
        await _enter(tui, pilot, 'view cash-flows --account second')
        return _output_text(tui)

    output = _drive(tui, drive)

    assert "'second' not found" in output
    assert "'first' not found" not in output
