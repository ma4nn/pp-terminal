# pp-terminal - The Analytic Companion for Portfolio Performance

![build status](https://github.com/ma4nn/pp-terminal/actions/workflows/ci.yml/badge.svg) [![Join My Discord](https://dev-investor.de/wp-content/uploads/join-discord.svg)](https://dev-investor.de/chat)

A powerful command-line interface (CLI) that allows programmatic access to [Portfolio Performance](https://www.portfolio-performance.info/) data 
to offer a whole new level of insights into your assets.

_pp-terminal_ is a lightweight tool for all the nice-to-have features that won't make it into the official Portfolio Performance app.
This can be because of (country-)specific tax rules, complex Java implementation, highly individual requirements, 
too many edge-cases, etc.

## Use Cases

You can run the single commands individually or _pp-terminal_ can act as an [MCP server](#mcp-server) to give AI models like Claude Opus, Gemini or Qwen access to your 
(anonymized) portfolio to help you answer questions like:
- "Give me an overview of my portfolio"
- "Show me the top 5 positions of my portfolio"
- "What do you think about my portfolio allocation? Am I overweight anywhere?"
- "Do I have enough cash to cover the upcoming Vorabpauschale taxes?"
- "I need 1k EUR after tax. Which securities should I sell to minimize taxes?"
- "How much money can I take from my portfolio using PMT simulation?"

Thís application **supports specific tax concepts** like FIFO, [Sparer-Pauschbetrag](https://de.wikipedia.org/wiki/Sparer-Pauschbetrag),
[Grundfreibetrag](https://de.wikipedia.org/wiki/Grundfreibetrag_(Deutschland)), [Günstigerprüfung](https://de.wikipedia.org/wiki/G%C3%BCnstigerpr%C3%BCfung)
and [Teilfreistellungen](https://de.wikipedia.org/wiki/Investmentsteuergesetz_(Deutschland)).  

> [!IMPORTANT]
> I am not a tax consultant. All results of this application are just a non-binding indication and without guarantee.
> They may deviate from the actual values.

For example, _pp-terminal_ includes a CLI command to calculate the [Vorabpauschale](https://de.wikipedia.org/wiki/Vorabpauschale) (preliminary taxes) for Germany:
![Vorabpauschale command in pp-terminal](docs/sample_vorabpauschale.png)

> [!TIP]
> Using MoneyMoney for managing your finances? Check out how to [export Sankey Charts](https://github.com/ma4nn/moneymoney-sankey).

1. [Available Commands](#available-commands)
2. [Requirements](#requirements)
3. [Installing](#installing)
4. [Usage](#usage-)
5. [Contributing](#contributing)
6. [Known Limitations](#known-limitations-)
7. [License](#license)

## Available Commands

Code completion for commands and options is available.  
You can choose between different output formats like JSON, CSV or Excel with the `--output` option.

In addition to the standard set, you can easily [create your own commands](#user-content-create-your-own-command-️) 
and share them with the community.

By default, `pp-terminal --help` provides the following commands:

### Terminal User Interface (TUI)

Started without a command, _pp-terminal_ opens an interactive terminal user interface:
```
pp-terminal --file depot.xml
```
- **Navigate:** choose a tab by its mnemonic (`ACCT`, `SEC`, `VAP`, `PMT`, …) or type it, or any command line like `SEC --in-stock`, into the GO field
- **Play with parameters:** change a value above the result and the command runs again; empty fields show the defaults in use, including your configuration. The values you enter or type are remembered per portfolio file (in `~/.local/state/pp-terminal/tui.json`).
- **Compare in panels:** `F6` splits off a new panel with the current command, up to four. Each panel keeps its own command line and is updated live, e.g. withdrawal plans with different end dates side by side.
- **Drill down:** press Enter on a row, e.g. a security leads to its share sale plan, a row of that plan to its FIFO lots, a withdrawal plan to its outlook and an outlook row to its course over the years, charted for the net withdrawal and the capital.
- **Notes:** hints, warnings and the results of your [validation rules](#validate-data) are listed at the bottom. In the tables, a ▌ marks a row with a violation and the checked value, e.g. the cost basis, is highlighted (if its column and `Messages` are shown).

The colors follow a [Textual theme](https://textual.textualize.io/guide/design/#themes), switch it with `ctrl+p` or in the configuration file:
```toml
[tui]
theme = "nord"  # default: "amber"
```

### MCP Server

The application can be used to access Portfolio Performance data using an [MCP server](https://modelcontextprotocol.io/docs/getting-started/intro).  
This has several advantages over directly working on the XML file, e.g.
- Safely access sensitive financial data by e.g. anonymization and only exposing relevant portfolio information
- Significantly reduce context length and token usage

The MCP server can be started with the following command:
```
pp-terminal mcp
```

### Inspect Portfolio

| Command            | Description                                                                            |
|--------------------|----------------------------------------------------------------------------------------|
| `view accounts`    | Get detailed information about the balances per each deposit and/or securities account |
| `view cash-flows`  | Get the cumulative deposits, withdrawals and net contributions per currency            |
| `view securities`  | Get detailed information about the securities                                          |
| `view taxonomies`  | Get the allocation per taxonomy category compared with its target allocation           |

The displayed columns are configurable via `[commands.view.accounts]` / `[commands.view.securities]` in the
[configuration file](#configuration-file) — run `pp-terminal init` for the field reference, and call a command with
`--fields=xx` to list all available fields.

A dot after the latest price (in `view securities` and as sale price in `simulate share-sell`) tells how up-to-date it is,
counted in trading days (Monday to Friday, without public holidays) before the reporting date:
green for the last trading day, yellow for the last week and red for older prices. In the CSV and JSON output, the
price date is given instead (`latestPriceDate` / `salePriceDate`).

### Simulate Scenarios

| Command               | Description                                                                                        |
|-----------------------|----------------------------------------------------------------------------------------------------|
| `simulate interest`   | Calculate how much interest you should have been earned per account and compare with actual values |
| `simulate pmt`        | Calculate this year's net (after German tax) withdrawal so the portfolio lasts exactly N years at an assumed real return (amortization / annuity, recompute yearly) |
| `simulate pmt-outlook`| Simulate how that yearly recomputed withdrawal holds up over random market paths: the range of net withdrawals to expect and how often they fall short of your need |
| `simulate share-sell` | Calculate gains and taxes if a security would be sold in future (based on FIFO capital gains): one row per security, `--lots` lists every FIFO lot |
| `simulate vap`        | Run a simulation for the expected German preliminary tax ("Vorabpauschale") on the portfolio       |

Tax parameters (`[tax]`) and per-command assumptions (`[commands.simulate.*]`) live in the
[configuration file](#configuration-file); run `pp-terminal init` for the fully annotated reference (CLI options take precedence).

For `simulate pmt`, each `returns` entry is one scenario. An entry may be a fixed rate, or a per-category
table that is blended over your current asset allocation into a single rate (holdings not assigned to a
category in the taxonomy weigh in at 0%). The reserved `"*"` key sets a default rate for every category you
do not list explicitly, so you only override the ones that differ. Mixing entries lets you compare fixed
rates against your allocation:
```toml
taxonomy = "Asset Allocation"  # the Portfolio Performance taxonomy representing your asset allocation

[commands.simulate.pmt]
# fixed scenarios plus one blended from the allocation; keys are taxonomy category names
returns = [2, 4, 6, { "*" = 4.0, "Eigenkapital" = 5.0, "Fremdkapital" = 1.9 }]
```
Any such per-category returns are shown as an `expectedReturn` column (one per scenario) in `view taxonomies`, next to the
category's assignment counts, so you can cross-check them against your allocation.

`simulate pmt-outlook` replays the same plan over random markets. It compares one row per assumed return against
identical market paths and then asks which of them to show in detail, as the course over the years. With a single
`--return` that course follows right away; `--per-year` prints nothing but the course, e.g. for `--output json`:
```bash
pp-terminal --file depot.xml simulate pmt-outlook --return 3 --return 4 --expected-return 4.5 --volatility 17 --minimum-net 25000 --end-date 2081-12-31
pp-terminal --output json --file depot.xml simulate pmt-outlook --return 4 --expected-return 4.5 --volatility 17 --minimum-net 25000 --end-date 2081-12-31 --per-year
```
`--return` is the real return the plan assumes (it sets how much is withdrawn early versus late), while `--expected-return` and
`--volatility` describe the market the plan is tested against; they default to `expected-return` and `volatility` in
`[commands.simulate.pmt]`, as `--minimum-net` does to `minimum-net`. The outlook is a simplified model: one lognormal return
distribution for the whole capital with independent years, a constant tax rate and allowance, and no cash buffer kept apart.

`simulate share-sell` reuses the global `taxonomy` as the default for `--preserve-allocation`, and
`[commands.simulate.share-sell] min-amount` sets a per-order floor below which small holdings are consolidated or left unsold.

`simulate vap` is based on the historical prices stored in Portfolio Performance. Banks calculate the Vorabpauschale from the
redemption price of the fund company, so with stock exchange prices as quote source the result may slightly deviate
from the bank statement. Distributions are only deducted if booked as dividends with the number of shares and,
where the deposit account's currency differs from the security's, the exchange rate.
All bookings of a security on one day count as one payout, so the same payout booked on different days is deducted twice
(a warning is shown within 3 days) and two payouts on the same day too little.

### Market News

| Command | Description                                                                 |
|---------|-----------------------------------------------------------------------------|
| `news`  | Show the latest stock market news of RSS and Atom feeds, newest first (tab `NEWS` in the TUI) |

By default the [onvista news feed](https://www.onvista.de/news/feed/rss.xml) is read. Pass `--feed <url>` (repeatable) or
configure your own feeds:
```toml
[commands.news]
feeds = ["https://www.onvista.de/news/feed/rss.xml"]
```

### Validate Data

| Command    | Description                                      |
|------------|--------------------------------------------------|
| `validate` | Run all validation checks on the portfolio data  |

Use the repeatable `--rule` option to run only specific rule types:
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

| Command  | Description                                                                 |
|----------|-----------------------------------------------------------------------------|
| `export` | Save the Portfolio Performance XML file to a different location             |

Use the `--anonymize` flag to export an anonymized version:
```bash
pp-terminal --file depot.xml --anonymize export anonymized.xml
```

Per-attribute anonymization is configured under `[anonymize.attributes."<uuid>"]` — a `provider` from
[Faker](https://faker.readthedocs.io/en/master/providers.html) plus optional `args`; the section's presence alone enables
anonymization. Run `pp-terminal init` for the format.

## Requirements

- [pipx](https://pipx.pypa.io/latest/#install-pipx) or [uv](https://docs.astral.sh/uv/getting-started/installation/) to install the application (without having to worry about different Python runtimes)
- Portfolio Performance version >= 0.70.3
- Portfolio Performance file must be available as XML (with or without ID attributes)

## Installing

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
uvx pp-terminal --file=depot.xml view accounts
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

## Usage 💡

### Portfolio Performance XML File
> [!TIP]
> The application **does not modify** the original Portfolio Performance file and works completely offline.

All commands require the Portfolio Performance XML file as input.    
You can either provide that file as first option to the command
```
pp-terminal --file=depot.xml view accounts
```
or use a configuration file (see below).

To view all available arguments you can always use the `--help` option.

### Configuration File
To persist the CLI options you can pass a configuration file in [TOML format](https://toml.io/en/) with `pp-terminal --config=config.toml --help`.  

If no `--config` is given, the tool automatically loads `$XDG_CONFIG_HOME/pp-terminal/config.toml` (defaulting to `~/.config/pp-terminal/config.toml`) when that file exists.

The CLI options always overwrite the settings in the configuration file.

`pp-terminal init` prints the **complete annotated reference** — every option, commented out. The quickest start is to
write it to the auto-loaded location and uncomment what you need:

```
mkdir -p ~/.config/pp-terminal && pp-terminal init > ~/.config/pp-terminal/config.toml
```

### Customize Number Formats
If you want another formatting for numbers, assure that the terminal has the correct language settings, e.g. for Germany 
set environment variable `LANG=de_DE.UTF-8`.

### Disable Colored Output
To disable all colors in the console output for a better readability, you can set the `NO_COLOR=1` [environment variable](https://no-color.org/).

## Contributing

### Propose Changes

To contribute improvements to _pp-terminal_ just follow these steps:

1. Fork and clone this repository
2. Run `make`
3. Verify build with `uv run pp-terminal --version`
4. Create a new branch based on `master`: `git checkout master && git pull && git checkout -b your-patch`
5. Implement your changes in this new branch
6. Run `make` to verify everything is fine
7. Submit a [Pull Request](https://docs.github.com/de/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/about-pull-requests)

### Create Your Own Command ⚒️

Developers can easily extend the default _pp-terminal_ functionality by implementing their own commands. Therefore, the Python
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

Every command is available in the [TUI](#terminal-user-interface-tui) as well, without any extra code. How it appears there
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
To have the TUI draw a result as a line chart above its table, pass `charts=(Chart('Capital', 'year', ('capitalP10', 'capitalMedian')),)`
in its `TableOptions` (title, x column, y columns of the same unit); the other outputs ignore it.
A column holding a tuple of numbers per row is drawn as a sparkline in the tables and sorted by its change in the TUI;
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

The app uses [Typer](https://typer.tiangolo.com/) for composing the commands and [Rich](https://github.com/Textualize/rich)
for nice console outputs. The Portfolio Performance XML file is read with [ppxml2db](https://github.com/pfalcon/ppxml2db) 
and efficiently held in [pandas dataframes](https://pandas.pydata.org/).

If your command makes sense for a broader audience, I'm happy to accept a [pull request](#propose-changes).

## Issues 🚧

> [!IMPORTANT]
> The script is still in beta version, so there might be Portfolio Performance files that are not compatible with and also
> public APIs, config or option names may change.

In case you are experiencing any problems:
1. Use the [kommer sample](tests/fixtures/kommer.toml) or create an [anonymized version](#export) of your portfolio (verify!)
2. Add the `--verbose` option (or its synonym `--debug`) to the command that is causing the issue
3. And [submit a new issue](https://github.com/ma4nn/pp-terminal/issues/new) and include the results from steps 1. and 2.

## License

This project is licensed under the GNU General Public License v3.0 (GPL-3.0). See the [LICENSE](./LICENSE) file for more details.
