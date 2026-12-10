# LP Position Planner — Solana

**Estimate fees vs. impermanent loss before you provide liquidity.**
A simulator for Solana liquidity providers on Raydium, Orca and Meteora:
pick a live pool, set your capital and price range, and see estimated fees,
impermanent loss and net P&L across price scenarios — with the pool verified
against the Solana chain itself.

Built for the **Superteam Earn** hackathon track
[Long Tail: Trading & Financial Markets with Coingecko Data](https://superteam.fun/earn/listing/long-tail-trading-and-financial-markets-with-coingecko-data)
(Coingecko API Hackathon on Solana, build window 1–15 Dec 2026, winners announced 22 Dec 2026).

> Simulator only. Nothing here executes a trade, moves funds, or asks for a
> wallet. Not financial advice.

## Screenshots

![Pool picker — live Solana pools from CoinGecko](screenshots/01-pool-picker.png)

![Plan results — onchain verification, position form, estimated outcome](screenshots/02-plan-results.png)

![Net P&L chart, assumptions, and methodology](screenshots/03-chart.png)

## Quick start

No dependencies. Python 3.10+ only (standard library).

```bash
python3 server.py
# LP Position Planner running at http://127.0.0.1:8080
```

Open <http://127.0.0.1:8080> in your browser. Custom port:

```bash
PORT=9000 python3 server.py
```

Run the unit tests:

```bash
python3 -m unittest test_lp_math -v   # 12 tests, CLMM maths
```

### Optional environment variables (see `.env.example`)

```bash
cp .env.example .env   # then edit; .env is git-ignored, never commit a key
```

| Variable | Required? | Purpose |
|---|---|---|
| `COINGECKO_API_KEY` | No | Unlocks `api.coingecko.com/v3/onchain/*`. Without it the app uses CoinGecko's free GeckoTerminal onchain API (no key) + public `/simple/price`. A free Demo key works. |
| `SOLANA_RPC_URL` | No | Defaults to the public mainnet RPC `https://api.mainnet-beta.solana.com`. |
| `PORT` | No | Defaults to `8080`. |

## How to use

1. **Pick a pool** — live top Solana pools by 24h volume, or paste any pool
   address into the search box (it loads directly, even if it is not in the
   top list).
2. **Check the onchain verification** — the pool account is read from Solana
   RPC: owner program (which DEX owns it) and, for Raydium AMM v4 pools, the
   real vault reserves and the onchain-implied price next to CoinGecko's price.
3. **Set your position** — capital, lower/upper price (quick ranges ±10% /
   ±25% / ±50% / full range), fee tier, holding period, expected price move.
4. **Read the outcome** — estimated fees, impermanent loss, net P&L, break-even
   move, a scenario table (−50% … +100%) and a Net P&L chart.

Deep link (pre-fills a plan, used for the screenshots above):

```
http://127.0.0.1:8080/?pool=58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2&capital=10000&low=44.09&high=73.49&days=30&fee=0.0025&expected=0
```

## How CoinGecko API is used

CoinGecko data is the core of the product — every number on the page comes
from it:

- **Pool discovery** — top Solana pools (price, 24h volume, TVL/reserve,
  24h transactions, 24h change, creation date). With `COINGECKO_API_KEY` set,
  the backend calls `api.coingecko.com/v3/onchain/networks/solana/pools`
  (the onchain endpoints require a key); without a key it calls CoinGecko's
  free GeckoTerminal API `api.geckoterminal.com/api/v2/networks/solana/pools`,
  which serves the same onchain pool data with no key.
- **Single-pool detail** — `…/networks/solana/pools/{address}` for price,
  volume, TVL and token symbols.
- **Spot prices** — public `api.coingecko.com/v3/simple/price`
  (SOL, USDC, …), which needs no key.
- Data is cached server-side for 120 seconds. If the live API is unreachable,
  the app falls back to a labelled cached snapshot
  (`data/sample-pools.json`) instead of showing stale numbers silently.

Data by [CoinGecko](https://www.coingecko.com). This tool is independent and
is not affiliated with CoinGecko.

## How Solana is used

Every pool you open is verified against the Solana chain via the public
JSON-RPC endpoint — read-only, no wallet, no signing, no transactions:

- `getAccountInfo` on the pool address confirms the account exists and which
  DEX program owns it (Raydium AMM v4 `675kPX9…`, Raydium CLMM, Orca
  Whirlpool `whirLbMi…`, Meteora DLMM `LBUZKhRx…`, …).
- For **Raydium AMM v4** pools, the 752-byte pool state is decoded to recover
  the base/quote vault addresses, and `getTokenAccountBalance` reads the real
  onchain reserves. The onchain-implied price (quote reserve ÷ base reserve)
  is shown next to CoinGecko's price — on the SOL/USDC pool they agree to
  within ~0.1%.
- The RPC client retries once and falls back to a second public endpoint
  (`solana-rpc.publicnode.com`) because the public RPC occasionally drops
  connections.

## Methodology

Concentrated-liquidity maths (same formulas as Uniswap v3 / Orca Whirlpool /
Raydium CLMM). Prices are quote-per-base (e.g. USDC per SOL).

- Liquidity `L` is solved from your capital at the current price inside
  `[lower, upper]`; token amounts and position value follow the standard
  `x = L·(1/√P − 1/√Pb)`, `y = L·(√P − √Pa)` relations, with the 100%
  single-asset cases outside the range.
- **Impermanent loss** is exact: position value minus the HODL value of the
  same initial tokens. IL% follows the standard convention (relative to the
  HODL value — e.g. −5.7% at a 2x move for a full-range position; covered
  by `test_full_range_matches_classic_amm_il`).
- **Fees are a conservative baseline, stated in the UI:** your share of pool
  fees is estimated as `capital ÷ pool TVL`, assuming liquidity is uniformly
  distributed and 24h volume stays constant. A concentrated range that stays
  in range typically earns *more* than this. Fees stop accruing once the
  price exits your range (half the period's fees are credited in that case).
- **Break-even** is the smallest price move where fees cover IL.

## Project structure

```
server.py            stdlib-only HTTP server + JSON API (/api/pools, /api/pool/<addr>,
                     /api/prices, /api/plan, /api/health); serves public/
lp_math.py           pure CLMM maths (liquidity, position value, IL, fees, scenarios)
test_lp_math.py      12 unit tests (incl. classic-AMM IL cross-check)
coingecko.py         CoinGecko client (onchain API w/ key, GeckoTerminal w/o key,
                     public /simple/price + /coins/markets)
solana_rpc.py        Solana JSON-RPC client + Raydium AMM v4 state decoder
public/              index.html + app.js + style.css (vanilla JS, inline SVG chart)
data/sample-pools.json  cached pool snapshot used only if the live API is down
screenshots/         01-pool-picker.png, 02-plan-results.png, 03-chart.png
```

## Limitations (honest)

- The fee tier is user-selected (0.01% / 0.05% / 0.25% / 1%) because
  GeckoTerminal's pool data does not expose the pool's fee tier. The app
  defaults to 0.25% for volatile pairs.
- Volume and TVL are a 24h snapshot — real volume changes daily. Re-run the
  plan before committing funds.
- The public Solana RPC is rate-limited; the onchain check degrades gracefully
  (CoinGecko data still shown) if it is unreachable.
- The fee estimate assumes uniform liquidity distribution; it is a
  conservative baseline, not a prediction.

## Submission checklist (for the author)

- [x] Public repo-ready code (no keys committed; `.env.example` provided)
- [x] Live demo app (runs from README, no install step)
- [x] README: setup, `.env.example`, "How CoinGecko API is used",
      "How Solana is used", screenshots, CoinGecko attribution
- [x] Working end-to-end, tested with live data
- [ ] Demo video (max 3 min) — to be recorded
- [ ] Public GitHub repo + submission on Superteam Earn — not done here
      (no push/submit performed from this workspace)
