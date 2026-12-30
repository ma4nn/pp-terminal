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

import atexit
import locale
import sys
from pathlib import Path
from types import SimpleNamespace
import logging
import zlib
from typing import Any, Optional, Annotated

from rich import print # pylint: disable=redefined-builtin
from rich.console import Console as RichConsole
from rich.highlighter import NullHighlighter
import typer
from typer import rich_utils
from typer.core import TyperGroup
from typer_config import use_config

from pp_terminal.commands.metadata import command_metadata
from pp_terminal.output.strategy_factory import create_strategy
from pp_terminal.utils.config import validated_config_callback, get_config, get_config_path
from pp_terminal.exceptions import InputError
from pp_terminal.utils.helper import set_precision
from pp_terminal.output.log_handler import TaggedRichHandler
from pp_terminal.output.strategy import AMBER, BOLD_AMBER, THEME, OutputFormat
from pp_terminal.utils.plugins import load_command_plugins
from pp_terminal.data.ecb_exchange_rates import exchange_rates_of
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder, CachedPpPortfolioBuilder
from pp_terminal.domain.portfolio import Portfolio
from . import __version__

VERBOSE_HINT = '%s (run with --verbose for details)'


class ErrorHandlingGroup(TyperGroup):
    """Commands raise InputError once the main callback has returned, out of reach of its own handler."""

    def invoke(self, ctx: Any) -> Any:  # typer vendors its own click, so the Context type is not click's
        try:
            return super().invoke(ctx)
        except InputError as e:
            # read the flag from the parsed parameters, ctx.obj is unset when the callback itself failed
            if ctx.params.get('verbose'):
                raise

            log.critical(VERBOSE_HINT, e)
            raise typer.Abort() from e


rich_utils.STYLE_OPTION = rich_utils.STYLE_SWITCH = rich_utils.STYLE_NEGATIVE_OPTION = rich_utils.STYLE_NEGATIVE_SWITCH = BOLD_AMBER
rich_utils.STYLE_COMMANDS_TABLE_FIRST_COLUMN = BOLD_AMBER
rich_utils.STYLE_USAGE = AMBER


app = typer.Typer(rich_markup_mode="rich", cls=ErrorHandlingGroup)
app.add_typer(typer.Typer(no_args_is_help=True), name="simulate", help="Run simulations on the portfolio data, like share sells or German Vorabpauschale.")
app.add_typer(typer.Typer(no_args_is_help=True), name="view", help="View details about portfolio entities like accounts or securities.")

LOG_CONSOLE = RichConsole(stderr=True, theme=THEME)

# init default logging (this is e.g. import for errors during command plugin load)
logging.basicConfig(level=logging.WARN, format="%(message)s", datefmt="[%X]",
                    handlers=[TaggedRichHandler(rich_tracebacks=False, show_time=False, show_path=False, console=LOG_CONSOLE, highlighter=NullHighlighter())])
log = logging.getLogger(__name__)

locale.setlocale(category=locale.LC_ALL, locale='')

# Load external plugins dynamically
load_command_plugins(app)


@app.command(name="mcp")
@command_metadata(is_in_tui=False)  # takes over the terminal itself
def start_mcp(ctx: typer.Context) -> None:
    """Start MCP server for AI client access to portfolio data."""
    from pp_terminal.mcp_server import create_mcp_server  # pylint: disable=import-outside-toplevel

    # the file as saved by Portfolio Performance, not its anonymized copy that only load() refreshes
    create_mcp_server(ctx.obj.file, ctx.obj.config, ctx.obj.load).run(transport='stdio')


def version_callback(value: bool) -> None:
    if value:
        print(f"[bold]pp-terminal[/bold] version: {__version__}")
        raise typer.Exit()


def _anonymize(original_file: Path, temp_path: Path) -> None:
    from pp_terminal.data.xml_anonymizer import XmlAnonymizer  # pylint: disable=import-outside-toplevel

    # Use deterministic seed based on file path (crc32, as str hashes are randomized per process)
    seed = zlib.crc32(str(original_file.resolve()).encode()) % (2**31)
    log.debug("Anonymizing data with seed %d", seed)

    anonymize_config = get_config().anonymize
    attributes = {uuid: spec.model_dump(by_alias=True) for uuid, spec in anonymize_config.attributes.items()} if anonymize_config else {}
    XmlAnonymizer(seed=seed, config=attributes).anonymize_file(original_file, temp_path)
    log.debug("Created anonymized file at %s", temp_path)


def _anonymized_temp_path(original_file: Path) -> Path:
    temp_path = original_file.parent / f".{original_file.stem}.anon{original_file.suffix}"

    # Register cleanup on program exit
    def cleanup() -> None:
        try:
            temp_path.unlink(missing_ok=True)
            log.debug("Removed temporary anonymized file at %s", temp_path)
        except OSError as e:
            log.warning("Failed to remove temporary file %s: %s", temp_path, e)

    atexit.register(cleanup)

    return temp_path


def is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


@app.callback(
    invoke_without_command=True,
    epilog="Small insights today, bigger returns tomorrow.",
    help=f"[bold]pp-terminal[/bold] version {__version__} by [link=https://dev-investor.de]dev-investor[/link]\n\nYour Analytics for Portfolio Performance"
)
@use_config(validated_config_callback)
def main(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        ctx: typer.Context,
        file: Annotated[Optional[Path], typer.Option(help="Portfolio Performance XML file.", show_default=False, exists=True, file_okay=True, dir_okay=False, readable=True)] = None,
        output: OutputFormat = OutputFormat.TABLE,
        precision: int = 4,
        cache: Annotated[bool, typer.Option('--cache/--no-cache', help='Create cache file for XML.')] = True,
        anonymize: Annotated[bool, typer.Option(help='Anonymize data before processing.')] = False,
        exchange_rates: Annotated[bool, typer.Option('--exchange-rates/--no-exchange-rates', help='Convert other currencies with the exchange rates of the European Central Bank, loaded once a day.')] = True,
        version: Annotated[  # pylint: disable=unused-argument
            Optional[bool],
            typer.Option("--version", callback=version_callback, is_eager=True),  # declared the option name to avoid --no-version
        ] = None,
        verbose: Annotated[Optional[bool], typer.Option('--verbose', '--debug', help='Enable verbose logging.')] = None,
) -> None:

    # commands like "init" bootstrap a config and thus need neither a file nor a portfolio
    if ctx.invoked_subcommand == "init":
        return

    if verbose:
        logging.basicConfig(force=True, level=logging.DEBUG, format="%(message)s", datefmt="[%X]",
                            handlers=[TaggedRichHandler(rich_tracebacks=True, show_time=False, console=LOG_CONSOLE, highlighter=NullHighlighter())])

    if config_path := get_config_path():
        log.debug('Loaded config from file "%s"', config_path)

    if ctx.invoked_subcommand is None and (file is None or not is_interactive()):
        ctx.get_help()
        raise typer.Exit(2)

    if file is None:
        raise typer.BadParameter("no Portfolio Performance file given, pass --file or set 'file' in your config", param_hint="'--file'")

    file = file.resolve()  # the reload of the tui changes the working directory meanwhile (in ppxml2db)
    log.debug('Using Portfolio Performance file "%s"', file)

    set_precision(precision)
    should_anonymize = anonymize or get_config().anonymize is not None
    source_file = _anonymized_temp_path(file) if should_anonymize else file

    def load() -> Portfolio:
        if should_anonymize:
            _anonymize(file, source_file)
        portfolio = (CachedPpPortfolioBuilder() if cache else PpPortfolioBuilder()).construct(source_file)
        if exchange_rates:
            portfolio.defer_exchange_rates(lambda: exchange_rates_of(portfolio))
        return portfolio

    watch = None
    if ctx.invoked_subcommand is None:
        from pp_terminal.tui.live import FileWatch  # pylint: disable=import-outside-toplevel

        watch = FileWatch(file)  # before loading, so a save meanwhile is loaded again

    try:
        ctx.obj = SimpleNamespace(
            file=file,
            source_file=source_file,
            load=load,  # reads the file again, e.g. once Portfolio Performance saved it
            portfolio=load(),
            output=create_strategy(output),
            config=get_config(),
            verbose=verbose or False)

        if should_anonymize:
            log.warning('The data has been anonymized, amounts do not reflect the real portfolio.')

    except (RuntimeError, InputError) as e:
        if verbose:
            raise e

        log.critical(VERBOSE_HINT, e)
        raise typer.Abort()

    if watch:
        from pp_terminal.tui import PortfolioTerminalApp  # pylint: disable=import-outside-toplevel

        PortfolioTerminalApp(ctx, watch).run()


if __name__ == "__main__":
    app()
