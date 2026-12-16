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

import ctypes
import functools
import gc
import json
import logging
import math
import sys
from collections.abc import Callable
from datetime import date as calendar_date, datetime
from pathlib import Path
from typing import Any, Literal, ParamSpec, TypeVar, cast

import pandas as pd
import typer
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError

from pp_terminal.commands.metadata import command_metadata
from pp_terminal.commands.simulate_share_sell import prepare_share_sell_df, summarize_sell_plan
from pp_terminal.commands.view_accounts import prepare_accounts_df
from pp_terminal.commands.view_cash_flows import prepare_cash_flows_df, resolve_deposit_account
from pp_terminal.commands.view_prices import (
    build_price_index,
    resolve_security,
    security_currency,
    slice_prices_df,
)
from pp_terminal.commands.view_securities import prepare_securities_df
from pp_terminal.commands.view_taxonomies import prepare_taxonomies_df
from pp_terminal.data.filters import clean_for_display, pivot_taxonomy_columns
from pp_terminal.data.tax import load_prepaid_tax_data
from pp_terminal.domain.cost_basis import calculate_remaining_lots
from pp_terminal.domain.portfolio import Portfolio
from pp_terminal.domain.schemas import AccountType, TransactionType
from pp_terminal.data.pp_portfolio_builder import CachedPpPortfolioBuilder
from pp_terminal.exceptions import InputError
from pp_terminal.output.strategy import JsonOutputStrategy, iso_dates
from pp_terminal.utils.cache import checksum
from pp_terminal.domain.portfolio_snapshot import PortfolioSnapshot
from pp_terminal.domain.vap import calculate_vap, get_base_rate_for_year, add_account_balances
from pp_terminal.utils.config import Config

log = logging.getLogger(__name__)
_MCP_NAME = "pp-mcp"
_MCP_INSTRUCTIONS = """Portfolio Performance analytics server for a single portfolio XML file.

Workflow:
1. Use query_securities or query_accounts to discover holdings, IDs, and balances.
2. Use the appropriate analysis tool (see tool selection guide below).

Tool selection guide:
- "Show my holdings" / "What securities do I have?" → query_securities
- "Show my holdings per account quickly" → query_holdings
- "Show my accounts" / "What is my cash balance?" → query_accounts
- "Which dividends, fees or taxes were booked?" → query_account_transactions
- "How much have I deposited?" / "What are my net contributions?" → query_cash_flows
- "Which securities are configured as benchmarks?" → query_benchmarks
- "What taxonomies exist?" / "Show asset allocation categories" → portfolio://taxonomies resource
- "What if I sell everything?" / "Total tax on my portfolio?" → simulate_sell_all
- "I need X EUR after tax" / "Sell to get X net" / "Minimize taxes for X amount" → simulate_sell_target_net
- "Sell X EUR worth" / "Liquidate X of market value" / "Realize X gross" / "Withdraw grossPerYear from a plan" → simulate_sell_target_gross
- "What if I sell N shares of X?" → simulate_sell_shares
- "Show FIFO lots for X" / "Purchase history for X" → query_fifo_lots
- "Show historical prices for X" / "Price history of X" → query_security_prices (or query_securities_prices for multiple securities)
- "Calculate Vorabpauschale" / "VAP for year X" → simulate_vap

The sell/FIFO tools accept a 'security' parameter that can be either an ISIN (e.g. 'IE00B4L5Y983')
or an internal securityId UUID. Prefer ISIN when available.

All dates are ISO format strings (e.g. '2025-06-15'). Account transactions use the booked account
currency. Portfolio ledger amounts use the original booking currency. Other monetary amounts are in the security's native currency. Tax rates are in percent (e.g. 26.375 for German Abgeltungssteuer + Soli).
"""

_DEFAULT_PRICE_LIMIT = 250
_SUMMARY_COLUMNS = ['securityName', 'account', 'currency', 'shares', 'salePrice', 'costBasis',
                    'fees', 'grossProceeds', 'capitalGain', 'deemedIncome',
                    'taxableGain', 'totalTax', 'taxRatio', 'netProceeds']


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

_P = ParamSpec('_P')
_R = TypeVar('_R')


def _report_input_errors(reported_as: type[ToolError | ResourceError]) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """MCPServer hides the message of any exception other than ToolError/ResourceError from the client."""
    def decorator(handler: Callable[_P, _R]) -> Callable[_P, _R]:
        @functools.wraps(handler)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            try:
                return handler(*args, **kwargs)
            except (InputError, ValueError) as error:
                raise reported_as(str(error)) from error
        return wrapper
    return decorator


def prepare_holdings_df(
    portfolio: Portfolio,
    include_inactive: bool = False,
    in_stock_only: bool = False,
) -> pd.DataFrame:
    snapshot = PortfolioSnapshot(portfolio)
    securities = portfolio.securities.reset_index()
    if not include_inactive and 'isRetired' in securities.columns:
        securities = securities[~securities['isRetired']]

    accounts = portfolio.securities_accounts.reset_index()
    if not include_inactive and 'isRetired' in accounts.columns:
        accounts = accounts[~accounts['isRetired']]

    account_names = accounts.set_index('accountId')['name'].rename('accountName')
    prices_df = snapshot.prices
    if not prices_df.empty:
        latest = prices_df.groupby('securityId').head(1).reset_index('date')[['date', 'price']].rename(columns={'price': 'latestPrice', 'date': 'latestDate'})
        latest['latestDate'] = latest['latestDate'].dt.strftime('%Y-%m-%d')
    else:
        latest = pd.DataFrame(columns=['latestDate', 'latestPrice'], index=pd.Index([], name='securityId'))

    shares = snapshot.shares
    if not shares.empty:
        holdings = shares.reset_index().rename(columns={'currency': 'holdingCurrency'})
        if not include_inactive:
            holdings = holdings[holdings['accountId'].isin(accounts['accountId'])]
        holdings['accountName'] = holdings['accountId'].map(account_names)
        holdings = holdings.merge(securities, on='securityId', how='inner')
    else:
        holdings = pd.DataFrame(columns=['accountId', 'securityId', 'holdingCurrency', 'shares', 'accountName', *securities.columns.difference(['securityId'])])

    if not in_stock_only:
        held_ids = set(holdings['securityId']) if not holdings.empty else set()
        zero_secs = securities[~securities['securityId'].isin(held_ids)].copy()
        if not zero_secs.empty:
            zero_secs['shares'] = 0.0
            zero_secs['accountId'] = None
            zero_secs['accountName'] = None
            zero_secs['holdingCurrency'] = zero_secs['currency']
            holdings = pd.concat([holdings, zero_secs], ignore_index=True) if not holdings.empty else zero_secs

    if holdings.empty:
        return pd.DataFrame(columns=['accountId', 'accountName', 'securityId', 'name', 'isin', 'wkn', 'currency', 'shares', 'latestPrice', 'latestDate'])

    holdings = holdings.merge(latest, on='securityId', how='left')
    if not holdings.empty and not snapshot.securities_account_transactions.empty:
        lots_df = calculate_remaining_lots(snapshot.securities_account_transactions)
        if not lots_df.empty:
            fifo_summary = lots_df.reset_index().groupby(['accountId', 'securityId']).agg(
                costBasis=('costBasis', 'sum'),
                oldestPurchaseDate=('date', 'min'),
            ).reset_index()
            fifo_summary['oldestPurchaseDate'] = fifo_summary['oldestPurchaseDate'].dt.strftime('%Y-%m-%d')
            holdings = holdings.merge(fifo_summary, on=['accountId', 'securityId'], how='left')
    holdings['currency'] = holdings['holdingCurrency'].fillna(holdings['currency'])
    holdings = holdings.drop(columns=['holdingCurrency'])
    holdings = holdings.pipe(pivot_taxonomy_columns, portfolio.taxonomy_assignments, 'securityId', 'security')
    return holdings.pipe(clean_for_display, portfolio.security_attributes)


_BUY_TYPES = {TransactionType.BUY.name, TransactionType.DELIVERY_INBOUND.name, TransactionType.TRANSFER_IN.name}
_SELL_TYPES = {TransactionType.SELL.name, TransactionType.DELIVERY_OUTBOUND.name, TransactionType.TRANSFER_OUT.name}


def _build_transactions_index(portfolio: Portfolio) -> dict[str, list[dict[str, Any]]]:
    txns = portfolio.securities_account_transactions
    if txns.empty:
        return {}
    account_names = portfolio.securities_accounts['name'].to_dict() if not portfolio.securities_accounts.empty else {}
    reset = txns.reset_index().sort_values('date')
    index: dict[str, list[dict[str, Any]]] = {}
    for row in reset.to_dict(orient='records'):
        txn_type = str(row.get('type') or '')
        if txn_type in _BUY_TYPES:
            side = 'buy'
        elif txn_type in _SELL_TYPES:
            side = 'sell'
        else:
            continue
        sec_id = row.get('securityId')
        if not sec_id or pd.isna(sec_id):
            continue
        shares = float(row.get('shares') or 0.0)
        if shares <= 0:
            continue
        amount = abs(float(row.get('amount') or 0.0))
        entry: dict[str, Any] = {
            'date': pd.Timestamp(row['date']).strftime('%Y-%m-%d'),
            'side': side,
            'type': txn_type,
            'shares': round(shares, 8),
            'price': round(amount / shares, 6),
        }
        acc_name = account_names.get(str(row.get('accountId') or ''))
        if acc_name:
            entry['account'] = str(acc_name)
        index.setdefault(str(sec_id), []).append(entry)
    return index


def _release_load_memory() -> None:
    """Collect parser cycles and ask the allocator to return unused pages after a load."""
    gc.collect()
    if sys.platform != 'linux':
        return
    try:
        # Use the running process's allocator. Linux builds using e.g. musl may lack this symbol.
        trim = ctypes.CDLL(None).malloc_trim
    except (AttributeError, OSError):
        return
    trim(ctypes.c_size_t(0))


def create_mcp_server(file_path: Path, config: Config) -> MCPServer:  # pylint: disable=too-many-locals,too-many-statements
    builder = CachedPpPortfolioBuilder()
    output = JsonOutputStrategy()  # plain (icon-free) validation messages for MCP records
    state: dict[str, Any] = {
        'portfolio': builder.construct(file_path),
        'checksum': checksum(file_path),
        'prices_index': None,
        'transactions_index': None,
    }

    _release_load_memory()
    mcp = MCPServer(_MCP_NAME, instructions=_MCP_INSTRUCTIONS)

    def _ensure_fresh_portfolio() -> Portfolio:
        current_checksum = checksum(file_path)
        if current_checksum != state['checksum']:
            log.info("XML file changed, rebuilding portfolio")
            state['portfolio'] = builder.construct(file_path)
            state['checksum'] = current_checksum
            state['prices_index'] = None
            state['transactions_index'] = None
            _release_load_memory()
        return cast(Portfolio, state['portfolio'])

    def _get_price_index(portfolio: Portfolio) -> dict[str, pd.DataFrame]:
        if state['prices_index'] is None:
            state['prices_index'] = build_price_index(portfolio)
        return cast(dict[str, pd.DataFrame], state['prices_index'])

    def _get_transactions_index(portfolio: Portfolio) -> dict[str, list[dict[str, Any]]]:
        if state['transactions_index'] is None:
            state['transactions_index'] = _build_transactions_index(portfolio)
        return cast(dict[str, list[dict[str, Any]]], state['transactions_index'])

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
        """All taxonomies with their categories, assignment counts, market value and allocation (share of the total value, unconverted currencies) against the target allocation."""
        portfolio = _ensure_fresh_portfolio()
        df = prepare_taxonomies_df(portfolio)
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
        latestPrice (per share), costBasis, vap (Vorabpauschale), Messages (validation warnings),
        and taxonomy columns (e.g. Asset Allocation, Regions) when assigned.
        Use securityId or ISIN from results to identify securities in other tools.

        Args:
            date: Valuation date as ISO string (defaults to today)
            include_inactive: If true, also list retired securities, which are hidden by default
            in_stock_only: If true, only show securities with shares > 0
        """
        portfolio = _ensure_fresh_portfolio()
        by_date = datetime.fromisoformat(date) if date else datetime.now()
        df = prepare_securities_df(portfolio, config, output, by_date, include_inactive, in_stock_only)
        return _clean_records(df)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_holdings(
        include_inactive: bool = False,
        in_stock_only: bool = False,
    ) -> list[dict[str, Any]]:
        """List current holdings per securities account and latest price without slow tax/cost-basis loops.

        Each row represents one security in one securities account (or a zero-share watchlist security
        when in_stock_only is false), including accountId, accountName, securityId, name, isin, wkn,
        currency, shares, latestPrice, latestDate, and assigned taxonomy columns.

        Args:
            include_inactive: If true, also include retired securities and accounts
            in_stock_only: If true, only return holdings with shares > 0
        """
        portfolio = _ensure_fresh_portfolio()
        df = prepare_holdings_df(portfolio, include_inactive, in_stock_only)
        return _clean_records(df)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_benchmarks() -> list[dict[str, Any]]:
        """List distinct security benchmarks from saved Portfolio Performance charts.

        Each result contains securityId and resolved. Resolved entries include name and
        currency when present. Use their IDs with query_securities_prices. Built-in
        non-security series and ordinary holdings are excluded.
        """
        portfolio = _ensure_fresh_portfolio()
        identifiers = portfolio.benchmark_security_ids
        if not identifiers:
            return []
        securities = portfolio.securities[['name', 'currency']]
        benchmarks = securities.reindex(pd.Index(identifiers, name='securityId'))
        benchmarks['resolved'] = benchmarks.index.isin(securities.index)
        return _clean_records(benchmarks.reset_index())

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_security_prices(
        security: str,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int | None = _DEFAULT_PRICE_LIMIT,
    ) -> list[dict[str, Any]]:
        """List historical prices for a security in chronological order.

        Returns up to `limit` most recent entries, still ordered chronologically (oldest to newest).
        Defaults to 250 entries (approx. one trading year) to keep responses concise; pass `null` to
        return all matching prices. Each row shows: date (ISO string 'YYYY-MM-DD'), price (in the
        security's native currency), and currency (when set on the security).
        Use query_securities first to discover ISINs or securityId UUIDs.

        Args:
            security: ISIN (e.g. 'IE00B4L5Y983'), WKN, or securityId UUID (required)
            from_date: Inclusive start date as ISO string, e.g. '2024-01-01' (defaults to earliest available)
            to_date: Inclusive end date as ISO string, e.g. '2025-12-31' (defaults to latest available)
            limit: Maximum number of most recent entries to return in chronological order (defaults to 250; pass null for all)
        """
        portfolio = _ensure_fresh_portfolio()
        security_id = resolve_security(portfolio, security)
        parsed_from = datetime.fromisoformat(from_date) if from_date else None
        parsed_to = datetime.fromisoformat(to_date) if to_date else None
        df = slice_prices_df(
            _get_price_index(portfolio).get(security_id),
            security_currency(portfolio, security_id),
            parsed_from,
            parsed_to,
            limit,
        )
        return _clean_records(df)

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_securities_prices(
        securities: list[str] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int | None = _DEFAULT_PRICE_LIMIT,
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch-fetch historical prices for multiple securities in one call.

        Args:
            securities: List of securityId UUIDs, ISINs, or WKNs (defaults to all securities)
            from_date: Inclusive start date as ISO string, e.g. '2024-01-01' (defaults to earliest available)
            to_date: Inclusive end date as ISO string, e.g. '2025-12-31' (defaults to latest available)
            limit: Maximum number of most recent entries per security in chronological order (defaults to 250; pass null for all)
        """
        portfolio = _ensure_fresh_portfolio()
        parsed_from = datetime.fromisoformat(from_date) if from_date else None
        parsed_to = datetime.fromisoformat(to_date) if to_date else None
        price_index = _get_price_index(portfolio)
        targets = (
            [(item, resolve_security(portfolio, item)) for item in securities]
            if securities is not None
            else [(str(sid), str(sid)) for sid in portfolio.securities.index]
        )
        return {
            key: _clean_records(slice_prices_df(
                price_index.get(sid),
                security_currency(portfolio, sid),
                parsed_from,
                parsed_to,
                limit,
            ))
            for key, sid in targets
        }

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_securities_transactions(
        securities: list[str] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch-fetch chronological buy and sell transactions for multiple securities in one call.

        Args:
            securities: List of securityId UUIDs, ISINs, or WKNs (defaults to all securities)
        """
        portfolio = _ensure_fresh_portfolio()
        tx_index = _get_transactions_index(portfolio)
        targets = (
            [(item, resolve_security(portfolio, item)) for item in securities]
            if securities is not None
            else [(str(sid), str(sid)) for sid in portfolio.securities.index]
        )
        return {key: tx_index.get(sid, []) for key, sid in targets}

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_portfolio_ledger() -> dict[str, Any]:
        """Get the securities side of the ledger, including closed positions and transfers.

        Join transactions to query_account_transactions via linkedTransactionId where present.
        bookedAmount is the absolute amount in bookedCurrency before any conversion or
        adjustment by this tool. Use type for direction. Fees and taxes are informational.
        The accounts and securities tables resolve IDs, including reference deposit accounts.
        Request price histories separately with query_securities_prices.
        """
        portfolio = _ensure_fresh_portfolio()
        rows = portfolio.securities_account_transactions.reset_index()
        fields = ['uuid', 'date', 'accountId', 'securityId', 'type', 'shares', 'bookedAmount',
                  'bookedCurrency', 'fees', 'taxes', 'linkedTransactionId']
        entries = rows[fields].sort_values(['date', 'uuid']).rename(columns={'uuid': 'transactionId'})
        entries['bookedAmount'] = entries['bookedAmount'].abs()
        accounts = portfolio.securities_accounts.reset_index()
        securities = portfolio.securities.reset_index()
        return {
            'baseCurrency': portfolio.base_currency,
            'accounts': _clean_records(accounts[['accountId', 'name', 'referenceAccount']]),
            'securities': _clean_records(securities[['securityId', 'name', 'currency', 'isin', 'wkn', 'tickerSymbol']]),
            'transactions': _clean_records(entries),
        }

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_accounts(
        date: str | None = None,
        account_type: Literal['DEPOSIT', 'SECURITIES'] | None = None,
        include_inactive: bool = False,
    ) -> list[dict[str, Any]]:
        """List all accounts with balances and validation warnings.

        Each row is one account showing: accountId, name, type (account or portfolio),
        balance per currency, and Messages (validation warnings).

        Args:
            date: Valuation date as ISO string (defaults to today)
            account_type: Filter by type: 'DEPOSIT' (= cash) or 'SECURITIES' (= portfolio)
            include_inactive: If true, also list retired accounts, which are hidden by default
        """
        portfolio = _ensure_fresh_portfolio()
        by_date = datetime.fromisoformat(date) if date else datetime.now()
        parsed_type = AccountType[account_type] if account_type else None
        df = prepare_accounts_df(portfolio, config, output, by_date, parsed_type, include_inactive)
        return _clean_records(df.reset_index())

    @mcp.tool()
    @_report_input_errors(ToolError)
    def query_account_transactions(
        account_id: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[dict[str, Any]]:
        """List dated cash bookings across deposit accounts, including dividends, fees and taxes.

        Each row has transactionId, date, accountId, type, signed amount and currency.
        Credits are positive and debits negative in the booked account currency.
        securityId and linkedTransactionId are included when present. Internal transfers
        have separate TRANSFER_OUT and TRANSFER_IN entries. Do not count them as contributions.

        Args:
            account_id: Deposit account UUID or unique name. Omit for all deposit accounts.
            from_date: First calendar day to include (YYYY-MM-DD).
            to_date: Last calendar day to include (YYYY-MM-DD).
        """
        start = calendar_date.fromisoformat(from_date) if from_date is not None else None
        end = calendar_date.fromisoformat(to_date) if to_date is not None else None
        if start and end and start > end:
            raise ValueError("from_date must not be later than to_date")

        portfolio = _ensure_fresh_portfolio()
        rows = portfolio.deposit_account_transactions.reset_index()
        if account_id is not None:
            rows = rows[rows['accountId'] == resolve_deposit_account(portfolio, account_id)]
        if start:
            rows = rows[rows['date'].dt.date >= start]
        if end:
            rows = rows[rows['date'].dt.date <= end]

        fields = ['uuid', 'date', 'accountId', 'type', 'bookedAmount', 'bookedCurrency', 'securityId', 'linkedTransactionId']
        records = rows[fields].sort_values(['date', 'uuid']).rename(columns={
            'uuid': 'transactionId', 'bookedAmount': 'amount', 'bookedCurrency': 'currency',
        })
        return _clean_records(records)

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
        by_date = datetime.fromisoformat(date) if date else datetime.now()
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

        Each row is one security showing: securityId, name, WKN, currency, and one column per
        securities account with the VAP amount. A 'Related Account Balance' row shows whether
        the linked deposit account has sufficient funds to cover the tax.

        Args:
            year: Tax year (defaults to last year)
            tax_rate: Personal tax rate in percent (defaults to config or 26.375%)
        """
        portfolio = _ensure_fresh_portfolio()
        effective_year = year if year is not None else datetime.now().year - 1

        base_rate_pct = get_base_rate_for_year(effective_year)
        tax_rate_pct = tax_rate if tax_rate is not None else config.tax.rate

        snapshot_begin = PortfolioSnapshot(portfolio, datetime(effective_year, 1, 2))
        snapshot_end = PortfolioSnapshot(portfolio, datetime(effective_year, 12, 31))

        result = calculate_vap(
            snapshot_begin, snapshot_end,
            base_rate_pct, tax_rate_pct, exempt_rate_percent=config.tax.exemption_rate, exempt_rate_attr_uuid=config.tax.exemption_rate_attribute
        )

        if result.empty:
            return []

        result = add_account_balances(result, portfolio, snapshot_end)
        return _clean_records(result)

    def _sell_defaults(date: str | None, tax_rate: float | None) -> tuple[datetime, float]:
        sell_date = datetime.fromisoformat(date) if date else datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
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
        return _clean_records(result) if not result.empty else []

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
        return _clean_records(result) if not result.empty else []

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
        (avoids dust trades); the remaining classes still reach the full target.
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
            min_amount: Minimum gross sale per asset class; smaller classes are skipped (requires taxonomy)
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
        return _clean_records(result) if not result.empty else []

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
        whose gross sale would fall below it (avoids dust trades); the remaining classes still reach the full target.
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
            min_amount: Minimum gross sale per asset class; smaller classes are skipped (requires taxonomy)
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
        return _clean_records(result) if not result.empty else []

    return mcp


@command_metadata(is_in_tui=False)  # takes over the terminal itself
def start_mcp(ctx: typer.Context) -> None:
    """Start MCP server for AI client access to portfolio data."""
    file_path = cast(Path, ctx.obj.source_file)
    config = cast(Config, ctx.obj.config)

    mcp = create_mcp_server(file_path, config)
    mcp.run(transport='stdio')
