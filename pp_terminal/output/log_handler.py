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

import logging

from rich.logging import RichHandler
from rich.text import Text

_TAGS = {
    logging.DEBUG: ('DEBUG', 'tag.debug'),
    logging.INFO: ('INFO', 'tag.info'),
    logging.WARNING: ('WARN', 'tag.warning'),
    logging.ERROR: ('ERR', 'tag.error'),
    logging.CRITICAL: ('ERR', 'tag.error'),
}


class TaggedRichHandler(RichHandler):
    """Labels log records with the same tags as the messages of the output strategy."""

    def get_level_text(self, record: logging.LogRecord) -> Text:
        label, style = _TAGS.get(record.levelno, (record.levelname, 'tag.warning'))
        return Text(f' {label} ', style=style)
