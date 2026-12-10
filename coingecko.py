"""CoinGecko data client (stdlib only, no API key required).

Data sources, in order of preference:
1. api.coingecko.com/v3/onchain/* — used ONLY when COINGECKO_API_KEY is
   set (free Demo key or paid key). The onchain endpoints require a key.
2. api.geckoterminal.com/api/v2 — CoinGecko's onchain API (GeckoTerminal),
   free, no key. Same pool data: price, 24h volume, TVL, transactions.
3. api.coingecko.com/v3 public endpoints that work without a key:
   /simple/price and /coins/markets (used for SOL/stablecoin prices).

No key is ever committed; the key is read from the COINGECKO_API_KEY
environment variable only.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

GECKO_BASE = os.environ.get(
    "COINGECKO_API_BASE", "https://api.coingecko.com/api/v3")
TERMINAL_BASE = "https://api.geckoterminal.com/api/v2"

_CACHE: dict = {}
CACHE_TTL = 120  # seconds


def _get_json(url: str, headers: dict | None = None, timeout: int = 20):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {e.code} from {url}: {body}") from e
    except Exception as e:  # network error, timeout, ...
        raise RuntimeError(f"request failed for {url}: {e}") from e


def _cached(key: str, fn):
    now = time.time()
    if key in _CACHE and now - _CACHE[key][0] < CACHE_TTL:
        return _CACHE[key][1]
    value = fn()
    _CACHE[key] = (now, value)
    return value


def api_key() -> str | None:
    return os.environ.get("COINGECKO_API_KEY") or None


def _headers_for_coingecko() -> dict:
    headers = {"Accept": "application/json"}
    key = api_key()
    if key:
        if os.environ.get("COINGECKO_API_KEY_TYPE", "demo") == "pro":
            headers["x-cg-pro-api-key"] = key
        else:
            headers["x-cg-demo-api-key"] = key
    return headers


def simple_price(coin_ids, vs_currencies=("usd",)) -> dict:
    """CoinGecko /simple/price — public, works without a key."""
    ids = ",".join(coin_ids)
    vs = ",".join(vs_currencies)
    url = (f"{GECKO_BASE}/simple/price?ids={urllib.parse.quote(ids)}"
           f"&vs_currencies={urllib.parse.quote(vs)}")
    return _cached(f"price:{ids}:{vs}",
                   lambda: _get_json(url, _headers_for_coingecko()))


def coin_markets(coin_ids, vs_currency="usd") -> list:
    """CoinGecko /coins/markets — public, works without a key."""
    ids = ",".join(coin_ids)
    url = (f"{GECKO_BASE}/coins/markets?vs_currency={vs_currency}"
           f"&ids={urllib.parse.quote(ids)}&per_page=100")
    return _cached(f"markets:{ids}",
                   lambda: _get_json(url, _headers_for_coingecko()))


def _normalize_pool(pool: dict) -> dict:
    a = pool.get("attributes", {})
    rel = pool.get("relationships", {})
    vol = a.get("volume_usd") or {}
    txns = a.get("transactions") or {}
    h24 = txns.get("h24") or {}
    base = (rel.get("base_token") or {}).get("data") or {}
    quote = (rel.get("quote_token") or {}).get("data") or {}
    dex = (rel.get("dex") or {}).get("data") or {}
    return {
        "address": a.get("address"),
        "name": a.get("name"),
        "dex": dex.get("id"),
        "base_token_id": base.get("id"),
        "quote_token_id": quote.get("id"),
        "base_price_usd": _f(a.get("base_token_price_usd")),
        "quote_price_usd": _f(a.get("quote_token_price_usd")),
        "price_change_24h_pct": _f((a.get("price_change_percentage") or {}).get("h24")),
        "volume_24h_usd": _f(vol.get("h24")),
        "volume_1h_usd": _f(vol.get("h1")),
        "tvl_usd": _f(a.get("reserve_in_usd")),
        "txns_24h": (h24.get("buys") or 0) + (h24.get("sells") or 0),
        "pool_created_at": a.get("pool_created_at"),
        "fdv_usd": _f(a.get("fdv_usd")),
    }


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def top_solana_pools(pages: int = 3, per_page_note: str = "") -> list[dict]:
    """Top Solana pools by volume. Uses CoinGecko onchain API when a key is
    set, otherwise GeckoTerminal (same data, no key)."""
    key = api_key()
    pools: list[dict] = []
    if key:
        for page in range(1, pages + 1):
            url = (f"{GECKO_BASE}/onchain/networks/solana/pools"
                   f"?page={page}")
            data = _get_json(url, _headers_for_coingecko())
            pools.extend(_normalize_pool(p) for p in data.get("data", []))
    else:
        for page in range(1, pages + 1):
            url = f"{TERMINAL_BASE}/networks/solana/pools?page={page}"
            data = _cached(f"terminal-pools:{page}",
                           lambda u=url: _get_json(u))
            pools.extend(_normalize_pool(p) for p in data.get("data", []))
    # de-dupe by address, keep first occurrence
    seen, out = set(), []
    for p in pools:
        if p["address"] and p["address"] not in seen:
            seen.add(p["address"])
            out.append(p)
    out.sort(key=lambda p: (p["volume_24h_usd"] or 0), reverse=True)
    return out


def pool_detail(network: str, address: str) -> dict:
    """Single pool detail (price, volume, TVL, txns) + its tokens."""
    key = api_key()
    if key:
        url = f"{GECKO_BASE}/onchain/networks/{network}/pools/{address}"
        data = _get_json(url, _headers_for_coingecko())
    else:
        url = f"{TERMINAL_BASE}/networks/{network}/pools/{address}"
        data = _cached(f"terminal-pool:{network}:{address}",
                       lambda: _get_json(url))
    pool = _normalize_pool(data.get("data", {}))
    # token symbols come from the `included` array (GeckoTerminal) when present
    symbols = {}
    for inc in data.get("included", []):
        if inc.get("type") == "token":
            symbols[inc.get("id")] = (inc.get("attributes") or {}).get("symbol")
    pool["base_symbol"] = symbols.get(pool["base_token_id"])
    pool["quote_symbol"] = symbols.get(pool["quote_token_id"])
    if not pool["base_symbol"] and pool["name"]:
        parts = pool["name"].split("/")
        pool["base_symbol"] = parts[0].strip() if parts else None
        pool["quote_symbol"] = parts[1].strip() if len(parts) > 1 else None
    return pool


def trending_solana_pools() -> list[dict]:
    url = f"{TERMINAL_BASE}/networks/solana/trending_pools"
    data = _cached("terminal-trending", lambda: _get_json(url))
    return [_normalize_pool(p) for p in data.get("data", [])]
