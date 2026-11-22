// Capture Screener responses for offline replay testing of the Python data layer.
//
// Usage: open https://www.screener.in/ in a browser, open DevTools console, paste
// this file, then run:   await qisCapture(["TCS","HDFCBANK"])   (downloads a JSON)
//
// It mirrors qis_data/pipeline.py request-for-request:
//   page /company/{SYM}/consolidated/ (standalone page only on 404),
//   allow-listed expandable schedules with Screener's presence-based consolidated flag,
//   nested expandable schedule children (except restricted ones), and the price chart.
// Requests are anonymous (credentials: 'omit') and spaced >= 1.1 s apart.

const QIS_SCHEDULE_PARENTS = {
  "profit-loss": ["Expenses", "Other Income", "Net Profit"],
  "balance-sheet": ["Borrowings", "Other Liabilities", "Fixed Assets", "Other Assets"],
  "cash-flow": ["Cash from Operating Activity", "Cash from Investing Activity", "Cash from Financing Activity"],
};
const QIS_RESTRICTED = new Set(["Other Expenses %"]);
const QIS_CHART = "Price-DMA50-DMA200-Volume", QIS_CHART_DAYS = 3650;

async function qisCapture(symbols, opts = {}) {
  const gap = opts.gapMs || 1100, download = opts.download !== false;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const state = window.__qisCap = { started: new Date().toISOString(), done: [], current: null, responses: [], errors: [] };
  let last = 0;
  async function get(path, kind, symbol) {
    for (let attempt = 1; attempt <= 4; attempt++) {
      const wait = last + gap - Date.now(); if (wait > 0) await sleep(wait);
      last = Date.now();
      const fetched_at = new Date().toISOString().replace(/\.\d+Z$/, "+00:00");
      let rec;
      try {
        const r = await fetch(path, { credentials: "omit" });
        rec = { url: new URL(path, location.origin).href, final_url: r.url, status: r.status,
                body: await r.text(), fetched_at, kind, symbol, attempt };
      } catch (e) {
        rec = { url: new URL(path, location.origin).href, status: 0, body: "", fetched_at, kind, symbol, attempt, error: String(e) };
      }
      if (rec.status === 0 || [429, 500, 502, 503, 504].includes(rec.status)) {
        if (attempt < 4) { await sleep(2000 * 2 ** (attempt - 1)); continue; }
      }
      state.responses.push(rec);
      return rec;
    }
  }
  for (const sym of symbols) {
    state.current = sym;
    const enc = encodeURIComponent(sym);
    let consolidatedPage = true;
    let pg = await get(`/company/${enc}/consolidated/`, "page", sym);
    if (pg.status === 404) { consolidatedPage = false; pg = await get(`/company/${enc}/`, "page", sym); }
    if (pg.status !== 200) { state.errors.push([sym, "page " + pg.status]); state.done.push(sym); continue; }
    const d = new DOMParser().parseFromString(pg.body, "text/html");
    const ci = d.querySelector("#company-info");
    if (!ci) { state.errors.push([sym, "no #company-info"]); state.done.push(sym); continue; }
    // stale consolidated data (latest annual year older than current year − 2): use standalone page
    const lastFy = (doc) => { const ys = [...doc.querySelectorAll("#profit-loss table thead th")].map(th => (th.textContent.match(/(\d{4})/) || [])[1]).filter(Boolean).map(Number); return ys.length ? Math.max(...ys) : 0; };
    let doc = d, ciEl = ci;
    if (consolidatedPage && lastFy(d) < new Date().getUTCFullYear() - 2) {
      const sp = await get(`/company/${enc}/`, "page", sym);
      if (sp.status === 200) { const d2 = new DOMParser().parseFromString(sp.body, "text/html");
        if (d2.querySelector("#company-info") && lastFy(d2) > lastFy(d)) { doc = d2; ciEl = d2.querySelector("#company-info"); consolidatedPage = false; } }
    }
    const id = ciEl.dataset.companyId;
    const cons = consolidatedPage && (ciEl.dataset.consolidated || "").toLowerCase() === "true";
    const queue = [];
    for (const sec of Object.keys(QIS_SCHEDULE_PARENTS)) {
      doc.querySelectorAll(`#${sec} button[onclick*="showSchedule"]`).forEach(b => {
        const m = (b.getAttribute("onclick") || "").match(/showSchedule\(\s*['"](.+?)['"]\s*,\s*['"](.+?)['"]/);
        if (m && m[2] === sec && QIS_SCHEDULE_PARENTS[sec].includes(m[1]) && !queue.some(q => q[0] === m[1] && q[1] === sec)) queue.push([m[1], sec]);
      });
    }
    const seen = new Set();
    while (queue.length) {
      const [parent, sec] = queue.shift();
      if (seen.has(parent + "|" + sec)) continue; seen.add(parent + "|" + sec);
      let q = `parent=${encodeURIComponent(parent)}&section=${sec}`; if (cons) q += "&consolidated=";
      const r = await get(`/api/company/${id}/schedules/?${q}`, "schedule", sym);
      if (r.status !== 200) continue;
      try {
        const js = JSON.parse(r.body);
        for (const [child, v] of Object.entries(js)) if (v && typeof v === "object" && v.isExpandable && !QIS_RESTRICTED.has(child)) queue.push([child, sec]);
      } catch (e) { /* invalid JSON is recorded as-is */ }
    }
    await get(`/api/company/${id}/chart/?q=${QIS_CHART}&days=${QIS_CHART_DAYS}`, "chart", sym);
    state.done.push(sym);
  }
  state.current = null;
  const out = { captured_at: new Date().toISOString().replace(/\.\d+Z$/, "+00:00"), user_agent: navigator.userAgent,
                note: "Anonymous capture (credentials omitted) for qis_data replay tests", symbols, responses: state.responses };
  state.finished = out.captured_at;
  if (download) {
    const blob = new Blob([JSON.stringify(out)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = opts.filename || `screener_capture_${out.captured_at.slice(0, 10)}.json`;
    document.body.appendChild(a); a.click(); a.remove();
  }
  window.__qisCaptureResult = out;
  return { n_responses: out.responses.length, errors: state.errors };
}
