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

import hashlib
import io
import os
import subprocess  # nosec B404
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath

import resvg_py
from rich.console import Console
from rich.terminal_theme import TerminalTheme
from rich.text import Text

ROOT_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ROOT_DIR / 'tests' / 'fixtures'
DOCS_DIR = ROOT_DIR / 'docs'
WIDTH = 160
TITLE = 'pp-terminal - Your Analytics for Portfolio Performance'
SOCIAL_PREVIEW = DOCS_DIR / 'social_preview.png'
FONTS_DIR = ROOT_DIR / 'build' / 'fonts'
# the OFL licensed fonts are fetched from npm, pinned by the sha256 of the tarball
FONTS: dict[str, tuple[str, list[str]]] = {
    'https://registry.npmjs.org/firacode/-/firacode-6.2.0.tgz': (
        '1b0f1c1ee893132ef18363b7d255964cb1fd7d616187776ca9efa88929dc99db',
        ['package/distr/ttf/FiraCode-Regular.ttf', 'package/distr/ttf/FiraCode-Bold.ttf'],
    ),
    'https://registry.npmjs.org/@expo-google-fonts/ibm-plex-mono/-/ibm-plex-mono-0.4.2.tgz': (
        '34f936e0e48bdb6284bb1b8f6bcff5e5e48045bf8fa63455b2f9497cb4536902',
        ['package/700Bold/IBMPlexMono_700Bold.ttf'],
    ),
}
FONT_FAMILY = 'Fira Code'
TITLE_FONT_FAMILY = 'IBM Plex Mono'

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
    command = ['--config', 'kommer.toml', *command]
    env = os.environ | {'FORCE_COLOR': '1', 'TTY_COMPATIBLE': '1', 'COLUMNS': str(WIDTH)} | dict.fromkeys(('LANGUAGE', 'LC_ALL', 'LC_NUMERIC', 'LANG'), 'C')  # the system locale would format the amounts
    env.pop('NO_COLOR', None)
    result = subprocess.run(  # nosec B603
        [sys.executable, '-m', 'pp_terminal.main', '--no-cache', *command],
        cwd=FIXTURES_DIR, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True,
    )

    prompt = Text.assemble(('$ ', 'bold green'), ('pp-terminal ' + ' '.join(command), 'bold'), '\n\n')
    return prompt + Text.from_ansi(result.stdout + result.stderr)


AMBER = '#fb8b1e'
GRAY = '#555555'
SALES = [('WRLD', '2,469', '3.2%'), ('BOND', '2,697', '0.0%')]
TOTAL = ('TOTAL', '5,166', '1.5%')


def _row(cells: tuple[str, str, str]) -> str:
    ticker, net, tax = cells
    return f'{ticker:<6}{net:>7}{tax:>6}'


def _share_sale() -> str:
    title = '1 \u2502 SHARE SALE'
    rows = [f'<rect x="80" y="179" width="356" height="292" fill="none" stroke="{GRAY}" stroke-width="2"/>',
            f'<rect x="94" y="167" width="{int(len(title) * 13.5) + 20}" height="24" fill="#000000"/>',
            f'<text x="102" y="186" font-size="22" font-weight="bold" fill="{AMBER}">{title}</text>',
            f'<text x="106" y="249" font-size="26" font-weight="bold" fill="{AMBER}" xml:space="preserve">{_row(("TICKER", "NET", "TAX"))}</text>']
    for index, sale in enumerate(SALES):
        y = 307 + index * 58
        if index == 1:
            rows.append(f'<rect x="82" y="{y - 37}" width="352" height="52" fill="#0050c8"/>')
        rows.append(f'<text x="106" y="{y}" font-size="26" fill="#ffffff" xml:space="preserve">{_row(sale)}</text>')
    rows.append(f'<line x1="106" y1="395" x2="410" y2="395" stroke="{GRAY}" stroke-width="2"/>')
    rows.append(f'<text x="106" y="435" font-size="26" font-weight="bold" fill="{AMBER}" xml:space="preserve">{_row(TOTAL)}</text>')
    return ''.join(rows)


def fetch_fonts() -> None:
    for url, (checksum, members) in FONTS.items():
        if all((FONTS_DIR / PurePosixPath(member).name).exists() for member in members):
            continue
        with urllib.request.urlopen(url, timeout=60) as response:  # nosec B310
            tarball = response.read()
        if hashlib.sha256(tarball).hexdigest() != checksum:
            raise RuntimeError(f'checksum mismatch for {url}')
        FONTS_DIR.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(tarball)) as archive:
            for member in members:
                file = archive.extractfile(member)
                if file is None:
                    raise RuntimeError(f'{member} not found in {url}')
                (FONTS_DIR / PurePosixPath(member).name).write_bytes(file.read())


# 1280x640 as required by GitHub, framed like the amber themed tui with the relevant content within the recommended 80px safe border
def render_social_preview() -> bytes:
    fetch_fonts()
    keys = '   '.join(f'<tspan fill="{AMBER}" font-weight="bold">{key}</tspan><tspan fill="#ffffff"> {label}</tspan>' for key, label in (('F1', 'Buy High'), ('F2', 'Sell Low'), ('F3', "Don't Panic")))
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="640" viewBox="0 0 1280 640"
     font-family="{FONT_FAMILY}">
  <rect width="1280" height="640" fill="#000000"/>
  <rect width="1280" height="44" fill="{AMBER}"/>
  <text x="80" y="30" font-size="22" font-weight="bold" fill="#000000">PP-TERMINAL \u2502 ATH</text>
  <g transform="translate(49, 0)">{_share_sale()}
  <text x="506" y="300" font-size="88" font-weight="bold" font-family="{TITLE_FONT_FAMILY}" fill="#ffffff">pp-terminal</text>
  <text x="509" y="368" font-size="32" fill="#e5e5e5">Your Analytics for</text>
  <text x="509" y="412" font-size="32" fill="#e5e5e5">Portfolio Performance<tspan fill="{AMBER}">\u2588</tspan></text></g>
  <rect y="596" width="1280" height="44" fill="#1c1c1c"/>
  <text x="80" y="625" font-size="20" xml:space="preserve">{keys}</text>
</svg>'''
    return bytes(resvg_py.svg_to_bytes(svg_string=svg, font_dirs=[str(FONTS_DIR)], skip_system_fonts=True))


def main() -> None:
    for filename, command in SCREENSHOTS.items():
        with open(os.devnull, 'w', encoding='utf-8') as devnull:
            console = Console(record=True, width=WIDTH, file=devnull)
            console.print(render(command))
        console.save_svg(str(DOCS_DIR / filename), title=TITLE, theme=TERMINAL_THEME)
        print(f'written {DOCS_DIR / filename}')

    SOCIAL_PREVIEW.write_bytes(render_social_preview())
    print(f'written {SOCIAL_PREVIEW}')


if __name__ == '__main__':
    main()
