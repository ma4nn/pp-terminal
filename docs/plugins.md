# Create Your Own Command

Developers can easily extend the default _pp-terminal_ functionality by implementing their own commands. For this, the Python
[entry point](https://packaging.python.org/en/latest/specifications/entry-points/) `pp_terminal.commands` is provided.
To hook into a sub-command, e.g. `view`, you have to prefix the entry point name with `view.`.

The most basic _pp-terminal_ command looks like this:

```python
from pp_terminal.output.strategy import Console
import typer

app = typer.Typer()
console = Console()


@app.command
def hello_world() -> None:
    console.print("Hello World")
```
This will result in the command `pp-terminal hello-world` being available.

For more sophisticated samples take a look at the packaged commands in the `pp_terminal/commands` directory,
e.g. a good starting point is [view_accounts.py](https://github.com/ma4nn/pp-terminal/blob/master/pp_terminal/commands/view_accounts.py).

The commands must be grouped by action, e.g. `view accounts` or `simulate share-sell`.

Every command is available in the [terminal app](../README.md#terminal-app-tui) as well, without any extra code. How it appears there
is up to the command, declared with `command_metadata` (all arguments optional):

```python
from pp_terminal.commands.metadata import command_metadata

@app.command(name="safe-withdrawal")
@command_metadata(mnemonic='SWR', title='Safe withdrawal rate')
def simulate_safe_withdrawal(ctx: typer.Context) -> None:
    ...
```
Without a mnemonic, the tab is named after the command; `is_in_menu=False` leaves it out of the menu (it can still be typed
into the GO field), and `available_fields` lists the choices of a `--fields` option. With `drill_down`, the command opens
when a result row is chosen: it gets a `DrillDown` (the row, its `security_id`/`account_id`, the source command line and its parsed parameters) and
returns the arguments to run with, a `Link` to open in the browser instead (e.g. of a news article), or `None` if the row is
none of its business.
The decimal numbers of a result are shown as money, unless `units={'shares': Unit.SHARES, 'rate': Unit.PERCENT}` of its `TableOptions` says otherwise.
To have the terminal app draw a result as a line chart above its table, pass `charts=(Chart('Capital', 'year', ('capitalP10', 'capitalMedian')),)`
in its `TableOptions` (title, x column, y columns of the same unit); the other outputs ignore it.
A column holding a tuple of numbers per row is drawn as a sparkline in the tables and sorted by its change in the terminal app;
`bars=('allocation',)` draws a bar after each value of the columns given, scaled to the largest one, and
`tree=Tree('category', 'depth')` draws the branches of a tree in a column for rows in tree order.

Plugins can also contribute their own configuration section below `[commands]`. Register a [Pydantic](https://docs.pydantic.dev/)
model via the entry point `pp_terminal.config_model`, named after the command path:

```toml
# pyproject.toml
[project.entry-points."pp_terminal.config_model"]
"simulate.safe-withdrawal" = "my_plugin.config:SafeWithdrawalConfig"
```

```python
# my_plugin/config.py
from pp_terminal.utils.config import ConfigModel

class SafeWithdrawalConfig(ConfigModel):
    years: int = 40
```

Users can then configure `[commands.simulate.safe-withdrawal]` in their config file, and the command reads the validated,
typed values via `command_config(config, SafeWithdrawalConfig).years`. Because the model extends `ConfigModel`, unknown keys are
rejected and TOML-native types (dates, datetimes) are parsed automatically. Redefining a section that _pp-terminal_ itself or
another plugin already provides — or mounting inside one — is rejected. Entry point names have at most two segments (`<command>`
or `<group>.<command>`).

The app uses [Typer](https://typer.tiangolo.com/) for composing the commands, [Textual](https://textual.textualize.io/) for the
terminal app and [Rich](https://github.com/Textualize/rich) for nice console outputs. The Portfolio Performance XML file is read
with [lxml](https://lxml.de/) and efficiently held in [pandas dataframes](https://pandas.pydata.org/).

If your command makes sense for a broader audience, I'm happy to accept a [pull request](../CONTRIBUTING.md).
