from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import requests

from .config import MagentoConfig


class MagentoAPIError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class CurrentValues:
    price: Decimal
    stock: Optional[Decimal]
    cost: Optional[Decimal] = None
    tier_prices: Optional[dict[str, Decimal]] = None


def magento_url_key(sku: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", sku.strip()).strip("-").lower()
    return slug or "item"


def _cost_from_product(product: dict[str, Any]) -> Optional[Decimal]:
    for attr in product.get("custom_attributes") or []:
        if attr.get("attribute_code") != "cost":
            continue
        value = attr.get("value")
        if value in (None, ""):
            return None
        return Decimal(str(value))
    return None


def build_oauth_header(
    method: str,
    url: str,
    *,
    consumer_key: str,
    consumer_secret: str,
    token: str,
    token_secret: str,
    nonce: str | None = None,
    timestamp: str | None = None,
) -> str:
    oauth_params = {
        "oauth_consumer_key": consumer_key,
        "oauth_nonce": nonce or uuid.uuid4().hex,
        "oauth_signature_method": "HMAC-SHA256",
        "oauth_timestamp": timestamp or str(int(time.time())),
        "oauth_token": token,
        "oauth_version": "1.0",
    }
    parts = urlsplit(url)
    base_url = f"{parts.scheme}://{parts.netloc}{parts.path}"
    query_params = dict(parse_qsl(parts.query, keep_blank_values=True))
    encoded = sorted(
        (quote(str(key), safe="-._~"), quote(str(value), safe="-._~"))
        for key, value in {**query_params, **oauth_params}.items()
    )
    param_string = "&".join(f"{key}={value}" for key, value in encoded)
    base_string = "&".join(
        quote(part, safe="-._~") for part in [method.upper(), base_url, param_string]
    )
    signing_key = f"{quote(consumer_secret, safe='-._~')}&{quote(token_secret, safe='-._~')}"
    digest = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha256).digest()
    oauth_params["oauth_signature"] = base64.b64encode(digest).decode()
    return "OAuth " + ", ".join(
        f'{key}="{quote(value, safe="-._~")}"' for key, value in oauth_params.items()
    )


class MagentoClient:
    def __init__(self, config: MagentoConfig):
        self.config = config
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "OpenClaw-Magento-Agent/0.1",
            }
        )

    def _url(self, path: str) -> str:
        return f"{self.config.base_url}{self.config.api_prefix}/{path.lstrip('/')}"

    def _authorize(self, method: str, url: str) -> dict[str, str]:
        if self.config.uses_oauth:
            return {
                "Authorization": build_oauth_header(
                    method,
                    url,
                    consumer_key=self.config.consumer_key,
                    consumer_secret=self.config.consumer_secret,
                    token=self.config.token,
                    token_secret=self.config.token_secret,
                )
            }
        return {"Authorization": f"Bearer {self.config.token}"}

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = self._url(path)
        params = kwargs.pop("params", None)
        if params:
            url = f"{url}?{urlencode(params)}"
        headers = {**self.session.headers, **self._authorize(method, url)}
        extra_headers = kwargs.pop("headers", None)
        if extra_headers:
            headers.update(extra_headers)

        try:
            response = self.session.request(
                method,
                url,
                timeout=self.config.timeout_seconds,
                verify=self.config.verify_ssl,
                headers=headers,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise MagentoAPIError(f"Magento connection failed: {exc}") from exc

        if not response.ok:
            try:
                detail = response.json().get("message", response.text)
            except (ValueError, AttributeError):
                detail = response.text
            raise MagentoAPIError(
                f"Magento API {response.status_code}: {detail}",
                status_code=response.status_code,
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return response.text

    def list_customer_groups(self) -> list[dict[str, Any]]:
        payload = self._request(
            "GET",
            "customerGroups/search",
            params={"searchCriteria[pageSize]": 100, "searchCriteria[currentPage]": 1},
        )
        return payload.get("items", []) if isinstance(payload, dict) else []

    def ensure_customer_group(self, code: str, tax_class_id: int = 3) -> dict[str, Any]:
        for group in self.list_customer_groups():
            if str(group.get("code", "")) == code:
                return group
        return self._request(
            "POST",
            "customerGroups",
            json={"group": {"code": code, "tax_class_id": tax_class_id}},
        )

    def _group_code_by_id(self) -> dict[int, str]:
        cached = getattr(self, "_group_code_by_id_cache", None)
        if cached is not None:
            return cached
        mapping = {int(group["id"]): str(group["code"]) for group in self.list_customer_groups()}
        self._group_code_by_id_cache = mapping
        return mapping

    def _tier_prices_by_group(self, product: dict[str, Any]) -> dict[str, Decimal]:
        codes = self._group_code_by_id()
        prices: dict[str, Decimal] = {}
        for item in product.get("tier_prices") or []:
            if Decimal(str(item.get("qty") or "1")) != 1:
                continue
            code = codes.get(int(item.get("customer_group_id")))
            if not code:
                continue
            prices[code] = Decimal(str(item.get("value") or "0"))
        return prices

    def list_all_skus(self, page_size: int = 200) -> list[str]:
        """Paginate Magento catalog product search; return every SKU."""
        skus: list[str] = []
        page = 1
        while True:
            payload = self._request(
                "GET",
                "products",
                params={
                    "searchCriteria[pageSize]": page_size,
                    "searchCriteria[currentPage]": page,
                    "fields": "items[sku],total_count",
                },
            )
            items = payload.get("items") if isinstance(payload, dict) else None
            if not items:
                break
            for item in items:
                sku = str(item.get("sku") or "").strip()
                if sku:
                    skus.append(sku)
            total = int((payload or {}).get("total_count") or 0)
            if page * page_size >= total or len(items) < page_size:
                break
            page += 1
        return skus

    def update_name(self, sku: str, name: str) -> Any:
        return self._request(
            "PUT",
            f"products/{quote(sku, safe='')}",
            json={"product": {"sku": sku, "name": (name or sku)[:255]}},
        )

    def disable_product(self, sku: str) -> Any:
        """Disable product (status=2). Tries quoted path then raw path for odd SKUs."""
        body = {"product": {"sku": sku, "status": 2}}
        try:
            return self._request("PUT", f"products/{quote(sku, safe='')}", json=body)
        except MagentoAPIError:
            return self._request("PUT", f"products/{sku}", json=body)

    def get_product(self, sku: str) -> dict[str, Any]:
        return self._request("GET", f"products/{quote(sku, safe='')}")

    def get_stock_item(self, sku: str) -> Optional[dict[str, Any]]:
        try:
            payload = self._request("GET", f"stockItems/{quote(sku, safe='')}")
        except MagentoAPIError as exc:
            if exc.status_code == 404:
                return None
            raise
        return payload if isinstance(payload, dict) else None

    def get_cost(self, sku: str) -> Optional[Decimal]:
        payload = self._request("POST", "products/cost-information", json={"skus": [sku]})
        if not isinstance(payload, list):
            return None
        for item in payload:
            if item.get("sku") == sku and item.get("cost") not in (None, ""):
                return Decimal(str(item.get("cost")))
        return None

    def get_current_values(self, sku: str) -> CurrentValues:
        product = self.get_product(sku)
        price = Decimal(str(product.get("price") or "0"))
        stock_item = self.get_stock_item(sku)
        stock = None
        if stock_item is not None:
            stock = Decimal(str(stock_item.get("qty", "0")))
        cost = _cost_from_product(product) or self.get_cost(sku)
        return CurrentValues(
            price=price,
            stock=stock,
            cost=cost,
            tier_prices=self._tier_prices_by_group(product),
        )

    def update_price(self, sku: str, price: Decimal) -> Any:
        return self._request(
            "PUT",
            f"products/{quote(sku, safe='')}",
            json={"product": {"sku": sku, "price": float(price)}},
        )

    def update_group_prices(self, sku: str, prices: dict[str, Decimal]) -> Any:
        payload = [
            {
                "price": float(price),
                "price_type": "fixed",
                "website_id": 0,
                "sku": sku,
                "customer_group": group,
                "quantity": 1,
            }
            for group, price in prices.items()
        ]
        if not payload:
            return []
        return self._request("POST", "products/tier-prices", json={"prices": payload})

    def update_cost(self, sku: str, cost: Decimal) -> Any:
        return self._request(
            "POST",
            "products/cost",
            json={
                "prices": [
                    {
                        "sku": sku,
                        "cost": float(cost),
                        "store_id": self.config.store_id,
                    }
                ]
            },
        )

    def create_product(
        self,
        sku: str,
        name: str,
        price: Optional[Decimal],
        quantity: Optional[Decimal],
        cost: Optional[Decimal] = None,
    ) -> Any:
        qty = float(quantity) if quantity is not None else 0.0
        product = {
            "sku": sku,
            "name": (name or sku)[:255],
            "attribute_set_id": self.config.attribute_set_id,
            "price": float(price) if price is not None else 0.0,
            "status": 1,
            "visibility": 4,
            "type_id": "simple",
            "weight": 0,
            "extension_attributes": {
                "website_ids": [self.config.website_id],
                "stock_item": {
                    "qty": qty,
                    "is_in_stock": qty > 0,
                    "manage_stock": True,
                },
            },
            "custom_attributes": [
                {
                    "attribute_code": "tax_class_id",
                    "value": str(self.config.tax_class_id),
                },
                {"attribute_code": "url_key", "value": magento_url_key(sku)},
            ],
        }
        created = self._request("POST", "products", json={"product": product, "saveOptions": True})
        if cost is not None:
            self.update_cost(sku, cost)
        return created

    def update_stock(self, sku: str, quantity: Decimal) -> Any:
        stock_item = self.get_stock_item(sku)
        if not stock_item or stock_item.get("item_id") is None:
            raise MagentoAPIError(f"Magento stock item not found for SKU {sku}")
        return self._request(
            "PUT",
            f"products/{quote(sku, safe='')}/stockItems/{stock_item['item_id']}",
            json={
                "stockItem": {
                    "qty": float(quantity),
                    "is_in_stock": bool(quantity > 0),
                }
            },
        )
