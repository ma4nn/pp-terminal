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

import io
import logging

import pytest
from rich.console import Console

from pp_terminal.output.log_handler import TaggedRichHandler


@pytest.mark.parametrize('level, tag', [
    (logging.DEBUG, ' DEBUG '),
    (logging.INFO, ' INFO '),
    (logging.WARNING, ' WARN '),
    (logging.ERROR, ' ERR '),
    (logging.CRITICAL, ' ERR '),
])
def test_log_records_are_tagged_like_the_output_messages(level: int, tag: str) -> None:
    output = io.StringIO()
    logger = logging.getLogger(f'{__name__}.{level}')
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(TaggedRichHandler(console=Console(file=output, width=80), show_time=False, show_path=False))

    logger.log(level, 'some message')

    assert output.getvalue().startswith(tag)
    assert 'some message' in output.getvalue()
