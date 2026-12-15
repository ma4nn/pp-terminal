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

import os
import subprocess  # nosec B404
import sys
from pathlib import Path

from rich.console import Console
from rich.terminal_theme import TerminalTheme
from rich.text import Text

ROOT_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ROOT_DIR / 'tests' / 'fixtures'
DOCS_DIR = ROOT_DIR / 'docs'
WIDTH = 160
TITLE = 'pp-terminal - Your Analytic Companion for Portfolio Performance'

# commands run against the anonymized fixture portfolio with a fixed date, so the images are reproducible
SCREENSHOTS: dict[str, list[str]] = {
    'sample_share_sell.svg': ['simulate', 'share-sell', '--date', '2024-12-31', '--target-net', '12000', '--summary'],
    'sample_vorabpauschale.svg': ['simulate', 'vap', '--year', '2024', '--base-rate', '2.29', '--allowance', '0'],
}

TERMINAL_THEME = TerminalTheme(
    (0, 0, 0),
    (229, 229, 229),
    [
        (0, 0, 0), (205, 49, 49), (13, 188, 121), (229, 229, 16),
        (36, 114, 200), (188, 63, 188), (17, 168, 205), (229, 229, 229),
    ],
    [
        (102, 102, 102), (241, 76, 76), (35, 209, 139), (245, 245, 67),
        (59, 142, 234), (214, 112, 214), (41, 184, 219), (255, 255, 255),
    ],
)


def render(command: list[str]) -> Text:
    env = os.environ | {'FORCE_COLOR': '1', 'TTY_COMPATIBLE': '1', 'COLUMNS': str(WIDTH)}
    env.pop('NO_COLOR', None)
    result = subprocess.run(  # nosec B603
        [sys.executable, '-m', 'pp_terminal.main', '--config', 'kommer.toml', '--no-cache', *command],
        cwd=FIXTURES_DIR, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True,
    )

    prompt = Text.assemble(('$ ', 'bold green'), ('pp-terminal ' + ' '.join(command), 'bold'), '\n\n')
    return prompt + Text.from_ansi(result.stdout + result.stderr)


def main() -> None:
    for filename, command in SCREENSHOTS.items():
        with open(os.devnull, 'w', encoding='utf-8') as devnull:
            console = Console(record=True, width=WIDTH, file=devnull)
            console.print(render(command))
        console.save_svg(str(DOCS_DIR / filename), title=TITLE, theme=TERMINAL_THEME)
        print(f'written {DOCS_DIR / filename}')


if __name__ == '__main__':
    main()
