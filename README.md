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
This includes **specific tax concepts** like FIFO, [Vorabpauschale](https://de.wikipedia.org/wiki/Vorabpauschale), [Sparer-Pauschbetrag](https://de.wikipedia.org/wiki/Sparer-Pauschbetrag)
and [Teilfreistellungen](https://de.wikipedia.org/wiki/Investmentsteuergesetz_(Deutschland)).

> [!IMPORTANT]
> I am not a tax consultant. All results of this application are just a non-binding indication and without guarantee.
> They may deviate from the actual values.

## Quick Start

```bash
pipx install pp-terminal          # update with: pipx upgrade pp-terminal
pp-terminal --file depot.xml
```

This opens the [terminal app](#terminal-app-tui) on your Portfolio Performance file. To let your AI assistant
query it, set up the [MCP server](#mcp-server).

- Requires [pipx](https://pipx.pypa.io/latest/#install-pipx) and Portfolio Performance >= 0.70.3, with the file saved as
  XML (with or without ID attributes)
- Without installing: `uvx pp-terminal --file depot.xml` (needs [uv](https://docs.astral.sh/uv/getting-started/installation/)),
  or run it in [Docker](https://github.com/ma4nn/pp-terminal/blob/master/docs/docker.md)
- The application **does not modify** your Portfolio Performance file and works offline (except for the news feeds and the [exchange rates](#configuration))

## Terminal App (TUI)

Started without a command, _pp-terminal_ opens its keyboard-driven terminal app. Set `file` in your
[configuration file](#configuration) and a plain `pp-terminal` is enough.

![The terminal app of pp-terminal with four panels](docs/sample_tui.svg)

Keep it open next to Portfolio Performance: whenever you save there, the file is loaded again and the changed values flash,
so you see right away how a booking affects your taxes or withdrawal plan. Compare scenarios in side-by-side panels, tweak
the parameters of a simulation and drill down from a security to its share sale plan and on to its FIFO lots.
The results of your [validation rules](https://github.com/ma4nn/pp-terminal/blob/master/docs/commands.md#validate-data) are always in view.

Each tab runs one of the [commands](#commands), and the GO field takes any command line, e.g. `SELL --target-net 5000`.
`F1` lists all keys. The panels and values you enter are remembered per portfolio file (in `~/.local/state/pp-terminal/tui.json`).

## MCP Server

The [MCP server](https://modelcontextprotocol.io/docs/getting-started/intro) lets AI assistants like Claude, Gemini or a
local model query your portfolio:
- "What do you think about my portfolio allocation? Am I overweight anywhere?"
- "Do I have enough cash to cover the upcoming Vorabpauschale taxes?"
- "I need 1k EUR after tax. Which securities should I sell to minimize taxes?"

This has several advantages over handing the XML file to the assistant:
- **Reliable numbers:** FIFO lots, taxes and balances are calculated by _pp-terminal_, the model only picks the tool and explains the result
- **Less exposure:** the assistant only sees the results of its queries instead of the whole file, optionally [anonymized](https://github.com/ma4nn/pp-terminal/blob/master/docs/commands.md#export)
- **Fewer tokens:** compact results instead of a large XML file significantly reduce context length and token usage
- **Up-to-date:** changes saved in Portfolio Performance are picked up with the next query, no restart needed

### Setup

The server communicates via stdio, so your AI client starts it itself. For [Claude Code](https://code.claude.com/):
```bash
claude mcp add --scope user pp-terminal -- pp-terminal --file /path/to/depot.xml mcp
```

<details>
<summary>Claude Desktop, Gemini CLI, LM Studio and most other clients take an <code>mcpServers</code> entry</summary>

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
`"command": "uvx"` and put `"pp-terminal"` first in the `args`; for Docker, see [here](https://github.com/ma4nn/pp-terminal/blob/master/docs/docker.md).
In Claude Desktop the file is opened via _Settings → Developer → Edit Config_.
</details>

The server reads your [configuration file](#configuration) as usual, e.g. for the tax rate. Its tools are listed in the
[command reference](https://github.com/ma4nn/pp-terminal/blob/master/docs/commands.md#mcp-tools); to try them without an AI client, use the
[MCP Inspector](https://github.com/modelcontextprotocol/inspector):
`npx @modelcontextprotocol/inspector -- pp-terminal --file depot.xml mcp`.

> [!CAUTION]
> Unless you run a local model, the results of the tools are sent to your AI provider. Add `--anonymize` before `mcp` to
> replace names and notes and to alter amounts and dates (ISINs and WKNs are kept, so the assistant still recognizes the
> securities). The results then no longer match your real portfolio, and changes to the file need a restart of the server.

## Command Line (CLI)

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
|        | `view prices`          | Historical prices of a security, optionally of a date range                                         |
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

In addition, you can easily [create your own commands](https://github.com/ma4nn/pp-terminal/blob/master/docs/plugins.md) and share them with the community.

The [command reference](https://github.com/ma4nn/pp-terminal/blob/master/docs/commands.md) has the details: configurable columns and the price age indicator,
the accuracy of the Vorabpauschale calculation, [withdrawal planning](https://github.com/ma4nn/pp-terminal/blob/master/docs/simulate_pmt.md), validation rules, news
feeds and anonymization.

## Configuration

Options can be persisted in a [TOML](https://toml.io/en/) file: `$XDG_CONFIG_HOME/pp-terminal/config.toml` (default
`~/.config/pp-terminal/config.toml`) is loaded automatically, any other one with `--config=config.toml`. CLI options
always take precedence. `pp-terminal init` prints the complete annotated reference with every option commented out:

```
mkdir -p ~/.config/pp-terminal && pp-terminal init > ~/.config/pp-terminal/config.toml
```

- **Exchange rates:** if the file contains other currencies than its base currency, the euro reference rates of the
  [European Central Bank](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)
  are loaded once a day (cached in `$XDG_CACHE_HOME/pp-terminal`, default `~/.cache/pp-terminal`) to convert the values that
  `view taxonomies`, `simulate pmt` and `simulate pmt-outlook` add up, and the sales of `simulate share-sell` with their
  currency gain; `--no-exchange-rates` or `exchange-rates = false` turns this off
- **Number formats** follow the language settings of your terminal, e.g. `LANG=de_DE.UTF-8` for Germany
- **Colors** are disabled with the [environment variable](https://no-color.org/) `NO_COLOR=1`

## Contributing

Bug fixes are always welcome. For a new feature please open an [issue](https://github.com/ma4nn/pp-terminal/issues) first,
and send one feature per pull request. The details and the development setup are described in [CONTRIBUTING.md](CONTRIBUTING.md).

You can also [create your own commands](https://github.com/ma4nn/pp-terminal/blob/master/docs/plugins.md) as plugins: they need no change in this repository and
appear in the terminal app without any extra code.

## Issues 🚧

> [!IMPORTANT]
> The application is still in beta: some Portfolio Performance files may not be compatible yet, and public APIs, config
> or option names may change.

In case you are experiencing any problems:
1. Use the [kommer sample](tests/fixtures/kommer.toml) or create an [anonymized version](https://github.com/ma4nn/pp-terminal/blob/master/docs/commands.md#export) of your portfolio (verify!)
2. Add the `--debug` option to the command that is causing the issue
3. And [submit a new issue](https://github.com/ma4nn/pp-terminal/issues/new) and include the results from steps 1. and 2.

> [!TIP]
> Using MoneyMoney for managing your finances? Check out my extension to [export interactive Sankey Charts](https://github.com/ma4nn/moneymoney-sankey).

## License

This project is licensed under the GNU General Public License v3.0 (GPL-3.0). See the [LICENSE](./LICENSE) file for more details.