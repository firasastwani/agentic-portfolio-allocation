"""Read-only account context. No trade client, raw response persistence or logging."""

from datetime import UTC, datetime
from typing import Any

from webull.core.client import ApiClient
from webull.trade.trade.v2.account_info_v2 import AccountV2

from thesis_system.domain.portfolio import PortfolioContext


def _body(response: Any) -> Any:
    if response.status_code != 200:
        raise ValueError("Account read failed")
    return response.json()


class WebullPortfolio:
    def __init__(self, client: ApiClient) -> None:
        self.accounts = AccountV2(client)

    def __call__(self, ticker: str) -> PortfolioContext:
        accounts = _body(self.accounts.get_account_list())
        if not isinstance(accounts, list) or len(accounts) != 1:
            raise ValueError("A single unambiguous account is required")
        account_id = accounts[0]["account_id"]
        balance = _body(self.accounts.get_account_balance(account_id))
        positions = _body(self.accounts.get_account_position(account_id))
        if isinstance(positions, dict):
            if positions.get("has_next") or positions.get("next_page_token"):
                raise ValueError("Incomplete account positions")
            positions = positions["positions"]
        if not isinstance(positions, list):
            raise ValueError("Unexpected account position format")
        symbols = set()
        for row in positions:
            if not isinstance(row, dict):
                raise ValueError("Unexpected account position format")
            symbol = row.get("underlying_symbol") or row.get("symbol")
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("Missing account position symbol")
            symbols.add(symbol.strip().upper())
        return PortfolioContext(
            ticker=ticker,
            retrieved_at=datetime.now(UTC),
            currency=balance["total_asset_currency"],
            equity=balance["total_net_liquidation_value"],
            has_overlap=ticker in symbols,
            source="webull.account_v2",
        )
