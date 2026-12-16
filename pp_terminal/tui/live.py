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

from dataclasses import dataclass
from pathlib import Path

from textual.containers import ScrollableContainer
from textual.coordinate import Coordinate
from textual.geometry import Offset
from textual.widgets import Input

from pp_terminal.tui.widgets import ResultTable


class FileWatch:  # pylint: disable=too-few-public-methods  # changed once it stays the same for one poll, not while being written

    def __init__(self, file: Path) -> None:
        self._file = file
        self._seen = self._state()
        self._changing: tuple[int, int] | None = None

    def _state(self) -> tuple[int, int] | None:
        try:
            stat = self._file.stat()
        except OSError:  # e.g. replaced by another one right now
            return None
        return stat.st_mtime_ns, stat.st_size

    def has_changed(self) -> bool:
        state = self._state()
        if state is None or state == self._seen:
            self._changing = None
            return False
        if state != self._changing:
            self._changing = state
            return False

        self._seen, self._changing = state, None
        return True


@dataclass(frozen=True)
class KeptView:
    scroll: Offset
    cursors: list[Coordinate]
    focused: int | None

    @classmethod
    def of(cls, output: ScrollableContainer) -> 'KeptView':
        tables = list(output.query(ResultTable))
        return cls(output.scroll_offset, [table.cursor_coordinate for table in tables], next((index for index, table in enumerate(tables) if table.has_focus), None))

    def restore(self, output: ScrollableContainer) -> None:
        tables = list(output.query(ResultTable))
        for table, cursor in zip(tables, self.cursors):
            if table.row_count:
                table.move_cursor(row=min(cursor.row, table.row_count - 1), column=cursor.column, animate=False, scroll=False)
        if self.focused is not None and self.focused < len(tables) and not isinstance(output.app.focused, Input):  # not while typing
            tables[self.focused].focus(scroll_visible=False)
        output.scroll_to(self.scroll.x, self.scroll.y, animate=False, immediate=True)
