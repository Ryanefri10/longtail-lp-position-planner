"""Solana onchain reads (stdlib only, public JSON-RPC, no wallet, no signing).

Used to independently verify a pool that CoinGecko reports:
- getAccountInfo on the pool address -> owner program id (which DEX
  program owns the pool) + account size + lamports.
- For Raydium AMM v4 pools (owner 675kPX9...), the 752-byte pool state is
  decoded to recover the base/quote vault addresses, and
  getTokenAccountBalance is called on each vault -> the REAL onchain
  reserves. The implied price (quote_reserve / base_reserve) is then
  compared with the price CoinGecko reports.

No transaction is ever built, signed or sent. Read-only.
"""

import base64
import json
import os
import struct
import urllib.request

DEFAULT_RPC = "https://api.mainnet-beta.solana.com"
FALLBACK_RPC = "https://solana-rpc.publicnode.com"

# Known Solana DEX program ids (pool account owners).
DEX_PROGRAMS = {
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "Raydium AMM v4",
    "CAMMCzo5YL8w4VFF8KVHWZ2Y9vM5E5ZJ6V6z2R7s4YdD": "Raydium CLMM",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc": "Orca Whirlpool",
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo": "Meteora DLMM",
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMjXy6sPj7q7dS": "Meteora AMM",
    "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY": "Phoenix",
    "6EF8rrecthrSoE4yqQyT3C9K8vP8N3V4Yk5z5z2": "Raydium CPMM",
}

WRAPPED_SOL = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58encode(data: bytes) -> str:
    n = int.from_bytes(data, "big")
    s = ""
    while n > 0:
        n, r = divmod(n, 58)
        s = _B58_ALPHABET[r] + s
    pad = len(data) - len(data.lstrip(b"\x00"))
    return "1" * pad + s


def rpc_url() -> str:
    return os.environ.get("SOLANA_RPC_URL") or DEFAULT_RPC


def _rpc_once(url: str, method: str, params, timeout: int = 25) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        out = json.load(resp)
    if "error" in out:
        raise RuntimeError(f"Solana RPC {method} error: {out['error']}")
    return out["result"]


def _rpc(method: str, params, timeout: int = 25) -> dict:
    """JSON-RPC with one retry + a fallback public endpoint.

    The public Solana RPC occasionally drops connections (Remote end closed
    connection); a retry/fallback keeps the onchain check working instead
    of failing the whole pool page.
    """
    import time as _time
    urls = [rpc_url()]
    if FALLBACK_RPC not in urls:
        urls.append(FALLBACK_RPC)
    last_err = None
    for url in urls:
        for attempt in range(2):
            try:
                return _rpc_once(url, method, params, timeout)
            except Exception as e:
                last_err = e
                _time.sleep(0.5)
    raise RuntimeError(f"Solana RPC {method} failed on all endpoints: {last_err}")


def get_account_info(address: str) -> dict | None:
    res = _rpc("getAccountInfo", [address, {"encoding": "base64"}])
    value = res.get("value")
    if not value:
        return None
    raw = base64.b64decode(value["data"][0])
    return {
        "owner": value["owner"],
        "lamports": value["lamports"],
        "executable": value["executable"],
        "data_len": len(raw),
        "data": raw,
    }


def get_token_balance(vault_address: str) -> dict:
    res = _rpc("getTokenAccountBalance", [vault_address])
    return res["value"]  # {amount, decimals, uiAmount, uiAmountString}


def get_slot() -> int:
    return _rpc("getSlot", [])


def decode_raydium_amm_v4(raw: bytes) -> dict:
    """Decode a Raydium AMM v4 pool state (752 bytes, no discriminator).

    Layout: 32 x u64, then u128/u64 swap counters, then pubkeys:
    baseVault @336, quoteVault @368, baseMint @400, quoteMint @432,
    lpMint @464. Verified against the live SOL/USDC pool
    58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2 on 2026-12-11.
    """
    if len(raw) != 752:
        raise ValueError(f"unexpected Raydium AMM state size: {len(raw)}")
    # u64 fields 0..31; tradeFeeNumerator is field 18, Denominator field 19.
    (trade_fee_num, trade_fee_den) = struct.unpack_from("<QQ", raw, 18 * 8)
    return {
        "base_vault": b58encode(raw[336:368]),
        "quote_vault": b58encode(raw[368:400]),
        "base_mint": b58encode(raw[400:432]),
        "quote_mint": b58encode(raw[432:464]),
        "lp_mint": b58encode(raw[464:496]),
        "trade_fee": (trade_fee_num / trade_fee_den
                      if trade_fee_den else None),
    }


def verify_pool(address: str, base_price_usd: float | None = None,
                quote_price_usd: float | None = None) -> dict:
    """Full onchain verification of one pool address.

    Returns the owner program / DEX name, and for Raydium AMM v4 pools the
    real vault reserves + the onchain-implied price, so the UI can show
    whether CoinGecko's numbers match the chain.
    """
    info = get_account_info(address)
    if info is None:
        return {"address": address, "exists": False}
    out = {
        "address": address,
        "exists": True,
        "owner_program": info["owner"],
        "dex": DEX_PROGRAMS.get(info["owner"], "Unknown program"),
        "account_data_len": info["data_len"],
        "lamports": info["lamports"],
    }
    if info["owner"] == "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8":
        try:
            decoded = decode_raydium_amm_v4(info["data"])
            out.update(decoded)
            base_bal = get_token_balance(decoded["base_vault"])
            quote_bal = get_token_balance(decoded["quote_vault"])
            out["base_reserve"] = base_bal.get("uiAmount")
            out["quote_reserve"] = quote_bal.get("uiAmount")
            out["base_decimals"] = base_bal.get("decimals")
            out["quote_decimals"] = quote_bal.get("decimals")
            if base_bal.get("uiAmount") and quote_bal.get("uiAmount"):
                out["onchain_price"] = (quote_bal["uiAmount"]
                                        / base_bal["uiAmount"])
                reserve_usd = 0.0
                if base_price_usd:
                    reserve_usd += base_bal["uiAmount"] * base_price_usd
                if quote_price_usd:
                    reserve_usd += quote_bal["uiAmount"] * quote_price_usd
                out["onchain_reserve_usd"] = round(reserve_usd, 2)
        except Exception as e:  # decode/RPC failure must not kill the page
            out["vault_error"] = str(e)
    return out
