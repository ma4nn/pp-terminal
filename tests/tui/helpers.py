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
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import typer
from textual.pilot import Pilot
from textual.dom import DOMNode
from textual.widgets import DataTable, Input, Label, SelectionList, Tab, Tabs
from typer.main import get_command

from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.main import app
from pp_terminal.output.strategy import RichOutputStrategy
from pp_terminal.tui import PortfolioTerminalApp
from pp_terminal.tui.live import FileWatch
from pp_terminal.utils.config import load_config
from tests.conftest import KOMMER_FUND_TAX

FIXTURES = Path(__file__).parent.parent / 'fixtures'


def _tui(config: dict[str, Any] | None = None, xml_file: str = 'kommer.ids.xml', file: Path | None = None) -> PortfolioTerminalApp:
    config = dict(config or {})
    if file is None and xml_file.startswith('kommer'):
        config['tax'] = KOMMER_FUND_TAX | config.get('tax', {})
    file = file or FIXTURES / xml_file

    def load() -> Portfolio:
        return PpPortfolioBuilder().construct(file)

    watch = FileWatch(file)
    obj = SimpleNamespace(file=file, source_file=file, load=load, portfolio=load(), output=RichOutputStrategy(), config=load_config(config))
    return PortfolioTerminalApp(typer.Context(get_command(app), obj=obj), watch)


def _text(container: DOMNode) -> str:
    lines = []
    for widget in container.query('Static, DataTable'):
        if isinstance(widget, DataTable):
            lines.append(str(widget.border_title))
            lines.extend(_row(widget, i) for i in range(widget.row_count))
        else:
            lines.append(str(widget.render()))

    return '\n'.join(lines)


def _row(table: DataTable[Any], index: int) -> str:
    return ' '.join(str(cell).strip() for cell in table.get_row_at(index))


def _rows(table: DataTable[Any]) -> list[str]:
    return [_row(table, i) for i in range(table.row_count)]


def _colored_cells(table: DataTable[Any]) -> list[str]:
    return [str(cell).strip() for i in range(table.row_count) for cell in table.get_row_at(i) if ' on ' in str(cell.style)]


def _backgrounds(table: DataTable[Any]) -> set[str]:
    return {str(cell.style).partition(' on ')[2] for i in range(table.row_count) for cell in table.get_row_at(i) if ' on ' in str(cell.style)}


def _line(tui: PortfolioTerminalApp) -> str:
    return str(getattr(tui.query_one('_Panel.-active'), 'line'))


def _panel(tui: PortfolioTerminalApp, number: int | None = None) -> DOMNode:
    return tui.query_one('_Panel.-active') if number is None else tui.query('_Panel')[number - 1]


def _output(tui: PortfolioTerminalApp, number: int | None = None) -> DOMNode:
    return _panel(tui, number).query_one('_Output')


def _output_text(tui: PortfolioTerminalApp) -> str:
    return _text(_output(tui))


def _table(tui: PortfolioTerminalApp, number: int | None = None) -> DataTable[Any]:
    return _output(tui, number).query(DataTable).first(DataTable)


def _titles(tui: PortfolioTerminalApp) -> list[str]:
    return [str(panel.border_title) for panel in tui.query('_Panel')]


def _active_tab(tui: PortfolioTerminalApp) -> str:
    menu = tui.query_one('#menu', Tabs)
    return str(menu.query_one(f'#{menu.active}', Tab).label)


def _messages(tui: PortfolioTerminalApp) -> str:
    return _text(tui.query_one('#messages'))


def _validation(tui: PortfolioTerminalApp) -> str:
    return _text(tui.query_one('#validation'))


def _placeholders(tui: PortfolioTerminalApp) -> dict[str, str]:
    return {str(row.query_one(Label).render()): str(row.query_one(Input).placeholder) for row in tui.query('_Panel.-active Parameters Horizontal') if row.query(Input)}


async def _settle(tui: PortfolioTerminalApp, pilot: Pilot[None]) -> None:
    await pilot.pause()
    while any(not worker.is_finished for worker in tui.workers):
        await pilot.pause(0.05)
    await pilot.pause()


async def _enter(tui: PortfolioTerminalApp, pilot: Pilot[None], line: str) -> None:
    command = tui.query_one('#command', Input)
    if not command.has_focus:
        raise AssertionError('The command line is not focused, keys typed would go elsewhere')
    command.value = line  # typing it key by key costs the pilot about 70 ms per key
    await pilot.press('enter')
    await _settle(tui, pilot)


async def _open_fields(tui: PortfolioTerminalApp, pilot: Pilot[None]) -> SelectionList[str]:
    await pilot.click('_Panel.-active Parameters Button')
    await pilot.pause()
    return tui.screen.query_one(SelectionList)


async def _choose_row(tui: PortfolioTerminalApp, pilot: Pilot[None], text: str, number: int | None = None) -> None:
    table = _table(tui, number)
    table.focus()
    table.move_cursor(row=next(i for i in range(table.row_count) if text in _row(table, i)))
    await pilot.press('enter')
    await _settle(tui, pilot)


def _inspect[T](  # pylint: disable=too-many-arguments,too-many-positional-arguments
        tui: PortfolioTerminalApp, look: Callable[[PortfolioTerminalApp], T], line: str | None = None,
        keys: tuple[str, ...] = (), overlapping_commands: tuple[str, ...] = (), size: tuple[int, int] = (150, 44)
) -> T:
    async def drive() -> T:
        async with tui.run_test(size=size) as pilot:
            await _settle(tui, pilot)  # the accounts shown on start
            await pilot.press(*keys)
            if line is not None:
                await _enter(tui, pilot, line)
            for command in overlapping_commands:  # the pilot would wait for each command to finish
                tui.action_execute(command)
            await _settle(tui, pilot)
            return look(tui)

    return asyncio.run(drive())


def _run(tui: PortfolioTerminalApp, line: str | None = None, keys: tuple[str, ...] = (), overlapping_commands: tuple[str, ...] = ()) -> str:
    return _inspect(tui, _output_text, line, keys, overlapping_commands)


async def _press(tui: PortfolioTerminalApp, pilot: Pilot[None], *keys: str) -> None:
    await _settle(tui, pilot)
    for key in keys:
        await pilot.press(key)
        await _settle(tui, pilot)


def _regions(tui: PortfolioTerminalApp, *keys: str, width: int = 200) -> list[tuple[int, int, int, int]]:
    async def drive() -> list[tuple[int, int, int, int]]:
        async with tui.run_test(size=(width, 44)) as pilot:
            await _press(tui, pilot, *keys)
            return [(panel.region.x, panel.region.y, panel.region.width, panel.region.height) for panel in tui.query('_Panel')]

    return asyncio.run(drive())


def _run_panels(tui: PortfolioTerminalApp, *keys: str, width: int = 200) -> tuple[list[str], list[str], int]:
    async def drive() -> tuple[list[str], list[str], int]:
        async with tui.run_test(size=(width, 44)) as pilot:
            await _press(tui, pilot, *keys)
            panels = [panel for panel in tui.query('_Panel') if panel.display]
            return _titles(tui), [_text(panel.query_one('_Output')) for panel in panels], [panel.has_class('-active') for panel in tui.query('_Panel')].index(True) + 1

    return asyncio.run(drive())
