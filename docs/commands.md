# Commands

Details on the [commands](../README.md#commands) of _pp-terminal_. All of them read their defaults from the
[configuration file](../README.md#configuration); `pp-terminal init` prints its fully annotated reference.

## Inspect Portfolio

The displayed columns of `view accounts` and `view securities` are configurable via `[commands.view.accounts]` /
`[commands.view.securities]` in the [configuration file](../README.md#configuration) —
call a command with `--fields=xx` to list all available fields (`F4` in the terminal app). `oldestPurchaseDate`
is the day the oldest shares still held were bought or delivered (FIFO).

A dot after the latest price (in `view securities` and as sale price in `simulate share-sell`) tells how up-to-date it is,
counted in trading days (Monday to Friday, without public holidays) before the reporting date:
green for the last trading day, yellow for the last week and red for older prices. In the CSV and JSON output, the
price date is given instead (`salePriceDate`, or `latestPriceDate` if requested via `--fields`).

## Simulate Scenarios

Tax parameters (`[tax]`) and per-command assumptions (`[commands.simulate.*]`) live in the
[configuration file](../README.md#configuration)
(CLI options take precedence).

`simulate pmt` and `simulate pmt-outlook` take one or more assumed real returns, optionally blended from your asset allocation.
See [Withdrawal Planning](simulate_pmt.md) for the configuration and
the assumptions of the model.

`simulate share-sell` reuses the global `taxonomy` as the default for `--preserve-allocation`, and
`[commands.simulate.share-sell] min-amount` sets a per-order floor below which small holdings are consolidated or left unsold.
`--fields` selects the columns, e.g. `--summary --fields=SecurityName,TotalTax,NetProceeds`; the per-lot view and the `--summary`
plan offer different columns, `--fields=xx` lists the available ones.

`simulate vap` calculates the Vorabpauschale (preliminary taxes) for Germany:
![Vorabpauschale command in pp-terminal](sample_vorabpauschale.svg)

Only securities in a category listed with its exempt rate (Teilfreistellung) are funds, with Vorabpauschale and partial
exemption on a sale (`simulate share-sell`, `simulate pmt`). Without this configuration every security counts as a fund
without exemption, so the taxes are an upper bound:
```toml
[tax]
fund-taxonomy = "Wertpapierart"

[tax.exemption-rates]
"Exchange Traded Fund (ETF)" = 30
"Anleihen-ETF" = 0  # subcategories inherit the rate of their parent, unless listed
```

The calculation is based on the historical prices stored in Portfolio Performance. Banks calculate the Vorabpauschale from the
redemption price of the fund company, so with stock exchange prices as quote source the result may slightly deviate
from the bank statement. Distributions are only deducted if booked as dividends with the number of shares and,
where the deposit account's currency differs from the security's, the exchange rate.
All bookings of a security on one day count as one payout, so the same payout booked on different days is deducted twice
(a warning is shown within 3 days) and two payouts on the same day too little.

## Market News

By default the [onvista news feed](https://www.onvista.de/news/feed/rss.xml) is read. Pass `--feed <url>` (repeatable) or
configure your own feeds:
```toml
[commands.news]
feeds = ["https://www.onvista.de/news/feed/rss.xml"]
```

## Validate Data

The terminal app runs the validation in the background and lists the results in its notes. On the command line, use the
repeatable `--rule` option to run only specific rule types:
```bash
pp-terminal --file depot.xml validate --rule price-staleness --rule balance-limit
```

Rules are configured under `[commands.validate.accounts]` / `[commands.validate.securities]` as `[[...rules]]` arrays;
`pp-terminal init` lists every rule type and field. Each rule has a `type` and an optional `severity` (`error` default,
or `warning`). If an entity violates several rules of the same check (e.g. a warning and an error limit), only the most
severe one is reported:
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

## Export

Use the `--anonymize` flag to export an anonymized version:
```bash
pp-terminal --file depot.xml --anonymize export anonymized.xml
```

The flag works with every command, the terminal app and the MCP server as well. Per-attribute anonymization is configured
under `[anonymize.attributes."<uuid>"]` — a `provider` from [Faker](https://faker.readthedocs.io/en/master/providers.html)
plus optional `args`; the section's presence alone enables anonymization. The provider has to return a value of the
attribute's type as stored in the file, e.g. `pyfloat` for a percentage, `pyint` for an amount (in cents), a quote or
shares (both multiplied by 10^8), `date` for a date or `pybool` for a boolean.

## MCP Tools

The [MCP server](../README.md#mcp-server) offers these tools:

| Tool                         | Answers                                                                                               |
|------------------------------|-------------------------------------------------------------------------------------------------------|
| `query_securities`           | Securities with shares, latest price, cost basis, oldest purchase, Vorabpauschale, validation messages and taxonomies |
| `query_accounts`             | Deposit and securities accounts with their balances                                                   |
| `query_cash_flows`           | Cumulative deposits, withdrawals and net contributions per currency                                   |
| `query_security_prices`      | Historical prices of a security, by default the latest 250 or all since a given date                  |
| `query_fifo_lots`            | FIFO purchase lots with the tax due on their sale                                                     |
| `simulate_vap`               | Vorabpauschale per security for a year and whether the deposit account covers it                      |
| `simulate_sell_all`          | Taxes and net proceeds if everything were sold                                                        |
| `simulate_sell_shares`       | Taxes and net proceeds of selling a number of shares of one security                                  |
| `simulate_sell_target_net`   | Which shares to sell for a net amount with the least tax, optionally keeping the asset allocation     |
| `simulate_sell_target_gross` | Which shares to sell for a gross amount with the least tax, optionally keeping the asset allocation   |

The resources `portfolio://accounts`, `portfolio://securities` and `portfolio://taxonomies` list the entities with their
attributes. Assistants with shell access like Claude Code can additionally run any [command](../README.md#command-line) with
`--output json`, e.g. the withdrawal plan `simulate pmt`.
