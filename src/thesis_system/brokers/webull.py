"""Webull official SDK clients (plan section 8).

`TradeClient` can place orders: outside the read-only check below, only the execution
gateway (phase 7) may construct one.
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from pydantic import SecretStr
from webull.core.client import ApiClient
from webull.data.data_client import DataClient
from webull.trade.trade_client import TradeClient

from thesis_system.config import Settings, WebullConfig, load_app_config
from thesis_system.errors import ConfigError


@dataclass(frozen=True)
class WebullCredentials:
    app_key: SecretStr
    app_secret: SecretStr

    @classmethod
    def from_env(cls) -> "WebullCredentials":
        key, secret = os.environ.get("WEBULL_APP_KEY"), os.environ.get("WEBULL_APP_SECRET")
        if not key or not secret:
            raise ConfigError("Set WEBULL_APP_KEY and WEBULL_APP_SECRET in .env.")
        return cls(SecretStr(key), SecretStr(secret))


def api_client(creds: WebullCredentials, cfg: WebullConfig, workspace: Path) -> ApiClient:
    """Build an SDK client that logs and stores its access token inside the private workspace.

    Without this, the SDK logs to stdout and writes its token to `./conf` in the repo.
    """
    client = ApiClient(
        creds.app_key.get_secret_value(), creds.app_secret.get_secret_value(), cfg.region
    )
    if cfg.api_endpoint:
        client.add_endpoint(cfg.region, cfg.api_endpoint)
    logs = workspace / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    client.set_file_logger(str(logs / "webull.log"), log_level=logging.INFO)
    client.set_token_dir(str(workspace / ".webull"))
    return client


def data_client(client: ApiClient) -> DataClient:
    return DataClient(client)


def check() -> None:
    """Read-only connectivity check: authenticates and counts accounts."""
    load_dotenv()
    settings = Settings.from_env()
    cfg = load_app_config(settings.app_config_path).webull
    print("Connecting to Webull. If prompted, approve the login in the Webull app.")
    trade = TradeClient(api_client(WebullCredentials.from_env(), cfg, settings.workspace))
    response = trade.account_v2.get_account_list()
    if response.status_code != 200:
        raise SystemExit(f"Webull returned HTTP {response.status_code}. See workspace/logs.")
    print(f"OK: {len(response.json())} account(s) visible.")
