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

import pandas as pd
import pytest
import typer
from typer.core import TyperCommand

from pp_terminal.commands.metadata import CommandMetadata, DrillDown, Link, command_metadata, get_command_metadata
from pp_terminal.domain.portfolio import Portfolio


def test_metadata_is_found_on_the_command_typer_builds() -> None:
    app = typer.Typer()

    @app.command(name='holdings')
    @command_metadata(mnemonic='HOLD', menu_position=0)
    def holdings() -> None:
        pass

    command = typer.main.get_command(app)

    assert isinstance(command, TyperCommand)
    assert get_command_metadata(command) == CommandMetadata(mnemonic='HOLD', menu_position=0)


def test_command_without_metadata_has_the_defaults() -> None:
    app = typer.Typer()

    @app.command(name='holdings')
    def holdings() -> None:
        pass

    command = typer.main.get_command(app)

    assert isinstance(command, TyperCommand)
    assert get_command_metadata(command) == CommandMetadata()


def _drill_down(row: dict[str, object], source_args: list[str] | None = None) -> DrillDown:
    return DrillDown('view securities', source_args or [], {}, pd.Series(row), Portfolio())


def test_row_with_a_security_stands_for_the_security() -> None:
    drill_down = _drill_down({'securityId': 'security-1', 'accountId': 'account-1'})

    assert (drill_down.security_id, drill_down.account_id) == ('security-1', None)


def test_row_without_a_security_stands_for_its_account() -> None:
    drill_down = _drill_down({'securityId': None, 'accountId': 'account-1'})

    assert (drill_down.security_id, drill_down.account_id) == (None, 'account-1')


def test_footer_row_stands_for_nothing() -> None:
    drill_down = _drill_down({})

    assert (drill_down.security_id, drill_down.account_id) == (None, None)


def test_source_args_drop_the_given_options_with_their_values() -> None:
    drill_down = _drill_down({}, ['--return', '4', '--allowance=1000', '--end-date', '2060-01-01', '--return=5'])

    assert drill_down.source_args_without('--return', '--allowance') == ['--end-date', '2060-01-01']


@pytest.mark.parametrize(('url', 'is_web'), [
    ('https://example.com/article', True),
    ('http://example.com/article', True),
    ('file:///etc/passwd', False),
    ('javascript:alert(1)', False),
])
def test_only_a_web_link_counts_as_such(url: str, is_web: bool) -> None:
    assert Link(url).is_web is is_web
