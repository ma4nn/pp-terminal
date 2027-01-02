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

import typer

from pp_terminal.commands.metadata import command_metadata

app = typer.Typer()

# Lines with a commented-out setting start with "#" directly (e.g. "#rate = 26.375"),
# explanatory prose starts with "# ". A test relies on this to uncomment every setting
# and validate the result against the config model, so keep the convention intact.
CONFIG_TEMPLATE = """\
# pp-terminal configuration
#
# Save this file as ~/.config/pp-terminal/config.toml (respecting $XDG_CONFIG_HOME)
# to have it loaded automatically, or pass it explicitly with --config <path>.
# CLI options always override the values set here.
#
# Every setting below is commented out and shows its default or an example value.
# Uncomment the lines you want to customise. Documentation:
# https://github.com/ma4nn/pp-terminal

# --- General ---

# Portfolio Performance file to analyse.
#file = "portfolio_performance.xml"

# Number of decimal places for numeric output.
#precision = 4

# Convert other currencies into the base currency with the euro reference rates of the European Central Bank.
# They are loaded once a day from www.ecb.europa.eu, and only if the file contains another currency (similar to what Portfolio Performance does internally).
#exchange-rates = true

# Taxonomy used for asset-class grouping, by its name in Portfolio Performance.
#taxonomy = "Asset Allocation"

# --- Taxes ---

#[tax]
# Capital gains tax rate in percent (Abgeltungsteuer incl. Soli).
# With church tax: 27.8186 (8 %) or 27.9951 (9 %).
#rate = 26.375
# CSV file(s) with the Vorabpauschale already taxed per share (isin;year;deemed_income), in the base currency of the file.
#files = ["taxes_paid.csv"]
# Taxonomy that tells the funds: only securities in a category of [tax.exemption-rates] are funds.
# Without it every security is a fund without partial exemption.
#fund-taxonomy = "Wertpapierart"
# Annual tax-free allowance (Sparerpauschbetrag) in account currency.
#allowance = 1000.0

# Partial exemption in percent (Teilfreistellung) per category of the fund-taxonomy and its subcategories.
#[tax.exemption-rates]
#Aktienfonds = 30.0
#"Exchange Traded Fund (ETF)" = 30.0

# --- View: accounts ---

# Columns to show; attribute UUIDs are allowed as field names.
#[commands.view.accounts]
#fields = ["AccountId", "Name", "Balance"]

# --- View: securities ---

#[commands.view.securities]
#fields = ["SecurityId", "WKN", "Name", "Shares", "Messages"]

# --- Simulate: pmt (withdrawal plan) ---

#[commands.simulate.pmt]
# Expected annual real returns in percent; each list entry is one scenario to compare.
# An entry may also be a per-category table (keys are taxonomy category names, see the
# "view taxonomies" command): it is blended over your current allocation into a single
# rate and requires the "taxonomy" setting above. The reserved "*" key sets a default
# rate for every category not listed explicitly, e.g.:
#returns = [2, 4, 6, { "*" = 4.0, "Eigenkapital" = 5.0, "Fremdkapital" = 1.9 }]
# End date of the withdrawal horizon.
#end-date = 2055-12-31
# Market assumptions of "simulate pmt-outlook": expected annual real return and its
# volatility in percent, and the net amount you need per year.
#expected-return = 4.5
#volatility = 17
#minimum-net = 25000

# --- Simulate: share-sell ---

#[commands.simulate.share-sell]
# Minimum sale amount per position (must be > 0).
#min-amount = 500

# --- News ---

#[commands.news]
# RSS or Atom feeds the "news" command reads, newest articles first.
#feeds = ["https://www.onvista.de/news/feed/rss.xml"]

# --- Validate: account rules ---
# One [[...rules]] block per rule. Types: balance-limit,
# balance-limit-from-attribute, date-passed-from-attribute, vap-liquidity.

#[[commands.validate.accounts.rules]]
#type = "balance-limit"
#value = 25000
# severity: "error" (default) or "warning".
#severity = "warning"
# applies-to: restrict the rule to specific account UUIDs (optional).
#applies-to = ["11111111-2222-3333-4444-555555555555"]

# --- Validate: security rules ---
# Types: price-staleness, price-limit, price-limit-from-attribute,
# cost-basis-limit, cost-basis-limit-from-attribute, paid-tax-validation,
# negative-share-balance.

#[[commands.validate.securities.rules]]
#type = "price-staleness"
#severity = "warning"
# value: maximum age in days of the latest price, as of the reporting date.
#value = 30
# valid-months: restrict the rule to these calendar months of the reporting date, 1-12 (optional).
#valid-months = [3]
# tolerance: allowed slack before flagging (security rules only).
#tolerance = 0.0

# --- Anonymize ---
# Map attribute UUIDs to fake-data providers for --anonymize and export.
# The presence of this section alone enables anonymization.

#[anonymize.attributes."a1b2c3d4-e5f6-7890-abcd-ef1234567890"]
#provider = "iban"

#[anonymize.attributes."f9deb0dd-8bd7-47b1-ac3f-30fedd6a47e9"]
#provider = "pyfloat"
#args = { min_value = 0.0, max_value = 1.0, right_digits = 2 }
"""


@app.command(name="init")
@command_metadata(is_in_menu=False)
def init_config() -> None:
    """
    Print a sample configuration file with every option commented out.

    Redirect it to create a config, e.g. `pp-terminal init > config.toml`.
    """

    typer.echo(CONFIG_TEMPLATE)
