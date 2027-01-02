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

import pandas as pd
import pytest
from _pytest.logging import LogCaptureFixture

from pp_terminal.data.attribute_type_converter import convert_attribute_types
from pp_terminal.domain.schemas import Attribute

UUID = 'test-attr-uuid-001'


def _attributes(converter: str, uuid: str = UUID) -> dict[str, Attribute]:
    return {uuid: Attribute(uuid=uuid, name='test-attr', converter=f'name.abuchen.portfolio.model.AttributeType${converter}')}


@pytest.mark.parametrize('converter, stored, expected', [
    ('PercentPlainConverter', '30', pytest.approx(0.3)),
    ('PercentConverter', '0.3', pytest.approx(0.3)),
    ('AmountConverter', '123456', pytest.approx(1234.56)),
    ('AmountPlainConverter', '123456', pytest.approx(1234.56)),
    ('QuoteConverter', '123456000000', pytest.approx(1234.56)),
    ('ShareConverter', '123456000000', pytest.approx(1234.56)),
    ('DateConverter', '2025-12-31', pd.Timestamp('2025-12-31')),
    ('StringConverter', 'Value 1', 'Value 1'),
])
def test_a_value_is_read_as_its_converter_tells_and_a_missing_one_stays_missing(converter: str, stored: str, expected: object) -> None:
    """Portfolio Performance stores amounts in cents, quotes and shares multiplied by 10^8."""
    df = pd.DataFrame({UUID: [stored, None]})

    result = convert_attribute_types(df, _attributes(converter))

    assert result.loc[0, UUID] == expected
    assert pd.isna(result.loc[1, UUID])


def test_convert_boolean_converter() -> None:
    """Portfolio Performance serializes a java.lang.Boolean attribute as "true"/"false"."""
    df = pd.DataFrame({UUID: ['true', 'false', None]})

    result = convert_attribute_types(df, _attributes('BooleanConverter'))

    assert result.loc[0, UUID] is True
    assert result.loc[1, UUID] is False
    assert pd.isna(result.loc[2, UUID])


@pytest.mark.parametrize('converter, stored', [('BooleanConverter', 'yes'), ('PercentPlainConverter', 'invalid')])
def test_a_value_that_cannot_be_read_is_dropped_with_a_warning(caplog: LogCaptureFixture, converter: str, stored: str) -> None:
    """Anything but true/false is dropped rather than silently read as False."""
    df = pd.DataFrame({UUID: [stored]})

    result = convert_attribute_types(df, _attributes(converter))

    assert pd.isna(result.loc[0, UUID])
    assert f"Failed to parse attribute 'test-attr' ({UUID}) value '{stored}'" in caplog.text


def test_convert_unknown_converter(caplog: LogCaptureFixture) -> None:
    df = pd.DataFrame({UUID: ['30']})
    attributes = {UUID: Attribute(uuid=UUID, name='test-unknown-attr', converter='some.unknown.Converter')}

    caplog.set_level(logging.DEBUG)
    result = convert_attribute_types(df, attributes)

    assert result.loc[0, UUID] == '30'
    assert f"Unknown converter type 'some.unknown.Converter' for attribute 'test-unknown-attr' ({UUID})" in caplog.text


def test_convert_multiple_attributes() -> None:
    df = pd.DataFrame({'attr-uuid-001': ['30', '15'], 'attr-uuid-002': ['2025-12-31', '2026-01-15']})
    attributes = _attributes('PercentPlainConverter', 'attr-uuid-001') | _attributes('DateConverter', 'attr-uuid-002')

    result = convert_attribute_types(df, attributes)

    assert result['attr-uuid-001'].tolist() == pytest.approx([0.30, 0.15])
    assert result['attr-uuid-002'].tolist() == [pd.Timestamp('2025-12-31'), pd.Timestamp('2026-01-15')]
