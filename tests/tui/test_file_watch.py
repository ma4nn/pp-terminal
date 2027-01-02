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

import os
from pathlib import Path

from pp_terminal.tui.live import FileWatch


def test_file_replaced_within_the_same_mtime_and_size_is_changed(tmp_path: Path) -> None:
    file, saved = tmp_path / 'depot.xml', tmp_path / 'depot.xml.new'
    file.write_text('<price v="1234"/>', encoding='utf-8')
    mtime = file.stat().st_mtime_ns
    watch = FileWatch(file)

    saved.write_text('<price v="1235"/>', encoding='utf-8')  # e.g. saved again within the same second of a coarse file system
    os.utime(saved, ns=(mtime, mtime))
    os.replace(saved, file)

    assert [watch.has_changed(), watch.has_changed()] == [False, True]  # once it stays the same for one poll
