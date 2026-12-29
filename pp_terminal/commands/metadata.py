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
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

import pandas as pd
from typer.core import TyperCommand

from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.output.strategy import OutputStrategy
from pp_terminal.utils.config import Config

_ATTRIBUTE = '_pp_terminal_metadata'

Callback = TypeVar('Callback', bound=Callable[..., Any])


@dataclass(frozen=True)
class DrillDown:
    source_path: str
    source_args: list[str]
    source_params: dict[str, Any]  # of the source command by name, with its defaults
    row: pd.Series
    portfolio: Portfolio

    @property
    def security_id(self) -> str | None:
        value = self.row.get('securityId')
        return str(value) if pd.notna(value) else None

    @property
    def account_id(self) -> str | None:  # a row with a security stands for the security
        value = self.row.get('accountId')
        return str(value) if self.security_id is None and pd.notna(value) else None

    def source_args_without(self, *options: str) -> list[str]:
        args, kept = iter(self.source_args), list[str]()
        for arg in args:
            name, is_assigned, _ = arg.partition('=')
            if name not in options:
                kept.append(arg)
            elif not is_assigned:
                next(args, None)
        return kept


@dataclass(frozen=True)
class Link:
    url: str

    @property
    def is_web(self) -> bool:
        return urlparse(self.url).scheme in ('http', 'https')


@dataclass(frozen=True)
class CommandMetadata:  # pylint: disable=too-many-instance-attributes
    mnemonic: str | None = None  # defaults to the command name in upper case
    title: str | None = None  # defaults to the short help
    menu_position: int | None = None  # unpositioned ones come last
    is_in_menu: bool = True
    is_in_tui: bool = True
    flashes_changes: bool = True  # in the TUI once the file is loaded again, e.g. not if the result does not depend on the portfolio
    available_fields: Callable[[Portfolio, Config, OutputStrategy], list[str]] | None = None
    drill_down: Callable[[DrillDown], list[str] | Link | None] | None = None  # the arguments to open the command for a chosen result row, or a link to open in the browser


def command_metadata(**kwargs: Any) -> Callable[[Callback], Callback]:
    metadata = CommandMetadata(**kwargs)

    def decorate(callback: Callback) -> Callback:
        setattr(callback, _ATTRIBUTE, metadata)  # typer copies it onto the callback of its command
        return callback

    return decorate


def get_command_metadata(command: TyperCommand) -> CommandMetadata:
    return getattr(command.callback, _ATTRIBUTE, CommandMetadata())
