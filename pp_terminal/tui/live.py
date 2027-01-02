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

from pathlib import Path


class FileWatch:  # pylint: disable=too-few-public-methods  # changed once it stays the same for one poll, not while being written
    def __init__(self, file: Path) -> None:
        self._file = file
        self._seen = self._state()
        self._changing: tuple[int, ...] | None = None

    def _state(self) -> tuple[int, ...] | None:
        try:
            stat = self._file.stat()
        except OSError:  # e.g. replaced by another one right now
            return None
        return stat.st_ino, stat.st_mtime_ns, stat.st_size  # the inode e.g. if replaced by a new file within the same second of a coarse file system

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
