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

import threading
from datetime import datetime

from pp_terminal.commands.simulate_vap import _get_base_rate_percent_by_year, set_begin


def test_year_of_another_thread_does_not_change_the_default_base_rate() -> None:
    set_begin(datetime(2023, 1, 1))
    other = threading.Thread(target=set_begin, args=(datetime(2024, 1, 1),))  # e.g. the tui resolving another panel while this one runs
    other.start()
    other.join()

    assert _get_base_rate_percent_by_year() == 2.55
