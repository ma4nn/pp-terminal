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

import base64
import hashlib
import io
import itertools
import os
import re
import subprocess  # nosec B404
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import resvg_py
from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont
from rich.color import Color
from rich.columns import Columns
from rich.console import Console, RenderableType
from rich.panel import Panel
from rich.terminal_theme import TerminalTheme
from rich.text import Text

from pp_terminal.output import strategy
from pp_terminal.output.strategy import OutputFormat

ROOT_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ROOT_DIR / 'tests' / 'fixtures'
DOCS_DIR = ROOT_DIR / 'docs'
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



class Screenshot(NamedTuple):
    width: int  # in columns, as narrow as the table allows to keep the text readable when scaled down
    command: list[str]
    animated: bool = False
    fields: str | None = None  # passed with --fields, but left out of the shown prompt to keep it short


# commands run against the anonymized fixture portfolio with a fixed date, so the images are reproducible
SCREENSHOTS: dict[str, Screenshot] = {
    'sample_share_sell.svg': Screenshot(144, ['simulate', 'share-sell', '--date', '2024-12-31', '--target-net', '12000', '--summary'], animated=True,
                                        fields='SecurityName,Shares,SalePrice,GrossProceeds,CapitalGain,TotalTax,TaxRatio,NetProceeds'),
    'sample_vorabpauschale.svg': Screenshot(112, ['simulate', 'vap', '--year', '2024', '--base-rate', '2.29']),
}

# the terminal app drawn in the style of the other images instead of shot live: its panels hold the output of their commands
TUI_MENU = 'ACCT  SEC  CASH  TXO  VAP  INT  SELL  PMT  OUTL  NEWS'
TUI_ACTIVE = 'VAP'  # runs in the first panel
TUI_KEYS = {'F1': 'Keys', 'F2': 'Go', 'F3': 'Parameters', 'F4': 'Fields', 'F5': 'Rerun', 'F6': 'Split', 'F7': 'Zoom', 'F8': 'Close', 'F9': 'Next', 'F10': 'Quit'}
TUI_ROW = 2  # panels, the rows are equally wide
TUI_PANELS = {
    'VORABPAUSCHALE': Screenshot(92, ['simulate', 'vap', '--year', '2024', '--base-rate', '2.29']),
    'ACCOUNTS': Screenshot(58, ['view', 'accounts', '--by', '2024-12-31'], fields='Name,Balance'),
    'SECURITIES': Screenshot(76, ['view', 'securities', '--in-stock', '--by', '2024-12-31'], fields='Name,Shares,MarketValue'),
    'INTEREST TAX': Screenshot(74, ['simulate', 'interest', '--year', '2024', '--interest-rate', '2']),
}

# timings of the animation in seconds
TYPING_START = 0.8
KEYSTROKE = 0.03
OUTPUT_DELAY = 0.6
LINE_DELAY = 0.04
HOLD = 10.0

AMBER = Color.parse(strategy.AMBER).get_truecolor().hex  # the hex rich renders the named theme color with
BACKGROUND = '#0d0d0f'
PANEL = '#1c1c1c'
GRAY = '#555555'
MARGIN = 32
PADDING = 28
BAR_HEIGHT = 40
SVG_PARTS = ('unique_id', 'char_width', 'char_height', 'line_height', 'terminal_width', 'terminal_height', 'styles', 'lines', 'backgrounds', 'matrix')

TERMINAL_THEME = TerminalTheme(
    (13, 13, 15),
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


def render(screenshot: Screenshot) -> tuple[Text, Text]:
    command = ['--config', 'kommer.toml', *screenshot.command]
    env = os.environ | {'FORCE_COLOR': '1', 'TTY_COMPATIBLE': '1', 'TERM': 'xterm-256color', 'COLUMNS': str(screenshot.width)} | dict.fromkeys(('LANGUAGE', 'LC_ALL', 'LC_NUMERIC', 'LANG'), 'C')  # the system locale would format the amounts
    env.pop('NO_COLOR', None)
    result = subprocess.run(  # nosec B603
        [sys.executable, '-m', 'pp_terminal.main', *command, *(['--fields', screenshot.fields] if screenshot.fields else [])],
        cwd=FIXTURES_DIR, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True,
    )

    prompt = Text.assemble(('$ ', f'bold {strategy.AMBER}'), ('pp-terminal ' + ' '.join(command), 'bold'))
    output = Text.from_ansi(result.stdout + result.stderr)
    output.rstrip()
    return prompt, output


SALES = [('WRLD', '2,469', '3.2%'), ('BOND', '2,697', '0.0%')]
TOTAL = ('TOTAL', '5,166', '1.5%')


def _row(cells: tuple[str, str, str]) -> str:
    ticker, net, tax = cells
    return f'{ticker:<6}{net:>7}{tax:>6}'


def _share_sale() -> str:
    title = '1 \u2502 SHARE SALE'
    rows = [f'<rect x="80" y="179" width="356" height="292" fill="{BACKGROUND}" stroke="{GRAY}" stroke-width="2"/>',
            f'<rect x="94" y="167" width="{int(len(title) * 13.5) + 20}" height="24" fill="{BACKGROUND}"/>',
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


def embed_fonts(text: str) -> str:
    faces = []
    for file, weight in (('FiraCode-Regular.ttf', 400), ('FiraCode-Bold.ttf', 700)):
        options = Options()
        options.flavor = 'woff'
        options.layout_features = []  # no ligatures, every glyph keeps its cell
        font = TTFont(FONTS_DIR / file, recalcTimestamp=False)
        subsetter = Subsetter(options)
        subsetter.populate(text=text)
        subsetter.subset(font)
        buffer = io.BytesIO()
        font.flavor = 'woff'
        font.save(buffer)
        faces.append(f'@font-face {{ font-family: "PP Fira Code"; font-weight: {weight}; '
                     f'src: url(data:font/woff;base64,{base64.b64encode(buffer.getvalue()).decode()}) format("woff"); }}')
    return '\n'.join(faces)


def _discrete(attribute: str, keyframes: list[tuple[float, float]], duration: float) -> str:
    values = ';'.join(f'{value:g}' for _, value in keyframes)
    key_times = ';'.join(f'{time / duration:.5f}' for time, _ in keyframes)
    return f'<animate attributeName="{attribute}" dur="{duration:g}s" repeatCount="indefinite" calcMode="discrete" values="{values}" keyTimes="{key_times}"/>'


class Cell(NamedTuple):
    char_width: float
    line_height: float


# the time of each keystroke with the line and column of the typed character
def _keystrokes(prompt_lengths: list[int]) -> list[tuple[float, int, int]]:
    cells = [(line, column) for line, length in enumerate(prompt_lengths) for column in range(len('$ ') if line == 0 else 0, length)]
    return [(TYPING_START + index * KEYSTROKE, line, column) for index, (line, column) in enumerate(cells)]


def _cursor(keystrokes: list[tuple[float, int, int]], cell: Cell, output_start: float, duration: float) -> str:
    positions = [(0.0, 0, len('$ '))] + [(time, line, column + 1) for time, line, column in keystrokes]
    return (f'<rect width="{cell.char_width:g}" height="{cell.line_height - 2:g}" fill="{AMBER}" opacity="0">'
            f'{_discrete("x", [(time, column * cell.char_width) for time, _, column in positions], duration)}'
            f'{_discrete("y", [(time, line * cell.line_height + 3) for time, line, _ in positions], duration)}'
            f'{_discrete("opacity", [(0.0, 1.0), (output_start, 0.0)], duration)}</rect>')


# types the command and then reveals the output line by line, renderers without animation show the final state
def animate_terminal(prompt_lengths: list[int], line_count: int, terminal: dict[str, str]) -> tuple[str, str]:
    cell = Cell(float(terminal['char_width']), float(terminal['line_height']))
    width, height = float(terminal['terminal_width']), float(terminal['terminal_height'])
    keystrokes = _keystrokes(prompt_lengths)
    output_start = keystrokes[-1][0] + OUTPUT_DELAY
    tops = [0.0] + [line * cell.line_height + 2 for line in range(1, len(prompt_lengths) + 1)]  # below the descenders of the line above
    reveal = [(0.0, 0.0)] + [(output_start + index * LINE_DELAY, min(index * cell.line_height, height) - tops[-1])
                             for index in range(len(prompt_lengths) + 1, line_count + 1)]
    duration = reveal[-1][0] + HOLD

    clip = ''
    for line in range(len(prompt_lengths)):
        typing = [(0.0, len('$ ') * cell.char_width if line == 0 else 0.0)] + \
            [(time, (column + 1) * cell.char_width) for time, typed_line, column in keystrokes if typed_line == line]
        clip += f'<rect y="{tops[line]:g}" width="{width:g}" height="{tops[line + 1] - tops[line]:g}">{_discrete("width", typing, duration)}</rect>'
    clip += f'<rect y="{tops[-1]:g}" width="{width:g}" height="{height - tops[-1]:g}">{_discrete("height", reveal, duration)}</rect>'
    return clip, _cursor(keystrokes, cell, output_start, duration)


def record(width: int, *renderables: RenderableType) -> tuple[Console, str, dict[str, str]]:
    with open(os.devnull, 'w', encoding='utf-8') as devnull:
        console = Console(record=True, width=width, file=devnull)
        for renderable in renderables:
            console.print(renderable)
    text = console.export_text(clear=False)
    parts = console.export_svg(theme=TERMINAL_THEME, code_format='\0'.join(f'{{{part}}}' for part in SVG_PARTS))
    return console, text, dict(zip(SVG_PARTS, parts.split('\0'), strict=True))


# GitHub shows the svg as an image which must not load external fonts, so the subset glyphs are embedded
def _window(text: str, terminal: dict[str, str], bars: tuple[str, str], clip: str = '', cursor: str = '') -> str:
    uid = terminal['unique_id']
    window_width = float(terminal['terminal_width']) + 2 * PADDING
    window_height = float(terminal['terminal_height']) + 2 * PADDING + 2 * BAR_HEIGHT
    title, footer, footer_y = *bars, window_height - BAR_HEIGHT
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {window_width + 2 * MARGIN:g} {window_height + 2 * MARGIN:g}">
  <style>
    {embed_fonts(text + title + re.sub('<[^>]+>', '', footer))}
    .frame {{ font-family: "PP Fira Code", "Fira Code", monospace; font-size: 18px; }}
    .{uid}-matrix {{ font-family: "PP Fira Code", "Fira Code", monospace; font-size: {terminal['char_height']}px; line-height: {terminal['line_height']}px; font-variant-ligatures: none; }}
    {terminal['styles']}
  </style>
  <defs>
    <filter id="shadow" x="-10%" y="-10%" width="120%" height="130%"><feDropShadow dx="0" dy="8" stdDeviation="10" flood-color="#000000" flood-opacity="0.35"/></filter>
    <clipPath id="{uid}-window"><rect width="{window_width:g}" height="{window_height:g}" rx="12"/></clipPath>
    <clipPath id="{uid}-clip-terminal">{clip or f'<rect width="{terminal["terminal_width"]}" height="{terminal["terminal_height"]}"/>'}</clipPath>
    {terminal['lines']}
  </defs>
  <g transform="translate({MARGIN}, {MARGIN})" class="frame">
    <rect width="{window_width:g}" height="{window_height:g}" rx="12" fill="{BACKGROUND}" filter="url(#shadow)"/>
    <g clip-path="url(#{uid}-window)">
      <rect width="{window_width:g}" height="{BAR_HEIGHT}" fill="{AMBER}"/>
      <text x="{PADDING}" y="27" font-weight="bold" fill="#000000" xml:space="preserve">{title}</text>
      <rect y="{footer_y:g}" width="{window_width:g}" height="{BAR_HEIGHT}" fill="{PANEL}"/>
      <text x="{PADDING}" y="{footer_y + 26:g}" fill="#e5e5e5" xml:space="preserve">{footer}</text>
    </g>
    <rect x="0.5" y="0.5" width="{window_width - 1:g}" height="{window_height - 1:g}" rx="12" fill="none" stroke="#ffffff" stroke-opacity="0.12"/>
    <g transform="translate({PADDING}, {BAR_HEIGHT + PADDING})" clip-path="url(#{uid}-clip-terminal)">
    {terminal['backgrounds']}
    <g class="{uid}-matrix">
    {terminal['matrix']}
    </g>
    </g>
    <g transform="translate({PADDING}, {BAR_HEIGHT + PADDING})">{cursor}</g>
  </g>
</svg>
'''


def render_screenshot(screenshot: Screenshot) -> str:
    fetch_fonts()
    prompt, output = render(screenshot)
    console, text, terminal = record(screenshot.width, prompt, output)
    prompt_lengths = [len(line.plain.rstrip()) for line in prompt.wrap(console, screenshot.width)]
    clip, cursor = animate_terminal(prompt_lengths, len(text.splitlines()), terminal) if screenshot.animated else ('', '')
    title = 'PP-TERMINAL \u2502 ' + ' '.join(argument.upper() for argument in screenshot.command[:2])
    formats = '  '.join(f'<tspan fill="{AMBER if output_format is OutputFormat.TABLE else GRAY}" font-weight="bold">{output_format.name}</tspan>'
                        for output_format in OutputFormat)
    return _window(text, terminal, (title, f'OUTPUT  {formats}'), clip, cursor)


def _function_keys(keys: dict[str, str]) -> str:
    return '   '.join(f'<tspan fill="{AMBER}" font-weight="bold">{key}</tspan> {label}' for key, label in keys.items())


def render_tui_screenshot() -> str:
    fetch_fonts()
    rows = []
    for row in itertools.batched(enumerate(TUI_PANELS.items(), 1), TUI_ROW):
        # only the tables, the terminal app shows the messages below them in its notes
        tables = [(output := render(screenshot)[1])[1:output.plain.index('\n\n')] for _, (_, screenshot) in row]
        height = max(len(table.split()) for table in tables) + 2
        rows.append(Columns((Panel(table, title=f'{number} \u2502 {title}', title_align='left', width=screenshot.width + 4, height=height,
                                   border_style=strategy.AMBER if number == 1 else GRAY)
                             for (number, (title, screenshot)), table in zip(row, tables)), padding=0))
    menu = Text(TUI_MENU, style=GRAY)
    menu.highlight_words([TUI_ACTIVE], f'bold {strategy.AMBER}')
    _, text, terminal = record(sum(screenshot.width + 4 for screenshot in list(TUI_PANELS.values())[:TUI_ROW]), menu, '', *rows)
    return _window(text, terminal, ('PP-TERMINAL \u2502 kommer.ids.xml \u2502 EUR', _function_keys(TUI_KEYS)))


# 1280x640 as required by GitHub, framed like the amber themed tui with the relevant content within the recommended 80px safe border
def render_social_preview() -> bytes:
    fetch_fonts()
    keys = _function_keys({'F1': 'Buy High', 'F2': 'Sell Low', 'F3': "Don't Panic"})
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="640" viewBox="0 0 1280 640"
     font-family="{FONT_FAMILY}">
  <rect width="1280" height="640" fill="{BACKGROUND}"/>
  <rect width="1280" height="44" fill="{AMBER}"/>
  <text x="80" y="30" font-size="22" font-weight="bold" fill="#000000">PP-TERMINAL \u2502 ATH</text>
  <g transform="translate(49, 0)">{_share_sale()}
  <text x="506" y="300" font-size="88" font-weight="bold" font-family="{TITLE_FONT_FAMILY}" fill="#ffffff">pp-terminal</text>
  <text x="509" y="368" font-size="32" fill="#e5e5e5">Analytics terminal for</text>
  <text x="509" y="412" font-size="32" fill="#e5e5e5">Portfolio Performance<tspan fill="{AMBER}">\u2588</tspan></text></g>
  <rect y="596" width="1280" height="44" fill="{PANEL}"/>
  <text x="80" y="625" font-size="20" fill="#ffffff" xml:space="preserve">{keys}</text>
</svg>'''
    return bytes(resvg_py.svg_to_bytes(svg_string=svg, font_dirs=[str(FONTS_DIR)], skip_system_fonts=True))


def main() -> None:
    images = {filename: render_screenshot(screenshot) for filename, screenshot in SCREENSHOTS.items()} | {'sample_tui.svg': render_tui_screenshot()}
    for filename, svg in images.items():
        (DOCS_DIR / filename).write_text(svg, encoding='utf-8')
        print(f'written {DOCS_DIR / filename}')

    SOCIAL_PREVIEW.write_bytes(render_social_preview())
    print(f'written {SOCIAL_PREVIEW}')


if __name__ == '__main__':
    main()
