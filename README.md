# pp-terminal - Your Analytics for Portfolio Performance

![build status](https://github.com/ma4nn/pp-terminal/actions/workflows/ci.yml/badge.svg) [![Join My Discord](https://dev-investor.de/wp-content/uploads/join-discord.svg)](https://dev-investor.de/chat)

![pp-terminal — Your Analytics for Portfolio Performance](docs/social_preview.png)

_pp-terminal_ reads your [Portfolio Performance](https://www.portfolio-performance.info/) file and answers questions beyond the app:
which shares to sell to minimize taxes, how much Vorabpauschale is due or how much you can withdraw each year.

- **Explore** your portfolio in the interactive [terminal app](#terminal-app-tui): tabs, parameter forms, side-by-side panels
  and drill-down, updated live whenever you save in Portfolio Performance
- **Ask** your AI assistant via the [MCP server](#mcp-server): the numbers are calculated by _pp-terminal_, not guessed by the language model
- **Script** it on the [command line](#command-line) and export the results as JSON, CSV or Excel

It covers the nice-to-have features that won't make it into the official Portfolio Performance app, be it because of
(country-)specific tax rules, complex Java implementation, highly individual requirements or too many edge-cases.
This includes **specific tax concepts** like FIFO, [Vorabpauschale](https://de.wikipedia.org/wiki/Vorabpauschale), [Sparer-Pauschbetrag](https://de.wikipedia.org/wiki/Sparer-Pauschbetrag),
[Grundfreibetrag](https://de.wikipedia.org/wiki/Grundfreibetrag_(Deutschland)), [Günstigerprüfung](https://de.wikipedia.org/wiki/G%C3%BCnstigerpr%C3%BCfung)
and [Teilfreistellungen](https://de.wikipedia.org/wiki/Investmentsteuergesetz_(Deutschland)).

> [!IMPORTANT]
> I am not a tax consultant. All results of this application are just a non-binding indication and without guarantee.
> They may deviate from the actual values.

## Quick Start

```bash
pipx install pp-terminal
pp-terminal --file depot.xml
```

This opens the [terminal app](#terminal-app-tui) on your Portfolio Performance file (saved as XML). To let your AI assistant
query it, set up the [MCP server](#mcp-server). [Installing](#installing) shows alternatives with uv or Docker.

## Terminal App (TUI)

Started without a command, _pp-terminal_ opens its keyboard-driven terminal app:
```
pp-terminal --file depot.xml
```
Set `file` in your [configuration file](#configuration-file) and a plain `pp-terminal` is enough.

Keep it open next to Portfolio Performance: whenever you save there, the file is loaded again and the changed values flash,
so you see right away how a booking affects your taxes or withdrawal plan. Compare scenarios in side-by-side panels, tweak
the parameters of a simulation and drill down from a security to its share sale plan and on to its FIFO lots.
The results of your [validation rules](#validate-data) are always in view.

Each tab runs one of the [commands](#commands), and the GO field takes any command line, e.g. `SELL --target-net 5000`.
`F1` lists all keys. The panels and values you enter are remembered per portfolio file (in `~/.local/state/pp-terminal/tui.json`).

## MCP Server

The [MCP server](https://modelcontextprotocol.io/docs/getting-started/intro) lets AI assistants like Claude, Gemini or a
local model query your portfolio:
- "Give me an overview of my portfolio"
- "Show me the top 5 positions of my portfolio"
- "What do you think about my portfolio allocation? Am I overweight anywhere?"
- "Do I have enough cash to cover the upcoming Vorabpauschale taxes?"
- "I need 1k EUR after tax. Which securities should I sell to minimize taxes?"
- "How much have I deposited in total so far?"

This has several advantages over handing the XML file to the assistant:
- **Reliable numbers:** FIFO lots, taxes and balances are calculated by _pp-terminal_, the model only picks the tool and explains the result
- **Less exposure:** the assistant only sees the results of its queries instead of the whole file, optionally [anonymized](#export)
- **Fewer tokens:** compact results instead of a large XML file significantly reduce context length and token usage
- **Up-to-date:** changes saved in Portfolio Performance are picked up with the next query, no restart needed

### Setup

The server communicates via stdio, so your AI client starts it itself. For [Claude Code](https://code.claude.com/):
```bash
claude mcp add --scope user pp-terminal -- pp-terminal --file /path/to/depot.xml mcp
```

Claude Desktop (_Settings → Developer → Edit Config_) and most other clients, e.g. Gemini CLI or LM Studio, take an
`mcpServers` entry:
```json
{
  "mcpServers": {
    "pp-terminal": {
      "command": "/absolute/path/to/pp-terminal",
      "args": ["--file", "/path/to/depot.xml", "mcp"]
    }
  }
}
```
Desktop apps usually don't see the `PATH` of your shell, `which pp-terminal` tells the absolute path. With uv, use
`"command": "uvx"` and put `"pp-terminal"` first in the `args`; for Docker, see [Installing](#docker).

The server reads your [configuration file](#configuration-file) as usual, e.g. for the tax rate. To try the tools without
an AI client, use the [MCP Inspector](https://github.com/modelcontextprotocol/inspector):
`npx @modelcontextprotocol/inspector -- pp-terminal --file depot.xml mcp`.

> [!CAUTION]
> Unless you run a local model, the results of the tools are sent to your AI provider. Add `--anonymize` before `mcp` to
> replace names and notes and to alter amounts and dates (ISINs and WKNs are kept, so the assistant still recognizes the
> securities). The results then no longer match your real portfolio, and changes to the file need a restart of the server.

### Tools

| Tool                         | Answers                                                                                               |
|------------------------------|-------------------------------------------------------------------------------------------------------|
| `query_securities`           | Securities with shares, latest price, cost basis, Vorabpauschale, validation messages and taxonomies  |
| `query_accounts`             | Deposit and securities accounts with their balances                                                   |
| `query_cash_flows`           | Cumulative deposits, withdrawals and net contributions per currency                                   |
| `query_fifo_lots`            | FIFO purchase lots with the tax due on their sale                                                     |
| `simulate_vap`               | Vorabpauschale per security for a year and whether the deposit account covers it                      |
| `simulate_sell_all`          | Taxes and net proceeds if everything were sold                                                        |
| `simulate_sell_shares`       | Taxes and net proceeds of selling a number of shares of one security                                  |
| `simulate_sell_target_net`   | Which shares to sell for a net amount with the least tax, optionally keeping the asset allocation     |
| `simulate_sell_target_gross` | Which shares to sell for a gross amount with the least tax, optionally keeping the asset allocation   |

The resources `portfolio://accounts`, `portfolio://securities` and `portfolio://taxonomies` list the entities with their
attributes. Assistants with shell access like Claude Code can additionally run any [command](#command-line) with
`--output json`, e.g. the withdrawal plan `simulate pmt`.

## Command Line

Every tab of the terminal app is a command as well, ready for scripts, cron jobs or piping into other tools:
```bash
pp-terminal --file depot.xml view securities --in-stock
pp-terminal --file depot.xml --output csv simulate share-sell --target-net 5000 > plan.csv
```

For example, find out which shares to sell to receive a certain amount after taxes:
![Share sell simulation in pp-terminal](docs/sample_share_sell.svg)

`--output` chooses between `table` (default), `csv`, `json` and `excel` (written as `output_<id>.xlsx` into the current
directory). `pp-terminal --help` lists all commands and options, `--install-completion` adds code completion to your shell.

## Commands

| Tab    | Command                | Description                                                                                         |
|--------|------------------------|-----------------------------------------------------------------------------------------------------|
| `ACCT` | `view accounts`        | Balances per deposit and securities account                                                         |
| `SEC`  | `view securities`      | Detailed information about the securities                                                           |
| `CASH` | `view cash-flows`      | Cumulative deposits, withdrawals and net contributions per currency                                 |
| `TXO`  | `view taxonomies`      | Allocation per taxonomy category compared with its target allocation                                |
| `VAP`  | `simulate vap`         | Expected German preliminary tax ("Vorabpauschale") per security and account                         |
| `INT`  | `simulate interest`    | Interest you should have earned per account compared with the actual one                            |
| `SELL` | `simulate share-sell`  | Gains, taxes and net proceeds of a future sale (FIFO), e.g. what to sell for a net amount           |
| `PMT`  | `simulate pmt`         | This year's net (after German tax) withdrawal so the portfolio lasts exactly N years (annuity, recomputed yearly) |
| `OUTL` | `simulate pmt-outlook` | How that withdrawal holds up over random market paths: the range to expect and how often it falls short of your need |
| `NEWS` | `news`                 | Latest stock market news of RSS and Atom feeds                                                      |
|        | `validate`             | Run all validation checks on the portfolio data (in the notes of the terminal app)                  |
|        | `export`               | Save the Portfolio Performance XML file to a different location, optionally anonymized              |
|        | `init`                 | Print the annotated configuration reference                                                         |
|        | `mcp`                  | Start the [MCP server](#mcp-server)                                                                 |

In addition, you can easily [create your own commands](#user-content-create-your-own-command-️) and share them with the community.

### Inspect Portfolio

The displayed columns of `view accounts` and `view securities` are configurable via `[commands.view.accounts]` /
`[commands.view.securities]` in the [configuration file](#configuration-file) — run `pp-terminal init` for the field
reference, and call a command with `--fields=xx` to list all available fields (`F4` in the terminal app).

A dot after the latest price (in `view securities` and as sale price in `simulate share-sell`) tells how up-to-date it is,
counted in trading days (Monday to Friday, without public holidays) before the reporting date:
green for the last trading day, yellow for the last week and red for older prices. In the CSV and JSON output, the
price date is given instead (`salePriceDate`, or `latestPriceDate` if requested via `--fields`).

### Simulate Scenarios

Tax parameters (`[tax]`) and per-command assumptions (`[commands.simulate.*]`) live in the
[configuration file](#configuration-file); run `pp-terminal init` for the fully annotated reference (CLI options take precedence).

`simulate pmt` and `simulate pmt-outlook` take one or more assumed real returns, optionally blended from your asset allocation.
See [Withdrawal Planning](https://github.com/ma4nn/pp-terminal/blob/master/docs/simulate_pmt.md) for the configuration and
the assumptions of the model.

`simulate share-sell` reuses the global `taxonomy` as the default for `--preserve-allocation`, and
`[commands.simulate.share-sell] min-amount` sets a per-order floor below which small holdings are consolidated or left unsold.
`--fields` selects the columns, e.g. `--summary --fields=SecurityName,TotalTax,NetProceeds`; the per-lot view and the `--summary`
plan offer different columns, `--fields=xx` lists the available ones.

`simulate vap` calculates the Vorabpauschale (preliminary taxes) for Germany:
![Vorabpauschale command in pp-terminal](docs/sample_vorabpauschale.svg)

The calculation is based on the historical prices stored in Portfolio Performance. Banks calculate the Vorabpauschale from the
redemption price of the fund company, so with stock exchange prices as quote source the result may slightly deviate
from the bank statement. Distributions are only deducted if booked as dividends with the number of shares and,
where the deposit account's currency differs from the security's, the exchange rate.
All bookings of a security on one day count as one payout, so the same payout booked on different days is deducted twice
(a warning is shown within 3 days) and two payouts on the same day too little.

### Market News

By default the [onvista news feed](https://www.onvista.de/news/feed/rss.xml) is read. Pass `--feed <url>` (repeatable) or
configure your own feeds:
```toml
[commands.news]
feeds = ["https://www.onvista.de/news/feed/rss.xml"]
```

### Validate Data

The terminal app runs the validation in the background and lists the results in its notes. On the command line, use the
repeatable `--rule` option to run only specific rule types:
```bash
pp-terminal --file depot.xml validate --rule price-staleness --rule balance-limit
```

Rules are configured under `[commands.validate.accounts]` / `[commands.validate.securities]` as `[[...rules]]` arrays;
`pp-terminal init` lists every rule type and field. Each rule has a `type` and an optional `severity` (`error` default,
or `warning`), and rules run in the given order, triggering once per entity:
```toml
[[commands.validate.securities.rules]]
type = "price-staleness"
value = 30
severity = "warning"
```

Rules check the portfolio as of the reporting date (today, or `--by` in `view accounts` / `view securities`):
`price-staleness` measures the age of the latest price up to that date, and `date-passed-from-attribute` compares
against it.

**Built-in rule:** `negative-share-balance` runs by default (severity `warning`, tolerance `0.001` shares) and flags
securities with a negative share balance in any account — a sign of missing or inconsistent transactions, since short
positions aren't supported by Portfolio Performance. Configuring the rule yourself replaces the built-in default; set
`valid-months = []` to disable it.

**Temporal constraints:** every rule accepts `valid-months` (e.g. `[12, 1]`) to run only when the reporting date falls
into the given calendar months — useful for seasonal checks like VAP liquidity in December/January.

### Export

Use the `--anonymize` flag to export an anonymized version:
```bash
pp-terminal --file depot.xml --anonymize export anonymized.xml
```

The flag works with every command, the terminal app and the MCP server as well. Per-attribute anonymization is configured
under `[anonymize.attributes."<uuid>"]` — a `provider` from [Faker](https://faker.readthedocs.io/en/master/providers.html)
plus optional `args`; the section's presence alone enables anonymization. Run `pp-terminal init` for the format.

> [!TIP]
> Using MoneyMoney for managing your finances? Check out my extension to [export interactive Sankey Charts](https://github.com/ma4nn/moneymoney-sankey).

## Installing

### Requirements

- [pipx](https://pipx.pypa.io/latest/#install-pipx) or [uv](https://docs.astral.sh/uv/getting-started/installation/) to install the application (without having to worry about different Python runtimes)
- Portfolio Performance version >= 0.70.3
- Portfolio Performance file must be available as XML (with or without ID attributes)

### pipx (recommended)

```
pipx install pp-terminal
```

Once installed, update to the latest with:

```
pipx upgrade pp-terminal
```

### uv

Alternatively, run it without installing via uv:

```
uvx pp-terminal --file=depot.xml
```

### Docker

As an alternative you can build a Docker image from the PyPI release:

```bash
docker build -t pp-terminal - <<'EOF'
FROM python:3.14-slim
RUN pip install --no-cache-dir pp-terminal
WORKDIR /data
ENTRYPOINT ["pp-terminal"]
EOF
```

Mount the directory containing your Portfolio Performance XML file at `/data`:

```bash
docker run --rm -t --user "$(id -u):$(id -g)" -v "$PWD:/data" pp-terminal --file depot.xml view accounts
```

To use it as an [MCP server](#mcp-server), let your MCP client run
`docker run -i --rm --network none --user "$(id -u):$(id -g)" -v /path/to/portfolio:/data pp-terminal --file depot.xml mcp`.

The container does not see your configuration file (e.g. anonymization settings): place it next to the XML file and add `--config=config.toml`.

## Configuration 💡

### Portfolio Performance XML File
> [!TIP]
> The application **does not modify** the original Portfolio Performance file and works offline (except for the news feeds).

All commands require the Portfolio Performance XML file as input: pass it with the `--file` option or set `file` in the
configuration file (see below). To start faster next time, a cache file `.<name>.<checksum>.pp-terminal.db` is written next
to it, `--no-cache` turns this off.

To view all available arguments you can always use the `--help` option.

### Configuration File
To persist the CLI options you can pass a configuration file in [TOML format](https://toml.io/en/) with `pp-terminal --config=config.toml`.

If no `--config` is given, the tool automatically loads `$XDG_CONFIG_HOME/pp-terminal/config.toml` (defaulting to `~/.config/pp-terminal/config.toml`) when that file exists.

The CLI options always overwrite the settings in the configuration file.

`pp-terminal init` prints the **complete annotated reference** — every option, commented out. The quickest start is to
write it to the auto-loaded location and uncomment what you need:

```
mkdir -p ~/.config/pp-terminal && pp-terminal init > ~/.config/pp-terminal/config.toml
```

### Customize Number Formats
If you want another formatting for numbers, make sure that the terminal has the correct language settings, e.g. for Germany 
set environment variable `LANG=de_DE.UTF-8`.

### Disable Colored Output
To disable all colors in the console output for better readability, you can set the `NO_COLOR=1` [environment variable](https://no-color.org/).

## Contributing

### Propose Changes

To contribute improvements to _pp-terminal_ just follow these steps:

1. Fork and clone this repository
2. Run `make`
3. Verify build with `uv run pp-terminal --version`
4. Create a new branch based on `master`: `git checkout master && git pull && git checkout -b your-patch`
5. Implement your changes in this new branch
6. Run `make` to verify everything is fine
7. Submit a [Pull Request](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/about-pull-requests)

### Create Your Own Command ⚒️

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

Every command is available in the [terminal app](#terminal-app-tui) as well, without any extra code. How it appears there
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
when a result row is chosen: it gets a `DrillDown` (the row, its `security_id`/`account_id` and the source command line) and
returns the arguments to run with, a `Link` to open in the browser instead (e.g. of a news article), or `None` if the row is
none of its business.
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
with [ppxml2db](https://github.com/pfalcon/ppxml2db) and efficiently held in [pandas dataframes](https://pandas.pydata.org/).

If your command makes sense for a broader audience, I'm happy to accept a [pull request](#propose-changes).

## Issues 🚧

> [!IMPORTANT]
> The application is still in beta: some Portfolio Performance files may not be compatible yet, and public APIs, config
> or option names may change.

In case you are experiencing any problems:
1. Use the [kommer sample](tests/fixtures/kommer.toml) or create an [anonymized version](#export) of your portfolio (verify!)
2. Add the `--debug` option to the command that is causing the issue
3. And [submit a new issue](https://github.com/ma4nn/pp-terminal/issues/new) and include the results from steps 1. and 2.

## License

This project is licensed under the GNU General Public License v3.0 (GPL-3.0). See the [LICENSE](./LICENSE) file for more details.
