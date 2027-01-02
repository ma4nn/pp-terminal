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

import functools
import logging
from typing import Any, Callable

import numpy as np
import pandas as pd

from pp_terminal.domain.schemas import Attribute

log = logging.getLogger(__name__)

_AMOUNT_SCALE = 100
_QUOTE_SCALE = 100000000  # shares as well


def _boolean_converter(value: Any) -> bool:
    booleans = {'true': True, 'false': False}
    try:
        return booleans[str(value).strip().lower()]
    except KeyError as e:
        raise ValueError(f'"{value}" is neither "true" nor "false"') from e


def _scaled_converter(scale: int) -> Callable[[Any], float]:
    """Portfolio Performance stores amounts, quotes and shares as integers multiplied by the scale of their kind."""
    return lambda value: int(value) / scale


_CONVERTERS: dict[str, Callable[[Any], Any]] = {
    'DateConverter': pd.to_datetime,
    'PercentPlainConverter': lambda value: float(value) / 100,
    'PercentConverter': float,
    'AmountConverter': _scaled_converter(_AMOUNT_SCALE),
    'AmountPlainConverter': _scaled_converter(_AMOUNT_SCALE),
    'QuoteConverter': _scaled_converter(_QUOTE_SCALE),
    'ShareConverter': _scaled_converter(_QUOTE_SCALE),
    'StringConverter': str,
    'BooleanConverter': _boolean_converter,
}


def _convert_value(value: Any, convert: Callable[[Any], Any], attribute: Attribute) -> Any:
    try:
        return convert(value)
    except (ValueError, TypeError) as e:
        log.warning("Failed to parse attribute '%s' (%s) value '%s': %s. Ignoring value.", attribute.name, attribute.uuid, value, e)
        return np.nan


def convert_attribute_types(df: pd.DataFrame, attributes: dict[str, Attribute]) -> pd.DataFrame:
    """Portfolio Performance stores every attribute value as text, the converter class of the attribute tells how to read it."""
    for uuid, attribute in attributes.items():
        convert = _CONVERTERS.get(attribute.converter.rpartition('$')[2])
        if convert is None:
            log.debug("Unknown converter type '%s' for attribute '%s' (%s), keeping the raw values", attribute.converter, attribute.name, uuid)
            continue

        df[uuid] = df[uuid].map(functools.partial(_convert_value, convert=convert, attribute=attribute), na_action='ignore')

    return df
