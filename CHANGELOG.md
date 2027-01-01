# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `view taxonomies`, `simulate pmt`, `simulate pmt-outlook` and `simulate share-sell` convert other currencies with the
  exchange rates of the European Central Bank (`--no-exchange-rates` or `exchange-rates = false` to turn off); sales
  are taxed with their currency gain
- `simulate share-sell` accepts the ISIN or WKN of a security
- `simulate pmt-outlook` reports the largest yearly cut of the net withdrawal in bad markets (`worstNetChangeP10`)

### Changed

- `simulate vap` does not apply the Sparerpauschbetrag anymore; `--allowance` is removed
- `simulate pmt-outlook` shows the course over the years for a single return; `--per-year` and the question for the plan
  are removed
- The Vorabpauschale per share in the paid tax CSV files is expected in the base currency
- `view securities` shows a total only if all listed securities have the same currency
- `validate` reports only the most severe of several violated rules of the same check
- Commands start about a third faster: the MCP server, the terminal app, the Excel output and the anonymizer are only
  loaded when used
- The file is read directly instead of via ppxml2db and SQLite and loads several times faster; `--cache`/`--no-cache`
  are removed, the `.*.pp-terminal.db` files next to the XML can be deleted
- `view securities`, `validate` and `simulate vap` take about a third less time after loading

### Fixed

- `simulate share-sell --min-amount` missing the target without a warning
- Foreign currency transactions booked in the wrong currency or without converted fees and taxes
- `simulate interest` accruing the balance over the wrong days and leaving out accounts without a booking in the year
- `--output csv` rounding to two decimals instead of being as precise as JSON
- `validate` ignoring a second rule of the same type
- Amount attributes read 100 times too large, quote and share attributes as text (e.g. for `price-limit-from-attribute`)
- Classifications assigned to the wrong account or security in files without a securities account
- FIFO matching bookings of the same time in an arbitrary order instead of Portfolio Performance's (transfers before
  sales, otherwise as entered)
- A position of fractional shares counting as held after its complete sale
- FIFO lots of up to 0.0001 shares and `--in-stock` holdings of up to 0.001 shares (e.g. of a coin) missing
- Limit rules reporting a balance or cost basis that equals the limit
- `validate` crashing on a rule without `value` or a limit attribute that holds no number
- Crash on start with a locale that is not installed
- MCP tools failing on a date with a time zone
- `--anonymize` keeping quote feed URLs, names chosen by the user (investment plans, watchlists, dashboards) and
  attributes other than text

## [0.14.0] - 2026-12-29

### Added

- Interactive terminal user interface (TUI) when started without a command, reloading the file once Portfolio Performance saved it
- `news` for the latest stock market news from RSS and Atom feeds
- `view taxonomies` as a tree with allocation, target allocation and exempt rates
- `view securities` marks outdated prices and offers the `priceTrend` field
- `view accounts --with-balance`, `simulate share-sell --fields`

### Changed

- Funds and their exempt rates are configured per taxonomy category (`fund-taxonomy`, `[tax.exemption-rates]`);
  `exemption-rate`, `exemption-rate-attribute` and `simulate vap --exempt-rate` are removed
- `simulate share-sell` shows one order per account and security (`--lots` for every lot) and nets gains and losses within an order
- `simulate pmt` and `simulate pmt-outlook` tax the lots a withdrawal sells instead of the average gain of all lots
- Vorabpauschale is based on the first price of the year, also for funds without a price at its beginning
- Validation rules and the cost basis refer to the reporting date (e.g. `--by`) instead of today
- CSV and JSON output: camelCase columns in `view taxonomies`, only the requested fields in `view securities`, ISO dates
- The MCP server requires `mcp` 2.x

### Fixed

- Vorabpauschale of securities accounts with the same name counted twice
- Brackets in values vanishing from the output
- `--anonymize` not randomizing the latest price

## [0.13.0] - 2026-12-10

### Added

- `simulate pmt-outlook` to simulate the yearly recomputed amortization withdrawal over random market paths,
  with `expected-return`, `volatility` and `minimum-net` in `[commands.simulate.pmt]`

### Changed

- An invalid portfolio (schema violation) aborts with an error instead of only logging it and continuing without the data
- `validate` compares the paid tax CSV values against the Vorabpauschale per share after deducting distributions

### Fixed

- Prompts for a missing return or end date in `simulate pmt` crashing with an `AssertionError`
- Vorabpauschale deducts the gross distributions booked on the deposit accounts, so distributing funds get a lower or no Vorabpauschale
- Sales and depot transfers no longer consume lots purchased on a later day
- Vorabpauschale for securities bought and sold within the year matches sells to the oldest lots first (FIFO)
- Transactions and prices with a time of day are included when they are dated on the reporting day itself,
  e.g. a distribution on 31 December at 10:00 in `simulate vap` or a booking on the day passed to `--by` without a time

## [0.12.2] - 2026-11-15

### Changed

- Updated dependencies

## [0.12.1] - 2026-08-26

### Added

- Support for Portfolio Performance files saved as plain "XML" (without id attributes)
- Support for the `BooleanConverter` attribute type
- Start capital the withdrawal is based on in `simulate pmt`
- `--debug` as a synonym for `--verbose`
- Debug logging of the config and Portfolio Performance file paths actually used
- `view accounts --inactive` and `view securities --inactive` to also list retired (inactive) entries
- `view cash-flows` and the `query_cash_flows` MCP tool for deposits, withdrawals and net contributions per currency

### Changed

- Attribute columns are labelled with Portfolio Performance's column label instead of the longer attribute name
  (e.g. `TER` instead of `Gesamtkostenquote (TER)`), which is also what `--fields` now matches
- `view accounts` and `view securities` hide retired entries unless `--inactive` is passed;
  `view securities --active` is gone, as is the `active_only` argument of the `query_securities` MCP tool
- `simulate interest` json/csv keys are camelCase now: `meanBalance`, `simulatedInterest`, `actualInterest`

### Fixed

- `view accounts --fields` accepts an account attribute by uuid, not just by name
- Errors raised by a command (e.g. a mistyped `--fields` value) print a message instead of a stack trace
- Columns requested via `--fields` or the config file are no longer dropped from the table when they hold no values
- Currency columns in `view accounts` no longer appear in a random order
- `view accounts` lists accounts with a zero or negative balance and accounts without any transaction

## [0.11.0] - 2026-07-09

### Added 

- Claude Code GitHub Workflow
- Added possibility for plugins to define config toml
- Validation for negative shares

### Changed

- Updated dependencies

## [0.10.1] - 2026-04-14

### Fixed 

- Handle null property values in PP XML v69+

### Changed

- Updated dependencies

## [0.10.0] - 2026-02-11

### Added 

- MCP server via `mcp` command
- Portfolio Performance taxonomies are now available in `view securities` (cli) and `query_securities` (mcp)

### Changed

- Updated dependencies

## [0.9.0] - 2026-02-09

### Added

- Parse & validate paid taxes from CSV file
- Total VAP field and total row to `view securities`
- Make `simulate share-sell` support simulation of whole portfolio sell
- `--target-net` option to `simulate share-sell` to optimize sell for certain target net proceed
- `tolerance` option for validation rules
- `anonymize` flag in configuration file

### Changed

- Configuration file can now also be provided by environment variable `PP_TERMINAL_CONFIG` for easier handling
- Renamed `purchase-cost-limit` to `cost-basis-limit`
- Renamed `exemption_rate` to `exempt_rate`
- Renamed `--format` to `--output`
- Renamed `--columns` to `--fields
- `export` command now uses an argument for the output file
- Use Portfolio Performance converter classes for formatting

## [0.8.0] - 2026-02-06

### Added

- New validation rule for `validate` command to check for sufficient account balance for Vorabpauschale (VAP)
- Excel output format
- `--anonymize` is now a global flag instead of a subcommand so that it can be applied to every command

### Changed

- Renamed `simulate vorabpauschale` to shorter `simulate vap`
- Updated dependencies

## [0.7.0] - 2026-01-26

### Added

- New `export anonymized` command to create an anonymized version of the Portfolio Performance XML file

### Changed

- Switched from JSON to TOML configuration format to improve readability and to add comments
- Renamed `list` commands to more intuitive `view`
- Unified all column names to camelCase to align with Portfolio Performance
- Improved internal folder structure
- Updated dependencies

## [0.6.1] - 2026-01-11

### Fixed

- Issue with missing json schema in final build

## [0.6.0] - 2026-01-11

### Added 

- New `simulate share-sell` command
- New `list securities` command
- Parameters can now also be set via config json file for easier handling
- Support for `PercentPlainConverter` and `PercentConverter` for exempt rate defined in Portfolio Performance
- Added more tests

### Changed

- Colorized related account balance for Vorabpauschale simulations
- Updated dependencies

## [0.5.4] - 2025-07-30

### Changed

- Updated dependencies

## [0.5.2] - 2025-02-04

### Fixed

- Issue with "nan" being displayed in result table in case of missing locale

### Changed

- switched cache database file suffix to `.db` for `--debug`

## [0.5.1] - 2025-02-03

### Fixed

- `simulate vorabpauschale` command: per-security exemption rate was not taken into account

### Changed

- Interest rate option for simulate interest is now similar to the other commands
- Made "no results" message nicer

## [0.5.0] - 2025-02-03

### Added

- New command `simulate interest`
- Internal database is saved if `--debug` option is present

## [0.4.0] - 2025-02-02

### Fixed

- Issue if locale is not set

### Changed

- Commands for deposit and securities accounts are now grouped together and can be filtered via `--type` option
- Renamed `view` command to `list`
- Updated ppxml2db from 1.7 to 1.7.1

## [0.3.0] - 2025-01-29

### Added

- Multi-currency support
- Support for CSV and JSON output formats via `--format`

## [0.2.0] - 2025-01-27

### Changed

- Converted Portfolio Performance file argument to an option (`--file`)
- Renamed "depot" to "securities account" to align with Portfolio Performance terms and to make the purpose clearer
- Some readme clarifications

## [0.1.0] - 2025-01-25

Initial Release 🥳
