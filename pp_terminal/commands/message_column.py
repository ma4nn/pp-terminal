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

from typing import Any, Callable, Mapping

from pp_terminal.output.strategy import OutputStrategy
from pp_terminal.validation.engine import ValidationResult


def messages_renderer(
    validation_results: dict[str, ValidationResult],
    output: OutputStrategy
) -> Callable[..., Any]:
    """Returns a mapper turning an entity id into its rendered validation messages.

    The rendered value is format-specific: a display string for table/CSV, a
    structured severity object for JSON. Hence the ``Any`` return type.
    """
    def render(entity_id: Any, column_names: Mapping[str, str] | None = None) -> Any:
        result = validation_results.get(str(entity_id), ValidationResult.empty())
        columns = {(column_names or {}).get(column, column): is_error for column, is_error in result.columns.items()}
        return output.render_violations(result.violation_messages, result.has_errors, columns)
    return render
