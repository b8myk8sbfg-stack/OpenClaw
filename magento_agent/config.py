from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_decimal(name: str, default: str) -> Decimal:
    raw = os.getenv(name, default).strip()
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{name} must be a number") from exc
    return value


@dataclass(frozen=True)
class MagentoConfig:
    base_url: str
    token: str
    api_prefix: str = "/rest/V1"
    source_code: str = "default"
    timeout_seconds: int = 30
    verify_ssl: bool = True
    max_updates: int = 2000
    markup_divisor: Decimal = Decimal("0.6")
    store_id: int = 0
    attribute_set_id: int = 4
    website_id: int = 1
    tax_class_id: int = 2
    token_secret: str = ""
    consumer_key: str = ""
    consumer_secret: str = ""

    @property
    def uses_oauth(self) -> bool:
        return bool(self.token_secret and self.consumer_key and self.consumer_secret)

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "MagentoConfig":
        if env_file:
            load_dotenv(Path(env_file), override=False)
        else:
            local_env = Path(__file__).with_name(".env")
            if local_env.exists():
                load_dotenv(local_env, override=False)

        config = cls(
            base_url=os.getenv("MAGENTO_BASE_URL", "").strip().rstrip("/"),
            token=os.getenv("MAGENTO_ACCESS_TOKEN", "").strip(),
            token_secret=os.getenv("MAGENTO_ACCESS_TOKEN_SECRET", "").strip(),
            consumer_key=os.getenv("CONSUMER_KEY", "").strip(),
            consumer_secret=os.getenv("CONSUMER_SECRET", "").strip(),
            api_prefix="/" + os.getenv("MAGENTO_API_PREFIX", "rest/V1").strip("/"),
            source_code=os.getenv("MAGENTO_SOURCE_CODE", "default").strip() or "default",
            timeout_seconds=int(os.getenv("MAGENTO_TIMEOUT_SECONDS", "30")),
            verify_ssl=_env_bool("MAGENTO_VERIFY_SSL", True),
            max_updates=int(os.getenv("MAGENTO_MAX_UPDATES", "2000")),
            markup_divisor=_env_decimal("MAGENTO_MARKUP_DIVISOR", "0.6"),
            store_id=int(os.getenv("MAGENTO_STORE_ID", "0")),
            attribute_set_id=int(os.getenv("MAGENTO_ATTRIBUTE_SET_ID", "4")),
            website_id=int(os.getenv("MAGENTO_WEBSITE_ID", "1")),
            tax_class_id=int(os.getenv("MAGENTO_TAX_CLASS_ID", "2")),
        )
        config.validate()
        return config

    def validate(self) -> None:
        parsed = urlparse(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("MAGENTO_BASE_URL must be a full http(s) URL")
        if not self.token:
            raise ValueError("MAGENTO_ACCESS_TOKEN is required")
        if self.timeout_seconds < 1:
            raise ValueError("MAGENTO_TIMEOUT_SECONDS must be positive")
        if self.max_updates < 1:
            raise ValueError("MAGENTO_MAX_UPDATES must be positive")
        if self.markup_divisor <= 0:
            raise ValueError("MAGENTO_MARKUP_DIVISOR must be positive")
        if self.store_id < 0:
            raise ValueError("MAGENTO_STORE_ID cannot be negative")
