"""Read-only account context. No trade client, raw response persistence or logging."""

from datetime import UTC, datetime
from typing import Any

from webull.core.client import ApiClient
from webull.trade.trade_client import TradeClient

from thesis_system.domain.portfolio import PortfolioContext


def _body(response: Any) -> Any:
    if response.status_code != 200:
        raise ValueError("Account read failed")
    return response.json()


class WebullPortfolio:
    def __init__(self, client: ApiClient) -> None:
        # TradeClient completes the SDK's account-token setup. Constructing AccountV2 directly
        # leaves x-access-token unset even when the app credentials themselves are valid.
        self.accounts = TradeClient(client).account_v2

    def __call__(self, ticker: str) -> PortfolioContext:
        accounts = _body(self.accounts.get_account_list())
        if not isinstance(accounts, list) or not accounts:
            raise ValueError("No Webull accounts are available")
        symbols = set()
        equity = 0.0
        currencies = set()
        for account in accounts:
            if not isinstance(account, dict) or not isinstance(account.get("account_id"), str):
                raise ValueError("Unexpected account format")
            account_id = account["account_id"]
            balance = _body(self.accounts.get_account_balance(account_id))
            currency = balance.get("total_asset_currency")
            value = balance.get("total_net_liquidation_value")
            if currency != "USD" or value is None:
                raise ValueError("Only USD accounts with net liquidation value are supported")
            currencies.add(currency)
            try:
                equity += float(value)
            except (TypeError, ValueError) as error:
                raise ValueError("Invalid account net liquidation value") from error
            positions = _body(self.accounts.get_account_position(account_id))
            if isinstance(positions, dict):
                if positions.get("has_next") or positions.get("next_page_token"):
                    raise ValueError("Incomplete account positions")
                positions = positions.get("positions")
            if not isinstance(positions, list):
                raise ValueError("Unexpected account position format")
            for row in positions:
                if not isinstance(row, dict):
                    raise ValueError("Unexpected account position format")
                symbol = row.get("underlying_symbol") or row.get("symbol")
                if not isinstance(symbol, str) or not symbol.strip():
                    raise ValueError("Missing account position symbol")
                symbols.add(symbol.strip().upper())
        if currencies != {"USD"} or equity <= 0:
            raise ValueError("Invalid aggregate Webull account value")
        return PortfolioContext(
            ticker=ticker,
            retrieved_at=datetime.now(UTC),
            currency="USD",
            equity=equity,
            has_overlap=ticker in symbols,
            source="webull.account_v2",
        )
