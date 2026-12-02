"""Read-only Webull SDK adapter that normalizes provider payloads at the boundary."""

import re
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from math import isfinite
from typing import Any

from webull.data.data_client import DataClient

from thesis_system.domain.market import (
    DataProvenance,
    HistoricalBar,
    MarketSnapshot,
    OptionQuote,
    UnderlyingQuote,
)
from thesis_system.ids import new_id
from thesis_system.market_data.cache import HistoricalCache, HistoryRequest
from thesis_system.market_data.snapshots import SnapshotArchive
from thesis_system.market_data.validation import SettledClose

_OCC_SYMBOL = re.compile(r"^(?P<root>[A-Z.]+)(?P<expiry>\d{6})(?P<right>[CP])(?P<strike>\d{8})$")


class MarketDataError(RuntimeError):
    pass


def _response_json(response: Any) -> Any:
    status_code = getattr(response, "status_code", None)
    if status_code != 200:
        raise MarketDataError(f"Webull returned HTTP {status_code}")
    return response.json()


def _records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "items", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    raise MarketDataError("Webull response did not contain a list of records")


def _history_records(payload: Any) -> list[dict[str, Any]]:
    """Flatten Webull's batch-bars envelope: result -> [{symbol, result: [bars]}]."""
    if isinstance(payload, dict) and isinstance(payload.get("result"), list):
        bars = [
            bar
            for instrument in payload["result"]
            if isinstance(instrument, dict) and isinstance(instrument.get("result"), list)
            for bar in instrument["result"]
            if isinstance(bar, dict)
        ]
        if bars:
            return bars
    return _records(payload)


def _number(record: dict[str, Any], *keys: str, required: bool = True) -> float | None:
    for key in keys:
        value = record.get(key)
        if value not in (None, ""):
            return float(value)
    if required:
        raise MarketDataError(f"Webull record missing numeric field; expected one of {keys}")
    return None


def _integer(record: dict[str, Any], *keys: str) -> int | None:
    value = _number(record, *keys, required=False)
    return int(value) if value is not None else None


def _timestamp(value: Any, fallback: datetime) -> datetime:
    if value in (None, ""):
        return fallback
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        raw = int(value)
        return datetime.fromtimestamp(raw / 1000 if raw > 10_000_000_000 else raw, tz=UTC)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _occ_contract(symbol: str, ticker: str) -> tuple[date, str, float]:
    match = _OCC_SYMBOL.fullmatch(symbol)
    if match is None or match.group("root") != ticker:
        raise MarketDataError(f"unsupported or mismatched OCC option symbol {symbol!r}")
    return (
        datetime.strptime(match.group("expiry"), "%y%m%d").date(),
        "call" if match.group("right") == "C" else "put",
        int(match.group("strike")) / 1000,
    )


class WebullMarketData:
    """Fetches live snapshots fresh and obtains historical bars through a cache-first path."""

    def __init__(
        self, client: DataClient, cache: HistoricalCache, snapshots: SnapshotArchive
    ) -> None:
        self._client = client
        self._cache = cache
        self._snapshots = snapshots

    def fetch_snapshot(self, ticker: str, option_symbols: Sequence[str] = ()) -> MarketSnapshot:
        retrieved_at = datetime.now(UTC)
        stock_payload = _response_json(
            self._client.market_data.get_snapshot(ticker, category="US_STOCK")
        )
        stock_records = _records(stock_payload)
        if len(stock_records) != 1:
            raise MarketDataError(
                f"expected one stock snapshot for {ticker}, got {len(stock_records)}"
            )
        stock = stock_records[0]
        quote_as_of = _timestamp(stock.get("last_trade_time"), retrieved_at)
        provenance = DataProvenance(
            source="webull", retrieved_at=retrieved_at, as_of=quote_as_of, freshness="live"
        )
        underlying = UnderlyingQuote(
            symbol=stock.get("symbol", ticker),
            bid=_number(stock, "bid"),
            ask=_number(stock, "ask"),
            last=_number(stock, "price", "last", required=False),
            provenance=provenance,
        )
        options = self._fetch_option_quotes(ticker, option_symbols, retrieved_at)
        snapshot = MarketSnapshot(
            id=new_id("snapshot"), ticker=ticker, underlying=underlying, option_chain=options
        )
        self._snapshots.save(snapshot)
        return snapshot

    def fetch_full_option_chain(self, ticker: str) -> MarketSnapshot:
        """Discover every listed OCC contract, then fetch its current quote in batches of 20."""
        return self.fetch_snapshot(ticker, self.discover_option_symbols(ticker))

    def discover_option_symbols(self, ticker: str) -> list[str]:
        """Page through Webull's listed contracts and return only this underlying's OCC symbols.

        Contract discovery is intentionally separate from snapshots: the contract endpoint supplies
        instrument metadata, while snapshot requests supply the live bid/ask and Greeks.  A broken
        pagination response fails closed rather than silently presenting a partial chain.
        """
        symbols: list[str] = []
        seen_symbols: set[str] = set()
        seen_pages: set[str] = set()
        pagination_key: str | None = None
        while True:
            payload = _response_json(
                self._client.instrument.list_option_contracts(
                    category="US_OPTION",
                    underlying_symbols=ticker,
                    status="LISTING",
                    pagination_key=pagination_key,
                )
            )
            for record in _records(payload):
                symbol = str(record.get("symbol") or record.get("option_symbol") or "")
                try:
                    _occ_contract(symbol, ticker)
                except MarketDataError:
                    continue
                if symbol not in seen_symbols:
                    seen_symbols.add(symbol)
                    symbols.append(symbol)
            next_key = _pagination_key(payload)
            if next_key is None:
                return symbols
            if next_key in seen_pages:
                raise MarketDataError("Webull option-contract pagination repeated a page key")
            seen_pages.add(next_key)
            pagination_key = next_key

    def _fetch_option_quotes(
        self, ticker: str, symbols: Sequence[str], retrieved_at: datetime
    ) -> list[OptionQuote]:
        quotes: list[OptionQuote] = []
        for batch in _batches(symbols, 20):
            payload = _response_json(
                self._client.option_market_data.get_option_snapshot(
                    ",".join(batch), category="US_OPTION"
                )
            )
            for record in _records(payload):
                symbol = str(record.get("symbol") or record.get("option_symbol") or "")
                expiry, right, strike = _occ_contract(symbol, ticker)
                as_of = _timestamp(record.get("last_trade_time"), retrieved_at)
                quotes.append(
                    OptionQuote(
                        contract_symbol=symbol,
                        multiplier=record.get("contract_multiplier"),
                        underlying_symbol=ticker,
                        expiry=expiry,
                        strike=strike,
                        right=right,
                        underlying_price=_number(
                            record, "underlying_price", "underlying_last", required=False
                        ),
                        bid=_number(record, "bid"),
                        ask=_number(record, "ask"),
                        last=_number(record, "price", "last", required=False),
                        volume=_integer(record, "volume"),
                        open_interest=_integer(record, "open_interest", "openInterest"),
                        implied_volatility=_number(
                            record, "imp_vol", "implied_volatility", required=False
                        ),
                        delta=_number(record, "delta", required=False),
                        gamma=_number(record, "gamma", required=False),
                        theta=_number(record, "theta", required=False),
                        vega=_number(record, "vega", required=False),
                        provenance=DataProvenance(
                            source="webull",
                            retrieved_at=retrieved_at,
                            as_of=as_of,
                            freshness="live",
                        ),
                    )
                )
        return quotes

    def fetch_settled_close(self, ticker: str, closes_at: datetime) -> SettledClose | None:
        # Request a completed regular-session daily bar. Never use the snapshot last trade.
        day = closes_at.replace(hour=0, minute=0, second=0, microsecond=0)
        payload = _response_json(
            self._client.market_data.get_batch_history_bar(
                [ticker],
                category="US_STOCK",
                timespan="D",
                count="2",
                trading_sessions="RTH",
                start_time=int(day.timestamp() * 1000),
                end_time=int(closes_at.timestamp() * 1000),
            )
        )
        instruments = payload.get("result", []) if isinstance(payload, dict) else []
        if len(instruments) != 1 or instruments[0].get("symbol") != ticker:
            return None
        matches = []
        for row in instruments[0].get("result", []):
            if row.get("symbol", ticker) != ticker:
                return None
            stamp = row.get("time")
            if not isinstance(stamp, (str, int)) or isinstance(stamp, bool):
                return None
            if str(stamp).isdigit():
                bar_time = _timestamp(stamp, day)
            else:
                bar_time = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                if bar_time.utcoffset() is None:
                    return None
            if bar_time.astimezone(UTC).date() != day.date():
                continue
            # Webull daily bars are forward-adjusted. Treat time only as a bar label;
            # the exchange calendar independently supplies the valuation instant.
            # https://developer.webull.com/apis/docs/reference/historical-bars/
            if bar_time > closes_at:
                return None
            keys = ("low", "open", "high", "close")
            if any(isinstance(row.get(k), bool) for k in keys):
                return None
            prices = [float(row[k]) for k in keys]
            low, opening, high, close = prices
            if not all(isfinite(x) and x > 0 for x in prices):
                return None
            if not low <= opening <= high or not low <= close <= high:
                return None
            matches.append((close, bar_time))
        if len(matches) != 1:
            return None
        return SettledClose(
            ticker=ticker,
            price=matches[0][0],
            bar_date_label=matches[0][1],
            source="webull:regular:D",
            session_close=closes_at,
            retrieved_at=datetime.now(UTC),
        )

    def fetch_history(self, request: HistoryRequest) -> tuple[list[HistoricalBar], bool]:
        return self._cache.get_or_fetch(request, self._fetch_history_from_webull)

    def _fetch_history_from_webull(self, request: HistoryRequest) -> list[HistoricalBar]:
        retrieved_at = datetime.now(UTC)
        payload = _response_json(
            self._client.market_data.get_batch_history_bar(
                [request.ticker],
                category="US_STOCK",
                timespan=request.interval,
                count="1200",
                start_time=int(request.start.timestamp() * 1000),
                end_time=int(request.end.timestamp() * 1000),
            )
        )
        return [
            HistoricalBar(
                ticker=request.ticker,
                interval=request.interval,
                as_of=_timestamp(record.get("timestamp", record.get("time")), retrieved_at),
                open=_number(record, "open"),
                high=_number(record, "high"),
                low=_number(record, "low"),
                close=_number(record, "close"),
                volume=_number(record, "volume"),
                provenance=DataProvenance(
                    source="webull",
                    retrieved_at=retrieved_at,
                    as_of=_timestamp(record.get("timestamp", record.get("time")), retrieved_at),
                    freshness="cached_historical",
                ),
            )
            for record in _history_records(payload)
        ]


def _batches(items: Sequence[str], size: int) -> Iterable[Sequence[str]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]


def _pagination_key(payload: Any) -> str | None:
    """Extract the opaque continuation key from Webull's v2 contract-list envelope."""
    if not isinstance(payload, dict):
        return None
    for key in ("pagination_key", "next_pagination_key"):
        value = payload.get(key)
        if value not in (None, ""):
            return str(value)
    return None
