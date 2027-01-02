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

import functools
import hashlib
import json
import logging
import math
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, cast

import pandas as pd
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError

from pp_terminal.commands.simulate_share_sell import prepare_share_sell_df, summarize_sell_plan
from pp_terminal.commands.view_accounts import prepare_accounts_df
from pp_terminal.commands.view_cash_flows import prepare_cash_flows_df, resolve_deposit_account
from pp_terminal.commands.view_prices import prepare_prices_df
from pp_terminal.commands.view_securities import prepare_securities_df
from pp_terminal.commands.view_taxonomies import prepare_taxonomies_df
from pp_terminal.domain.filters import clean_for_display
from pp_terminal.data.tax import category_exempt_rates, fund_exempt_rates, load_prepaid_tax_data
from pp_terminal.domain.portfolio import Portfolio, resolve_security
from pp_terminal.domain.schemas import AccountType
from pp_terminal.data.pp_portfolio_builder import PpPortfolioBuilder
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import JsonOutputStrategy, iso_dates
from pp_terminal.domain.vap import calculate_vap, vap_period_snapshots, get_base_rate_for_year, add_account_balances, add_exempt_rates
from pp_terminal.utils.config import Config

log = logging.getLogger(__name__)
_MCP_NAME = "pp-mcp"
_MCP_INSTRUCTIONS = """Portfolio Performance analytics server for a single portfolio XML file.

Workflow:
1. Use query_securities or query_accounts to discover holdings, IDs, and balances.
2. Use the appropriate analysis tool (see tool selection guide below).

Tool selection guide:
- "Show my holdings" / "What securities do I have?" → query_securities
- "Show my accounts" / "What is my cash balance?" → query_accounts
- "How much have I deposited?" / "What are my net contributions?" → query_cash_flows
- "What taxonomies exist?" / "Show asset allocation categories" → portfolio://taxonomies resource
- "What if I sell everything?" / "Total tax on my portfolio?" → simulate_sell_all
- "I need X EUR after tax" / "Sell to get X net" / "Minimize taxes for X amount" → simulate_sell_target_net
- "Sell X EUR worth" / "Liquidate X of market value" / "Realize X gross" / "Withdraw grossPerYear from a plan" → simulate_sell_target_gross
- "What if I sell N shares of X?" → simulate_sell_shares
- "Show FIFO lots for X" / "Purchase history for X" → query_fifo_lots
- "Show historical prices for X" / "Price history of X" → query_security_prices
- "Calculate Vorabpauschale" / "VAP for year X" → simulate_vap

The sell/FIFO/price tools accept a 'security' parameter that can be either an ISIN (e.g. 'IE00B4L5Y983')
or an internal securityId UUID. Prefer ISIN when available.

All dates are ISO format strings (e.g. '2025-06-15'). All monetary amounts are in the security's
native currency. Tax rates are in percent (e.g. 26.375 for German Abgeltungssteuer + Soli).
"""

_SUMMARY_COLUMNS = ['securityName', 'account', 'currency', 'shares', 'salePrice', 'costBasis',
                    'fees', 'grossProceeds', 'capitalGain', 'deemedIncome',
                    'taxableGain', 'totalTax', 'taxRatio', 'netProceeds']


def _parse_date(date: str) -> datetime:
    return datetime.fromisoformat(date).replace(tzinfo=None)  # as written, the bookings have no time zone either


def _is_empty(value: Any) -> bool:
    if value is None or value is pd.NaT or value == '':
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return False


def _clean_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    records = df.apply(iso_dates).to_dict(orient='records')
    return [
        {k: v for k, v in record.items() if not _is_empty(v)}
        for record in records
    ]


def _report_input_errors[**P, R](reported_as: type[ToolError | ResourceError]) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """MCPServer hides the message of any exception other than ToolError/ResourceError from the client."""
    def decorator(handler: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(handler)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return handler(*args, **kwargs)
            except (InputError, ValueError) as error:
                raise reported_as(str(error)) from error
        return wrapper
    return decorator


def _checksum(file_path: Path) -> str:
    with file_path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def create_mcp_server(file_path: Path, config: Config, load: Callable[[], Portfolio] | None = None) -> MCPServer:  # pylint: disable=too-many-locals,too-many-statements
    load = load or functools.partial(PpPortfolioBuilder().construct, file_path)
    output = JsonOutputStrategy()  # plain (icon-free) validation messages for MCP records
    state: dict[str, Any] = {
        'checksum': _checksum(file_path),  # before loading, so a save meanwhile is loaded again
        'portfolio': load(),
    }

    mcp = MCPServer(_MCP_NAME, instructions=_MCP_INSTRUCTIONS)

    def _ensure_fresh_portfolio() -> Portfolio:
        current_checksum = _checksum(file_path)
        if current_checksum != state['checksum']:
            log.info("XML file changed, rebuilding portfolio")
            state['portfolio'] = load()
            state['checksum'] = current_checksum
        return cast(Portfolio, state['portfolio'])

    @mcp.resource("portfolio://accounts", mime_type="application/json")
    @_report_input_errors(ResourceError)
    def accounts_resource() -> str:
        """All portfolio accounts (deposit and securities) with their metadata."""
        portfolio = _ensure_fresh_portfolio()
        df = (pd.concat([portfolio.deposit_accounts, portfolio.securities_accounts])
              .reset_index()
              .pipe(clean_for_display, portfolio.account_attributes))
        return json.dumps(_clean_records(df))

    @mcp.resource("portfolio://securities", mime_type="application/json")
    @_report_input_errors(ResourceError)
    def securities_resource() -> str:
        """All portfolio securities with their metadata."""
        portfolio = _ensure_fresh_portfolio()
        df = (portfolio.securities.reset_index()
              .pipe(clean_for_display, portfolio.security_attributes))
        return json.dumps(_clean_records(df))

    @mcp.resource("portfolio://taxonomies", mime_type="application/json")
    @_report_input_errors(ResourceError)
    def taxonomies_resource() -> str:
        """All taxonomies with their categories, assignment counts, market value and allocation (share of the total value in the base currency, unconverted without an exchange rate) against the target
        allocation, and the exempt rate (Teilfreistellung) in percent of the categories of funds."""
        portfolio = _ensure_fresh_portfolio()
        fund_taxonomy = config.tax.fund_taxonomy
        exempt_rates = category_exempt_rates(portfolio, fund_taxonomy, config.tax.exemption_rates) if fund_taxonomy is not None else None
        df = prepare_taxonomies_df(portfolio, exempt_rates=exempt_rates)
        return json.dumps(_clean_records(df))

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_securities(
        date: str | None = None,
        include_inactive: bool = False,
        in_stock_only: bool = False,
    ) -> list[dict[str, Any]]:
        """List all securities with current holdings and key metrics.

        Each row is one security showing: securityId, name, ISIN, WKN, currency, shares held,
        latestPrice (per share), costBasis, oldestPurchaseDate (purchase or
        inbound delivery of the oldest shares still held, FIFO),
        vap (Vorabpauschale), Messages (validation warnings),
        and taxonomy columns (e.g. Asset Allocation, Regions) when assigned.
        Use securityId or ISIN from results to identify securities in other tools.

        Args:
            date: Valuation date as ISO string (defaults to today)
            include_inactive: If true, also list retired securities, which are hidden by default
            in_stock_only: If true, only show securities with shares > 0
        """
        portfolio = _ensure_fresh_portfolio()
        by_date = _parse_date(date) if date else datetime.now()
        df = prepare_securities_df(portfolio, config, output, by_date, include_inactive, in_stock_only)
        return _clean_records(df)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_security_prices(
        security: str,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """List the historical prices of a security from oldest to newest.

        Each row shows: date, price (in the currency of the security) and currency (if set).

        Args:
            security: ISIN (e.g. 'IE00B4L5Y983'), WKN, or securityId UUID (required)
            from_date: Inclusive start date as ISO string, e.g. '2024-01-01' (defaults to earliest available)
            to_date: Inclusive end date as ISO string, e.g. '2025-12-31' (defaults to latest available)
            limit: Number of the most recent prices to return (defaults to all since from_date, or to 250 without a from_date)
        """
        portfolio = _ensure_fresh_portfolio()
        security_id = resolve_security(portfolio, security)
        parsed_from = _parse_date(from_date) if from_date else None
        parsed_to = _parse_date(to_date) if to_date else None
        if limit is None and parsed_from is None:
            limit = 250  # about one trading year
        df = prepare_prices_df(portfolio, security_id, parsed_from, parsed_to, limit)
        return _clean_records(df)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_accounts(
        date: str | None = None,
        account_type: Literal['DEPOSIT', 'SECURITIES'] | None = None,
        include_inactive: bool = False,
        with_balance_only: bool = False,
    ) -> list[dict[str, Any]]:
        """List all accounts with balances and validation warnings.

        Each row is one account showing: accountId, name, type (account or portfolio),
        balance per currency, and Messages (validation warnings).

        Args:
            date: Valuation date as ISO string (defaults to today)
            account_type: Filter by type: 'DEPOSIT' (= cash) or 'SECURITIES' (= portfolio)
            include_inactive: If true, also list retired accounts, which are hidden by default
            with_balance_only: If true, only show accounts with a non-zero balance (overdrawn ones included)
        """
        portfolio = _ensure_fresh_portfolio()
        by_date = _parse_date(date) if date else datetime.now()
        parsed_type = AccountType[account_type] if account_type else None
        df = prepare_accounts_df(portfolio, config, output, by_date, parsed_type, include_inactive, with_balance_only)
        return _clean_records(df.reset_index())

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_cash_flows(
        date: str | None = None,
        account_id: str | None = None,
        include_transfers: bool = False,
    ) -> list[dict[str, Any]]:
        """Calculate cumulative deposits, withdrawals, and net contributions.

        Each row is one currency showing: currency, totalDeposits, totalWithdrawals,
        netContributions (totalDeposits - totalWithdrawals), and transactionCount.
        Results are grouped by currency because amounts in different currencies
        must not be added together. Deposits and withdrawals include all
        transactions from the beginning of the file through the requested date.
        Internal transfers are excluded by default.

        totalWithdrawals is reported as a positive number, so netContributions is
        negative once withdrawals exceed deposits. transactionCount counts deposits
        and withdrawals together, not deposits alone.

        Only cash movements on deposit accounts are counted. Securities delivered
        into or out of the portfolio in kind (DELIVERY_INBOUND / DELIVERY_OUTBOUND,
        e.g. a transfer from another broker) never touch a deposit account and are
        therefore not part of netContributions.

        Args:
            date: Include transactions through this ISO date (defaults to today).
            account_id: Restrict the result to one deposit account, given as its
                accountId or its name. Raises an error if it matches no account.
            include_transfers: Include TRANSFER_IN and TRANSFER_OUT transactions,
                i.e. cash moved between two of your own deposit accounts. These
                net to zero across the whole portfolio, so enable this only
                together with account_id.
        """
        portfolio = _ensure_fresh_portfolio()
        by_date = _parse_date(date) if date else datetime.now()
        resolved_account_id = resolve_deposit_account(portfolio, account_id) if account_id else None
        df = prepare_cash_flows_df(portfolio, by_date, resolved_account_id, include_transfers)
        return _clean_records(df)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def simulate_vap(
        year: int | None = None,
        tax_rate: float | None = None,
    ) -> list[dict[str, Any]]:
        """Calculate German preliminary lump-sum tax (Vorabpauschale/VAP) per security for a given year (section 18 InvStG).

        Each row is one security showing: securityId, name, WKN, currency, exemptRate (Teilfreistellung in
        percent) and one column per securities account with the VAP amount in the currency of the security. The 'Related
        Account Balance' row shows the year-end balance of the linked deposit account (repeated if several securities
        accounts share it) in the currency of that account, even if the row says the base currency. Do not add up or compare
        amounts in different currencies. The Sparerpauschbetrag is not applied, so the amounts are an upper bound.

        Args:
            year: Tax year (defaults to last year)
            tax_rate: Personal tax rate in percent (defaults to config or 26.375%)
        """
        portfolio = _ensure_fresh_portfolio()
        effective_year = year if year is not None else datetime.now().year - 1

        base_rate_pct = get_base_rate_for_year(effective_year)
        tax_rate_pct = tax_rate if tax_rate is not None else config.tax.rate

        snapshot_begin, snapshot_end = vap_period_snapshots(portfolio, effective_year)

        exempt_rates = fund_exempt_rates(portfolio, config.tax.fund_taxonomy, config.tax.exemption_rates)
        result = calculate_vap(snapshot_begin, snapshot_end, base_rate_pct, tax_rate_pct, exempt_rates)

        if result.empty:
            return []

        result = add_account_balances(add_exempt_rates(result, exempt_rates), portfolio, snapshot_end)
        return _clean_records(result)

    def _sell_defaults(date: str | None, tax_rate: float | None) -> tuple[datetime, float]:
        sell_date = _parse_date(date) if date else datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        effective_tax_rate = tax_rate if tax_rate is not None else config.tax.rate
        return sell_date, effective_tax_rate

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_fifo_lots(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        security: str | None = None,
        account_id: str | None = None,
        date: str | None = None,
        tax_rate: float | None = None,
        price: float | None = None,
    ) -> list[dict[str, Any]]:
        """List all FIFO purchase lots with projected tax on hypothetical sale.

        Each row is one purchase lot (FIFO order) showing: securityName, isin, account, purchase date, shares,
        currency, purchasePrice, costBasis, fees, salePrice, grossProceeds, capitalGain,
        deemedIncome (Vorabpauschale), exemptRate (Teilfreistellung in percent), taxableGain, totalTax,
        taxRatio (totalTax / grossProceeds), netProceeds, accountId, securityId.

        Args:
            security: ISIN (e.g. 'IE00B4L5Y983') or securityId UUID to filter (defaults to all)
            account_id: Filter to a single securities account (defaults to all accounts)
            date: Valuation date as ISO string, e.g. '2025-06-15' (defaults to today)
            tax_rate: Personal tax rate in percent (defaults to config or 26.375%)
            price: Override sale price per share (only meaningful with security, defaults to latest price)
        """
        portfolio = _ensure_fresh_portfolio()
        sell_date, effective_tax_rate = _sell_defaults(date, tax_rate)
        tax_csv_data = load_prepaid_tax_data(config.tax.files, portfolio)
        security_id = resolve_security(portfolio, security) if security else None

        result = prepare_share_sell_df(
            portfolio, config, sell_date, effective_tax_rate,
            security_id, account_id, price=price, tax_csv_data=tax_csv_data
        )
        return _clean_records(result)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def simulate_sell_all(
        date: str | None = None,
        tax_rate: float | None = None,
    ) -> list[dict[str, Any]]:
        """Simulate selling all shares and return a per-security summary with totals.

        Use this to answer questions like 'what if I sell everything?' or 'how much tax on my portfolio?'.
        Each row is one security per account showing: securityName, account, currency, shares, salePrice,
        costBasis, fees, grossProceeds, capitalGain, deemedIncome (Vorabpauschale), taxableGain, totalTax,
        taxRatio (totalTax / grossProceeds), netProceeds. For individual FIFO lot detail, use query_fifo_lots instead.
        To target a specific net amount (e.g. 'I need 1000 EUR after tax'), use simulate_sell_target_net instead.

        Args:
            date: Sale date as ISO string, e.g. '2025-06-15' (defaults to today)
            tax_rate: Personal tax rate in percent (defaults to config or 26.375%)
        """
        portfolio = _ensure_fresh_portfolio()
        sell_date, effective_tax_rate = _sell_defaults(date, tax_rate)
        tax_csv_data = load_prepaid_tax_data(config.tax.files, portfolio)

        lots = prepare_share_sell_df(
            portfolio, config, sell_date, effective_tax_rate,
            None, None, tax_csv_data=tax_csv_data
        )
        if lots.empty:
            return []

        return _clean_records(summarize_sell_plan(lots)[_SUMMARY_COLUMNS])

    @mcp.tool()
    @_report_input_errors(ToolError)
    def simulate_sell_shares(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        security: str,
        shares: float | None = None,
        account_id: str | None = None,
        date: str | None = None,
        tax_rate: float | None = None,
        price: float | None = None,
    ) -> list[dict[str, Any]]:
        """Simulate selling shares of a specific security using FIFO order.

        Returns the FIFO purchase lots consumed by the sale. Each row is one lot showing:
        securityName, purchase date, shares sold from that lot, currency, purchasePrice,
        costBasis, fees, salePrice, grossProceeds, capitalGain, deemedIncome (Vorabpauschale), exemptRate,
        taxableGain, totalTax, taxRatio (totalTax / grossProceeds), netProceeds, accountId, securityId.
        To find the optimal shares to sell for a target net amount, use simulate_sell_target_net instead.

        Args:
            security: ISIN (e.g. 'IE00B4L5Y983') or securityId UUID (required)
            shares: Number of shares to sell
            account_id: Securities account ID (defaults to all accounts holding this security)
            date: Sale date as ISO string, e.g. '2025-06-15' (defaults to today)
            tax_rate: Personal tax rate in percent (defaults to config or 26.375%)
            price: Sale price per share (defaults to latest known price)
        """
        portfolio = _ensure_fresh_portfolio()
        sell_date, effective_tax_rate = _sell_defaults(date, tax_rate)
        tax_csv_data = load_prepaid_tax_data(config.tax.files, portfolio)
        security_id = resolve_security(portfolio, security)

        result = prepare_share_sell_df(
            portfolio, config, sell_date, effective_tax_rate,
            security_id, account_id, shares=shares, price=price, tax_csv_data=tax_csv_data
        )
        return _clean_records(result)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def simulate_sell_target_net(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        target_net: float,
        security: str | None = None,
        account_id: str | None = None,
        date: str | None = None,
        tax_rate: float | None = None,
        taxonomy: str | None = None,
        min_amount: float | None = None,
    ) -> list[dict[str, Any]]:
        """Find the shares to sell to achieve a target net proceeds amount with minimal taxes.

        Use this to answer questions like 'I need 1000 EUR after tax, what should I sell?',
        'which securities to sell to get 5000 EUR with minimal taxes?', or
        'how to realize X EUR net from my portfolio?'.
        Selects lots across securities/accounts to minimize total tax while reaching the target.
        Pass a taxonomy to instead preserve the current asset allocation while reaching the target:
        each asset class of that Portfolio Performance taxonomy keeps its weight and the sale
        consolidates within a class onto the most tax-efficient securities (so redundant holdings of
        the same class need not all be sold). Answers 'get X EUR net without changing my allocation'.
        With a taxonomy, pass min_amount to skip asset classes whose gross sale would fall below it
        (avoids dust trades); the total may then miss the target, so compare the summed proceeds.
        Uses latest known prices. Each row is one FIFO lot showing: securityName, isin, purchase date,
        shares to sell, currency, purchasePrice, costBasis, fees, salePrice, grossProceeds,
        capitalGain, deemedIncome (Vorabpauschale), exemptRate (Teilfreistellung in percent), taxableGain, totalTax,
        taxRatio (totalTax / grossProceeds), netProceeds, accountId, securityId.
        With a taxonomy each row also carries assetClass and classShare (the class's share of total gross proceeds).

        Args:
            target_net: Target net proceeds to realize (required)
            security: ISIN (e.g. 'IE00B4L5Y983') or securityId UUID to restrict to (defaults to all)
            account_id: Restrict to a single securities account (defaults to all accounts)
            date: Sale date as ISO string, e.g. '2025-06-15' (defaults to today)
            tax_rate: Personal tax rate in percent (defaults to config or 26.375%)
            taxonomy: Preserve the current asset allocation using this taxonomy's classes (defaults to pure tax minimization)
            min_amount: Minimum gross size per sell order; asset classes too small for one stay unsold (requires taxonomy)
        """
        portfolio = _ensure_fresh_portfolio()
        sell_date, effective_tax_rate = _sell_defaults(date, tax_rate)
        tax_csv_data = load_prepaid_tax_data(config.tax.files, portfolio)
        security_id = resolve_security(portfolio, security) if security else None

        result = prepare_share_sell_df(
            portfolio, config, sell_date, effective_tax_rate,
            security_id, account_id, target_net=target_net,
            taxonomy=taxonomy, min_amount=min_amount, tax_csv_data=tax_csv_data
        )
        return _clean_records(result)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def simulate_sell_target_gross(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        target_gross: float,
        security: str | None = None,
        account_id: str | None = None,
        date: str | None = None,
        tax_rate: float | None = None,
        taxonomy: str | None = None,
        min_amount: float | None = None,
    ) -> list[dict[str, Any]]:
        """Find the shares to sell to realize a target gross proceeds amount, drawing the least-taxed lots first.

        Use this to answer questions like 'sell 5000 EUR worth of my portfolio', 'liquidate 10000 EUR of market
        value', or to execute an amortization/annuity withdrawal plan (the grossPerYear from simulate_pmt): it
        realizes exactly that gross while keeping the tax bill minimal. Gross proceeds are shares * price before
        tax; net proceeds are what reaches your account after tax (use simulate_sell_target_net to fix the net).
        Pass a taxonomy to instead preserve the current asset allocation while realizing the target: each asset
        class of that Portfolio Performance taxonomy sheds the same fraction of its market value (drawing the most
        tax-efficient securities within each class first). With a taxonomy, pass min_amount to skip asset classes
        whose gross sale would fall below it (avoids dust trades); the total may then miss the target, so compare
        the summed proceeds.
        Uses latest known prices. Each row is one FIFO lot showing: securityName, isin, purchase date,
        shares to sell, currency, purchasePrice, costBasis, fees, salePrice, grossProceeds,
        capitalGain, deemedIncome (Vorabpauschale), exemptRate (Teilfreistellung in percent), taxableGain, totalTax,
        taxRatio (totalTax / grossProceeds), netProceeds, accountId, securityId.
        With a taxonomy each row also carries assetClass and classShare (the class's share of total gross proceeds).

        Args:
            target_gross: Target gross proceeds to realize, before tax (required)
            security: ISIN (e.g. 'IE00B4L5Y983') or securityId UUID to restrict to (defaults to all)
            account_id: Restrict to a single securities account (defaults to all accounts)
            date: Sale date as ISO string, e.g. '2025-06-15' (defaults to today)
            tax_rate: Personal tax rate in percent (defaults to config or 26.375%)
            taxonomy: Preserve the current asset allocation using this taxonomy's classes (defaults to pure tax minimization)
            min_amount: Minimum gross size per sell order; asset classes too small for one stay unsold (requires taxonomy)
        """
        portfolio = _ensure_fresh_portfolio()
        sell_date, effective_tax_rate = _sell_defaults(date, tax_rate)
        tax_csv_data = load_prepaid_tax_data(config.tax.files, portfolio)
        security_id = resolve_security(portfolio, security) if security else None

        result = prepare_share_sell_df(
            portfolio, config, sell_date, effective_tax_rate,
            security_id, account_id, target_gross=target_gross,
            taxonomy=taxonomy, min_amount=min_amount, tax_csv_data=tax_csv_data
        )
        return _clean_records(result)

    return mcp
