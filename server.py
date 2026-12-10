"""LP Position Planner — backend server (Python 3 stdlib only, no pip installs).

Run:
    python3 server.py            # serves http://0.0.0.0:8080
    PORT=9000 python3 server.py  # custom port

Environment (see .env.example):
    COINGECKO_API_KEY  optional — unlocks api.coingecko.com/v3/onchain/*
                       (free Demo key works). Without it the app uses
                       CoinGecko's GeckoTerminal onchain API, no key needed.
    SOLANA_RPC_URL     optional — defaults to the public mainnet RPC.

API (all JSON, all read-only, no wallet, no signing, no trading):
    GET  /api/health            upstream status (coingecko, terminal, solana)
    GET  /api/pools             top Solana pools (live, cached 120s)
    GET  /api/pool/<address>    pool detail + Solana onchain verification
    GET  /api/prices?ids=a,b    CoinGecko simple prices (USD)
    POST /api/plan              LP plan: {capital_usd, price, lower, upper,
                                volume_24h_usd, tvl_usd, fee_rate, days,
                                expected_change}
"""

import json
import os
import time
import traceback
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import coingecko
import lp_math
import solana_rpc

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
DATA_DIR = os.path.join(BASE_DIR, "data")


def _load_sample_pools():
    try:
        with open(os.path.join(DATA_DIR, "sample-pools.json")) as f:
            return json.load(f)
    except Exception:
        return {"fetched_at": None, "pools": []}


def _send_json(handler, status: int, payload: dict):
    body = json.dumps(payload).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=PUBLIC_DIR, **kwargs)

    def log_message(self, fmt, *args):  # quieter logs
        print(f"[{time.strftime('%H:%M:%S')}] {self.address_string()} "
              f"{fmt % args}")

    # -- API routes -----------------------------------------------------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            return self._health()
        if path == "/api/pools":
            return self._pools()
        if path.startswith("/api/pool/"):
            return self._pool_detail(path[len("/api/pool/"):])
        if path == "/api/prices":
            qs = urllib.parse.parse_qs(parsed.query)
            ids = (qs.get("ids") or ["solana,usd-coin"])[0].split(",")
            try:
                return _send_json(self, 200, {
                    "source": "api.coingecko.com/v3/simple/price",
                    "prices": coingecko.simple_price(ids)})
            except Exception as e:
                return _send_json(self, 502, {"error": str(e)})
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/plan":
            return self._plan()
        return _send_json(self, 404, {"error": "not found"})

    # -- handlers -------------------------------------------------------
    def _health(self):
        status = {"coingecko_api_key_set": bool(coingecko.api_key()),
                  "solana_rpc": solana_rpc.rpc_url()}
        try:
            coingecko.simple_price(["solana"])
            status["coingecko_public"] = "ok"
        except Exception as e:
            status["coingecko_public"] = f"error: {e}"
        try:
            solana_rpc.get_slot()
            status["solana_rpc_status"] = "ok"
        except Exception as e:
            status["solana_rpc_status"] = f"error: {e}"
        try:
            pools = coingecko.top_solana_pools(pages=1)
            status["geckoterminal_pools"] = f"ok ({len(pools)} pools)"
        except Exception as e:
            status["geckoterminal_pools"] = f"error: {e}"
        _send_json(self, 200, status)

    def _pools(self):
        try:
            pools = coingecko.top_solana_pools(pages=3)
            # quality filter: real TVL + real volume
            pools = [p for p in pools
                     if (p.get("tvl_usd") or 0) > 20_000
                     and (p.get("volume_24h_usd") or 0) > 10_000][:40]
            return _send_json(self, 200, {
                "source": ("api.coingecko.com/v3/onchain" if coingecko.api_key()
                           else "api.geckoterminal.com/api/v2"),
                "live": True,
                "count": len(pools),
                "pools": pools})
        except Exception as e:
            sample = _load_sample_pools()
            return _send_json(self, 200, {
                "source": "cached snapshot (live API unreachable)",
                "live": False,
                "error": str(e),
                "fetched_at": sample.get("fetched_at"),
                "count": len(sample.get("pools", [])),
                "pools": sample.get("pools", [])})

    def _pool_detail(self, address: str):
        address = urllib.parse.unquote(address).strip()
        if not address:
            return _send_json(self, 400, {"error": "missing pool address"})
        try:
            pool = coingecko.pool_detail("solana", address)
        except Exception as e:
            return _send_json(self, 502, {"error": f"pool data: {e}"})
        onchain = None
        try:
            onchain = solana_rpc.verify_pool(
                address, pool.get("base_price_usd"),
                pool.get("quote_price_usd"))
        except Exception as e:
            onchain = {"address": address, "exists": None,
                       "error": f"Solana RPC unavailable: {e}"}
        _send_json(self, 200, {"pool": pool, "onchain": onchain})

    def _plan(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            result = lp_math.plan(
                capital_usd=float(body["capital_usd"]),
                p0=float(body["price"]),
                pa=float(body["lower"]),
                pb=float(body["upper"]),
                volume_24h_usd=float(body["volume_24h_usd"]),
                tvl_usd=float(body["tvl_usd"]),
                fee_rate=float(body["fee_rate"]),
                days=float(body["days"]),
                expected_change=float(body.get("expected_change", 0.0)),
            )
            return _send_json(self, 200, result)
        except (KeyError, TypeError, ValueError) as e:
            return _send_json(self, 400, {"error": f"bad input: {e}"})
        except Exception:
            traceback.print_exc()
            return _send_json(self, 500, {"error": "internal error"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"LP Position Planner running at http://0.0.0.0:{port}")
    print("CoinGecko API key set:", bool(coingecko.api_key()))
    print("Solana RPC:", solana_rpc.rpc_url())
    print("Press Ctrl+C to stop.")
    server.serve_forever()
