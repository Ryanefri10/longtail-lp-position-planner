/* LP Position Planner — frontend. All data flows through the backend
   (/api/*), which talks to CoinGecko + Solana RPC. No wallet, no signing. */
"use strict";

const $ = (id) => document.getElementById(id);
const fmtUSD = (n) => n == null ? "—" : "$" + Number(n).toLocaleString("en-US", { maximumFractionDigits: 2 });
const fmtNum = (n, d = 4) => n == null ? "—" : Number(n).toLocaleString("en-US", { maximumFractionDigits: d });
const fmtPct = (n) => n == null ? "—" : (n >= 0 ? "+" : "") + Number(n).toFixed(2) + "%";

let pools = [];
let selected = null;   // normalized pool object
let onchain = null;
let suppressScroll = false; // true during ?pool= autorun (for screenshots/links)

async function api(path, opts) {
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

/* ---------- health ---------- */
api("/api/health").then((h) => {
  const ok = (v) => typeof v === "string" && v.startsWith("ok");
  $("health").textContent =
    `CoinGecko ${ok(h.coingecko_public) ? "✓" : "✗"} · ` +
    `GeckoTerminal ${ok(h.geckoterminal_pools) ? "✓" : "✗"} · ` +
    `Solana RPC ${ok(h.solana_rpc_status) ? "✓" : "✗"}` +
    (h.coingecko_api_key_set ? " · API key set" : " · no API key (public endpoints)");
}).catch(() => { $("health").textContent = "health check failed"; });

/* ---------- pool list ---------- */
async function loadPools() {
  const tbody = document.querySelector("#pool-table tbody");
  tbody.innerHTML = '<tr><td colspan="7" class="loading">Loading live pools from CoinGecko…</td></tr>';
  try {
    const data = await api("/api/pools");
    pools = data.pools || [];
    $("pools-meta").textContent =
      `${data.count} pools · source: ${data.source} · ${data.live ? "live" : "CACHED SNAPSHOT from " + (data.fetched_at || "unknown") + " — live API unreachable"}`;
    renderPoolTable("");
    const q = new URLSearchParams(location.search);
    const want = q.get("pool");
    if (want) {
      const hit = pools.find((p) => p.address === want);
      if (hit) selectPool(hit, true);
      else loadPoolByAddress(want, true); // not in top list: fetch directly
    }
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7" class="loading">Could not load pools: ${e.message}</td></tr>`;
  }
}

function renderPoolTable(filter) {
  const f = (filter || "").toLowerCase();
  const rows = pools.filter((p) =>
    !f || (p.name || "").toLowerCase().includes(f) ||
    (p.address || "").toLowerCase().includes(f) ||
    (p.dex || "").toLowerCase().includes(f));
  const tbody = document.querySelector("#pool-table tbody");
  tbody.innerHTML = rows.map((p) => {
    const chg = p.price_change_24h_pct;
    return `<tr data-addr="${p.address}" class="${selected && selected.address === p.address ? "selected" : ""}">
      <td><strong>${p.name || "?"}</strong><br><span class="meta">${(p.address || "").slice(0, 8)}…${(p.address || "").slice(-4)}</span></td>
      <td>${p.dex || "?"}</td>
      <td>${fmtUSD(p.base_price_usd)}</td>
      <td>${fmtUSD(p.volume_24h_usd)}</td>
      <td>${fmtUSD(p.tvl_usd)}</td>
      <td>${(p.txns_24h || 0).toLocaleString("en-US")}</td>
      <td class="${chg == null ? "" : chg >= 0 ? "pos" : "neg"}">${chg == null ? "—" : fmtPct(chg)}</td>
    </tr>`;
  }).join("") || (f.length >= 32
    ? `<tr><td colspan="7"><button class="btn" id="load-by-addr">Load pool by address: ${f.slice(0, 12)}…</button></td></tr>`
    : '<tr><td colspan="7" class="loading">No pools match the search.</td></tr>');
  const loadBtn = document.getElementById("load-by-addr");
  if (loadBtn) loadBtn.addEventListener("click", () => loadPoolByAddress(f, false));
  tbody.querySelectorAll("tr[data-addr]").forEach((tr) =>
    tr.addEventListener("click", () => {
      const p = pools.find((x) => x.address === tr.dataset.addr);
      if (p) selectPool(p, false);
    }));
}

$("pool-search").addEventListener("input", (e) => renderPoolTable(e.target.value));
$("refresh-pools").addEventListener("click", loadPools);

/* Load any pool by address, even if it is not in the top-volume list. */
async function loadPoolByAddress(address, autorun) {
  try {
    const data = await api("/api/pool/" + encodeURIComponent(address));
    const pool = data.pool;
    if (!pool || !pool.address) throw new Error("pool not found");
    if (!pools.some((p) => p.address === pool.address)) pools.unshift(pool);
    selectPool(pool, autorun);
  } catch (e) {
    const tbody = document.querySelector("#pool-table tbody");
    tbody.innerHTML = `<tr><td colspan="7" class="loading">Could not load pool ${address}: ${e.message}</td></tr>`;
  }
}

/* ---------- pool detail + onchain ---------- */
async function selectPool(pool, autorun) {
  selected = pool;
  renderPoolTable($("pool-search").value);
  $("pool-detail").hidden = false;
  $("planner").hidden = false;
  $("results").hidden = true;
  document.querySelectorAll(".base-sym").forEach((el) => {
    el.textContent = (pool.name || "").split("/")[0].trim() || "base";
  });
  // default range ±25% around current price
  const price = pool.base_price_usd;
  if (price) {
    $("in-lower").value = (price * 0.75).toFixed(6);
    $("in-upper").value = (price * 1.25).toFixed(6);
  }
  $("pool-summary").innerHTML = `
    <div class="stat"><div class="k">Pool</div><div class="v" style="font-size:15px">${pool.name}</div><div class="s">${pool.dex || "?"} · ${pool.address}</div></div>
    <div class="stat"><div class="k">Price (USD)</div><div class="v">${fmtUSD(price)}</div><div class="s">24h ${fmtPct(pool.price_change_24h_pct)}</div></div>
    <div class="stat"><div class="k">24h volume</div><div class="v">${fmtUSD(pool.volume_24h_usd)}</div><div class="s">${(pool.txns_24h || 0).toLocaleString()} txns / 24h</div></div>
    <div class="stat"><div class="k">TVL (reserve)</div><div class="v">${fmtUSD(pool.tvl_usd)}</div><div class="s">created ${pool.pool_created_at ? pool.pool_created_at.slice(0, 10) : "?"}</div></div>`;
  $("onchain-box").innerHTML = "Verifying pool on Solana RPC…";
  try {
    const data = await api("/api/pool/" + encodeURIComponent(pool.address));
    onchain = data.onchain;
    renderOnchain(data.pool, data.onchain);
  } catch (e) {
    $("onchain-box").innerHTML = `<span class="warn">Onchain verification failed:</span> ${e.message}`;
  }
  if (autorun) {
    suppressScroll = true;
    const q = new URLSearchParams(location.search);
    if (q.get("capital")) $("in-capital").value = q.get("capital");
    if (q.get("low")) $("in-lower").value = q.get("low");
    if (q.get("high")) $("in-upper").value = q.get("high");
    if (q.get("fee")) $("in-fee").value = q.get("fee");
    if (q.get("days")) $("in-days").value = q.get("days");
    if (q.get("expected")) $("in-expected").value = q.get("expected");
    runPlan();
  }
  if (!suppressScroll) $("pool-detail").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderOnchain(pool, oc) {
  const box = $("onchain-box");
  if (!oc || oc.exists === false) {
    box.innerHTML = `<span class="warn">⚠ Pool account not found on Solana.</span> The address may be wrong or the pool may not exist on mainnet.`;
    return;
  }
  if (oc.error) {
    box.innerHTML = `<span class="warn">⚠ Solana RPC unavailable:</span> ${oc.error} — showing CoinGecko data only.`;
    return;
  }
  let html = `<strong>Onchain check (Solana RPC):</strong>
    <span class="ok">✓ account exists</span> ·
    owner program: <code>${oc.owner_program}</code> (${oc.dex}) ·
    account size ${oc.account_data_len} bytes`;
  if (oc.onchain_price != null && pool.base_price_usd) {
    const diff = Math.abs(oc.onchain_price - pool.base_price_usd) / pool.base_price_usd * 100;
    const agree = diff < 2;
    html += `<br>Vault reserves (read from chain): <strong>${fmtNum(oc.base_reserve, 2)} base</strong> + ` +
      `<strong>${fmtNum(oc.quote_reserve, 2)} quote</strong> ≈ ${fmtUSD(oc.onchain_reserve_usd)} · ` +
      `onchain-implied price <strong>${fmtUSD(oc.onchain_price)}</strong> vs CoinGecko ${fmtUSD(pool.base_price_usd)} ` +
      `<span class="${agree ? "ok" : "warn"}">${agree ? "✓ agree (Δ " + diff.toFixed(2) + "%)" : "⚠ differ by " + diff.toFixed(2) + "%"}</span>`;
  } else if (oc.trade_fee != null) {
    html += `<br>Raydium AMM trade fee: ${(oc.trade_fee * 100).toFixed(3)}%`;
  }
  if (oc.vault_error) html += `<br><span class="warn">Vault read failed:</span> ${oc.vault_error}`;
  box.innerHTML = html;
}

/* ---------- planner ---------- */
document.querySelectorAll("[data-range]").forEach((btn) =>
  btn.addEventListener("click", () => {
    if (!selected || !selected.base_price_usd) return;
    const p = selected.base_price_usd;
    const r = btn.dataset.range;
    if (r === "full") {
      $("in-lower").value = (p * 0.01).toFixed(6);
      $("in-upper").value = (p * 100).toFixed(6);
    } else {
      const f = parseFloat(r);
      $("in-lower").value = (p * (1 - f)).toFixed(6);
      $("in-upper").value = (p * (1 + f)).toFixed(6);
    }
  }));

$("plan-form").addEventListener("submit", (e) => { e.preventDefault(); runPlan(); });

async function runPlan() {
  const err = $("form-error");
  err.hidden = true;
  if (!selected) return;
  const body = {
    capital_usd: parseFloat($("in-capital").value),
    price: selected.base_price_usd,
    lower: parseFloat($("in-lower").value),
    upper: parseFloat($("in-upper").value),
    volume_24h_usd: selected.volume_24h_usd,
    tvl_usd: selected.tvl_usd,
    fee_rate: parseFloat($("in-fee").value),
    days: parseFloat($("in-days").value),
    expected_change: parseFloat($("in-expected").value),
  };
  try {
    const res = await api("/api/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    renderResults(res, body);
  } catch (e) {
    err.textContent = "Could not calculate: " + e.message;
    err.hidden = false;
  }
}

function renderResults(res, body) {
  $("results").hidden = false;
  const ex = res.expected;
  const card = (k, v, s, cls) => `<div class="stat"><div class="k">${k}</div><div class="v ${cls || ""}">${v}</div><div class="s">${s}</div></div>`;
  $("headline").innerHTML =
    card("Est. fees (" + res.days + "d)", fmtUSD(ex.fees_usd), "at expected move " + fmtPct(ex.price_change_pct) + " · fee APR " + fmtPct(res.fee_apr_pct)) +
    card("Impermanent loss", fmtUSD(ex.il_usd), ex.il_pct + "% vs HODL", ex.il_usd < 0 ? "neg" : "") +
    card("Net P&L", fmtUSD(ex.net_usd), ex.net_pct + "% on " + fmtUSD(res.capital_usd), ex.net_usd >= 0 ? "pos" : "neg") +
    card("Break-even move", res.breakeven_price_change_pct == null ? "—" : fmtPct(res.breakeven_price_change_pct),
      "smallest price move where fees cover IL") +
    card("Position", fmtUSD(res.capital_usd), fmtNum(res.initial_base, 4) + " base + " + fmtUSD(res.initial_quote) + " quote") +
    card("Liquidity (L)", fmtNum(res.liquidity, 2), "range " + fmtUSD(res.range_lower) + " – " + fmtUSD(res.range_upper));
  document.querySelector("#scenario-table tbody").innerHTML = res.scenarios.map((s) => `
    <tr class="${s.price_change_pct === ex.price_change_pct ? "selected" : ""}">
      <td>${fmtPct(s.price_change_pct)}</td>
      <td>${fmtUSD(s.end_price)}</td>
      <td>${s.in_range ? "✓ in range" : "✗ out of range"}</td>
      <td class="pos">${fmtUSD(s.fees_usd)}</td>
      <td class="neg">${fmtUSD(s.il_usd)} (${s.il_pct}%)</td>
      <td class="${s.net_usd >= 0 ? "pos" : "neg"}"><strong>${fmtUSD(s.net_usd)}</strong></td>
      <td class="${s.net_pct >= 0 ? "pos" : "neg"}">${fmtPct(s.net_pct)}</td>
      <td>${s.base_pct}% base / ${s.quote_pct}% quote</td>
    </tr>`).join("");
  drawChart(res.scenarios);
  if (location.hash) {
    const el = document.querySelector(location.hash);
    if (el) el.scrollIntoView();
  } else if (!suppressScroll) {
    $("results").scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function drawChart(rows) {
  const W = 1000, H = 380, P = 46;
  const xs = rows.map((r) => r.price_change_pct);
  const nets = rows.map((r) => r.net_pct);
  const ils = rows.map((r) => r.il_pct);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  let minY = Math.min(0, ...nets, ...ils), maxY = Math.max(0, ...nets, ...ils);
  const pad = (maxY - minY) * 0.1 || 1;
  minY -= pad; maxY += pad;
  const X = (v) => P + (v - minX) / (maxX - minX) * (W - 2 * P);
  const Y = (v) => H - P - (v - minY) / (maxY - minY) * (H - 2 * P);
  const line = (vals, color, width) =>
    `<polyline points="${vals.map((v, i) => X(xs[i]).toFixed(1) + "," + Y(v).toFixed(1)).join(" ")}" fill="none" stroke="${color}" stroke-width="${width}" stroke-linejoin="round"/>`;
  const dots = (vals, color) =>
    vals.map((v, i) => `<circle cx="${X(xs[i])}" cy="${Y(v)}" r="4" fill="${color}"/>`).join("");
  const gridY = [0, ...new Set([Math.ceil(minY / 5) * 5, Math.floor(maxY / 5) * 5])].filter((v) => v > minY && v < maxY);
  $("chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Net P&L vs price move">
    ${gridY.map((v) => `<line x1="${P}" y1="${Y(v)}" x2="${W - P}" y2="${Y(v)}" stroke="#232a35"/><text x="${P - 6}" y="${Y(v) + 4}" fill="#8a93a3" font-size="12" text-anchor="end">${v}%</text>`).join("")}
    <line x1="${P}" y1="${Y(0)}" x2="${W - P}" y2="${Y(0)}" stroke="#3a4556" stroke-width="1.5"/>
    <line x1="${X(0)}" y1="${P}" x2="${X(0)}" y2="${H - P}" stroke="#3a4556"/>
    ${xs.map((v) => `<text x="${X(v)}" y="${H - P + 20}" fill="#8a93a3" font-size="12" text-anchor="middle">${v > 0 ? "+" : ""}${v}%</text>`).join("")}
    ${line(ils, "#f85149", 2)}${dots(ils, "#f85149")}
    ${line(nets, "#58a6ff", 3)}${dots(nets, "#58a6ff")}
    <text x="${W - P}" y="${Y(nets[nets.length - 1]) - 10}" fill="#58a6ff" font-size="13" text-anchor="end">Net P&amp;L</text>
    <text x="${W - P}" y="${Y(ils[ils.length - 1]) + 18}" fill="#f85149" font-size="13" text-anchor="end">Impermanent loss</text>
  </svg>`;
}

loadPools();
