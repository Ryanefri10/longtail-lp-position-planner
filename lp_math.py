"""Concentrated-liquidity (CLMM) maths for the LP Position Planner.

All prices are quoted as QUOTE per BASE (e.g. USDC per SOL).
All values are in QUOTE currency (USD when the quote token is a stablecoin).

Formulas (Uniswap v3 / Orca Whirlpool / Raydium CLMM style):
  For a position with liquidity L inside a price range [Pa, Pb] and
  current price P (Pa <= P <= Pb):
      x (base tokens)  = L * (1/sqrt(P)  - 1/sqrt(Pb))
      y (quote tokens) = L * (sqrt(P)   - sqrt(Pa))
      V(P)  = x*P + y  = L * (2*sqrt(P) - sqrt(Pa) - P/sqrt(Pb))

  If P >= Pb the position is 100% quote:  V = L * (sqrt(Pb) - sqrt(Pa))
  If P <= Pa the position is 100% base:   V = L * P * (1/sqrt(Pa) - 1/sqrt(Pb))

  HODL value of the same initial tokens at price P':
      V_hodl(P') = x0 * P' + y0   (x0, y0 = initial token amounts)

  Impermanent loss:  IL(P') = V(P') - V_hodl(P')

Fee estimate (conservative baseline, stated as an assumption in the UI):
  daily_pool_fees = volume_24h_usd * fee_rate
  your_daily_fees = daily_pool_fees * (capital_usd / tvl_usd)
  This assumes liquidity is uniformly distributed and 24h volume stays
  constant. A concentrated range that stays in range typically earns MORE
  than this baseline; the estimate is therefore conservative, never
  inflated. Fees stop accruing once the price exits the range.
"""

import math

# Price-change scenarios shown in the table (fraction of current price).
SCENARIOS = [-0.50, -0.25, -0.10, 0.0, 0.10, 0.25, 0.50, 1.00]


def sqrt_price(price: float) -> float:
    return math.sqrt(price)


def liquidity_from_capital(capital_usd: float, p0: float, pa: float, pb: float) -> float:
    """Liquidity L such that the position is worth `capital_usd` at price p0."""
    if not (pa < p0 < pb):
        raise ValueError("current price must be strictly inside [lower, upper]")
    if capital_usd <= 0:
        raise ValueError("capital must be > 0")
    denom = 2 * sqrt_price(p0) - sqrt_price(pa) - p0 / sqrt_price(pb)
    if denom <= 0:
        raise ValueError("invalid price range")
    return capital_usd / denom


def position_amounts(L: float, price: float, pa: float, pb: float):
    """(base_amount, quote_amount) of the position at `price`."""
    sp, spa, spb = sqrt_price(price), sqrt_price(pa), sqrt_price(pb)
    if price >= pb:
        return 0.0, L * (spb - spa)
    if price <= pa:
        return L * (1.0 / spa - 1.0 / spb), 0.0
    return L * (1.0 / sp - 1.0 / spb), L * (sp - spa)


def position_value(L: float, price: float, pa: float, pb: float) -> float:
    x, y = position_amounts(L, price, pa, pb)
    return x * price + y


def hodl_value(x0: float, y0: float, price: float) -> float:
    return x0 * price + y0


def in_range(price: float, pa: float, pb: float) -> bool:
    return pa <= price <= pb


def estimate_fees(capital_usd: float, tvl_usd: float, volume_24h_usd: float,
                  fee_rate: float, days: float,
                  in_range_fraction: float = 1.0) -> float:
    """Conservative fee estimate. See module docstring for the assumption."""
    if tvl_usd <= 0 or volume_24h_usd <= 0 or days <= 0:
        return 0.0
    share = min(capital_usd / tvl_usd, 1.0)
    return volume_24h_usd * fee_rate * share * days * in_range_fraction


def plan(capital_usd: float, p0: float, pa: float, pb: float,
         volume_24h_usd: float, tvl_usd: float, fee_rate: float,
         days: float, expected_change: float = 0.0) -> dict:
    """Full plan for one LP position.

    Returns headline numbers at the expected end price plus one row per
    scenario in SCENARIOS.
    """
    L = liquidity_from_capital(capital_usd, p0, pa, pb)
    x0, y0 = position_amounts(L, p0, pa, pb)
    daily_fees = estimate_fees(capital_usd, tvl_usd, volume_24h_usd,
                               fee_rate, 1.0)

    def scenario_row(change: float) -> dict:
        p1 = p0 * (1.0 + change)
        active = in_range(p1, pa, pb)
        # Fees accrue while in range; if the end price is out of range we
        # assume the position spent roughly half the period in range.
        frac = 1.0 if active else 0.5
        fees = estimate_fees(capital_usd, tvl_usd, volume_24h_usd,
                             fee_rate, days, in_range_fraction=frac)
        v_pos = position_value(L, p1, pa, pb)
        v_hodl = hodl_value(x0, y0, p1)
        il = v_pos - v_hodl
        # IL% follows the standard convention: relative to the HODL value
        # (e.g. -5.7% at a 2x price move for a full-range position).
        il_pct = (il / v_hodl * 100) if v_hodl > 0 else 0.0
        x1, y1 = position_amounts(L, p1, pa, pb)
        net = fees + il
        return {
            "price_change_pct": round(change * 100, 2),
            "end_price": round(p1, 6),
            "in_range": active,
            "fees_usd": round(fees, 2),
            "il_usd": round(il, 2),
            "il_pct": round(il_pct, 2),
            "net_usd": round(net, 2),
            "net_pct": round(net / capital_usd * 100, 2),
            "position_value_usd": round(v_pos, 2),
            "hodl_value_usd": round(v_hodl, 2),
            "base_pct": round(x1 * p1 / v_pos * 100, 1) if v_pos > 0 else 0.0,
            "quote_pct": round(y1 / v_pos * 100, 1) if v_pos > 0 else 0.0,
        }

    rows = [scenario_row(c) for c in SCENARIOS]
    expected = scenario_row(expected_change)
    apr = None
    if days > 0:
        apr = round(daily_fees * 365 / capital_usd * 100, 2)

    # Break-even: smallest |price change| where net P&L crosses zero.
    breakeven = None
    for a, b in zip(rows, rows[1:]):
        if a["net_usd"] == 0:
            breakeven = a["price_change_pct"]
            break
        if (a["net_usd"] < 0 < b["net_usd"]) or (a["net_usd"] > 0 > b["net_usd"]):
            t = abs(a["net_usd"]) / (abs(a["net_usd"]) + abs(b["net_usd"]))
            breakeven = round(a["price_change_pct"] +
                              t * (b["price_change_pct"] - a["price_change_pct"]), 2)
            break

    return {
        "capital_usd": capital_usd,
        "current_price": p0,
        "range_lower": pa,
        "range_upper": pb,
        "fee_rate_pct": round(fee_rate * 100, 3),
        "days": days,
        "liquidity": round(L, 4),
        "initial_base": round(x0, 6),
        "initial_quote": round(y0, 2),
        "daily_fees_usd": round(daily_fees, 2),
        "fee_apr_pct": apr,
        "expected": expected,
        "scenarios": rows,
        "breakeven_price_change_pct": breakeven,
    }
