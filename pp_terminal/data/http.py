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

from urllib.request import Request, urlopen

from pp_terminal import __version__

_TIMEOUT_SECONDS = 10


def fetch(url: str, max_bytes: int) -> bytes:
    request = Request(url, headers={'User-Agent': f'pp-terminal/{__version__}'})
    with urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # nosec B310  # the callers pass http(s) urls only
        return bytes(response.read(max_bytes))
