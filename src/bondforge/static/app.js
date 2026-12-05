"use strict";

const el = (id) => document.getElementById(id);
const view = {examples: [], request: null, quote: null, busy: false, selected: 0};
const numeric = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 2, minimumFractionDigits: 2});
const dayCounts = {ACT_360: "Act/360", ACT_365F: "Act/365F", ACT_ACT_ISDA: "Act/Act ISDA",
  ACT_ACT_ICMA: "Act/Act ICMA", "30E_360": "30E/360", "30E_360_ISDA": "30E/360 ISDA"};
const states = {ENTITLED: "Entitled", EX_COUPON: "Ex-coupon", PAID: "Paid"};
function fmt(value, digits = 6) {
  if (value == null) return "—";
  const number = Number(value);
  if (Number.isFinite(number)) return Math.abs(number) < 1e12 ? number.toFixed(digits) : number.toExponential(3);
  const [mantissa, exponent] = String(value).split(/[eE]/);
  return exponent ? Number(mantissa).toFixed(3) + "e" + exponent : "—";
}
const amount = (value) => value != null && Math.abs(Number(value)) < 1e12
  ? numeric.format(Number(value)) : fmt(value, 2);
const signed = (value, decimals = 0) => (Number.isFinite(value) && value > 0 ? "+" : "") + fmt(value, decimals);
const write = (id, text) => { el(id).textContent = text; };
function note(id, text) {
  write(id, text);
  el(id).hidden = !text;
}
const node = (type, text) => {
  const element = document.createElement(type);
  if (text !== undefined) element.textContent = text;
  return element;
};

async function fetchJson(path, body) {
  const response = await fetch(path, body === undefined ? undefined : {
    method: "POST", headers: {"Content-Type": "application/json"}, body
  });
  if (!response.ok && !response.headers.get("Content-Type")?.includes("application/json")) {
    throw Error("The engine returned HTTP " + response.status + ". Try again.");
  }
  const data = await response.json();
  if (!response.ok) {
    const detail = data.error;
    throw Error(detail ? detail.code + " · " + detail.message : "Quote request failed.");
  }
  return data;
}

function setBusy(busy) {
  view.busy = busy;
  el("run").disabled = busy || !view.request;
  el("run-json").disabled = busy;
  el("fixture").disabled = busy || !view.examples.length;
  el("replay").disabled = busy || !view.quote;
  el("download").disabled = busy || !view.quote;
  el("import-receipt").disabled = busy;
}

function setError(error) {
  write("input-error", error || "");
  el("input-error").hidden = !error;
}

function syncInputs(request) {
  const options = request.pricing || {};
  el("trade-date").value = request.tradeDate || request.market.asOf;
  el("settlement").value = request.settlementDate || "";
  el("model").value = options.model || "CURVE";
  el("pricing-input").value = el("model").value === "YIELD" ? options.yield ?? "0.07" : options.zSpreadBps ?? "0";
  syncLabel();
  el("request-json").value = JSON.stringify(request, null, 2);
}

function syncLabel() {
  write("model-label", el("model").value === "YIELD" ? "Yield (decimal)" : "Z-spread (bp)");
}

function formRequest() {
  const request = {...view.request};
  request.tradeDate = el("trade-date").value;
  if (el("settlement").value) request.settlementDate = el("settlement").value;
  else delete request.settlementDate;
  const option = {...request.pricing};
  const mode = el("model").value;
  option.model = mode;
  if (mode === "YIELD") {
    option.yield = el("pricing-input").value.trim();
    option.keyRates = false;
    delete option.zSpreadBps;
  } else {
    option.zSpreadBps = el("pricing-input").value.trim();
    if (view.request.pricing?.model === "YIELD") option.keyRates = true;
    delete option.yield;
  }
  request.pricing = option;
  return JSON.stringify(request);
}

async function runQuote(raw) {
  if (view.busy) return;
  setError(null);
  setBusy(true);
  try {
    const quote = await fetchJson("/api/v1/quote", raw);
    view.quote = quote;
    view.request = quote.audit.request;
    syncInputs(view.request);
    renderQuote();
  } catch (error) {
    setError(error.message + (view.quote ? " The displayed result is from the last successful quote." : ""));
  } finally {
    setBusy(false);
  }
}

function renderQuote() {
  const quote = view.quote;
  const {price, risk, yieldToMaturity: ytm, audit} = quote;
  const bond = audit.request.bond;
  write("snapshot-id", quote.marketId);
  write("snapshot-date", "AS OF " + quote.marketAsOf);
  write("term-id", quote.instrumentId);
  write("term-coupon", fmt(Number(bond.couponRate) * 100, 3) + "%");
  write("term-daycount", dayCounts[bond.dayCount] || bond.dayCount);
  write("term-stub", bond.stub.toLowerCase().replace(/_/g, " "));
  write("clean", fmt(price.cleanPer100));
  write("dirty", fmt(price.dirtyPer100));
  write("accrued", fmt(price.accruedPer100));
  write("settle-value", "Settlement " + quote.settlementDate);
  write("ytm", ytm.annualRate === null ? "—" : fmt(Number(ytm.annualRate) * 100, 5) + "%");
  write("yield-basis", ytm.basis === "COUPON" ? "Coupon-clock yield" : "Act/365F nominal yield");
  write("dv01", fmt(risk.dv01Per100));
  write("duration", fmt(risk.effectiveDuration, 4));
  write("convexity", fmt(risk.convexity, 4));
  note("risk-note", risk.unavailableReason || "");
  write("elasticity", fmt(quote.demand?.priceElasticity, 4));
  const fit = quote.demand?.fit;
  write("fit-evidence", fit ? "Log-log fit from " + fit.observationCount + " observations · R² " + fmt(fit.rSquared, 4)
    : quote.demand ? "Demand model uses an assumed elasticity." : "No demand model supplied.");
  const keys = el("keys-list");
  keys.textContent = "";
  if (!risk.keyRates.length) addPair(keys, "Key rates", "Unavailable");
  for (const key of risk.keyRates) addPair(keys, key.date, fmt(key.dv01Per100));
  const ex = quote.cashFlows.find((flow) => flow.status === "EX_COUPON");
  const firstFuture = quote.cashFlows.find((flow) => flow.status !== "PAID");
  write("flow-note", ex
    ? "Settlement falls on or after " + ex.exCouponDate + ". The buyer receives any scheduled principal without that coupon."
    : "Coupon and principal are shown in " + quote.currency + ". The next payment is " + firstFuture.paymentDate + ".");
  renderFlows();
  write("quote-id", audit.quoteId);
  write("result-id", audit.resultDigest);
  write("verify-status", "Replays compare the exact exported result and inputs.");
  delete el("verify-status").dataset.verified;
  view.selected = Math.max(0, quote.scenarios.findIndex((item) => item.shockBps === "0"));
  el("shock-index").max = Math.max(0, quote.scenarios.length - 1);
  el("shock-index").value = view.selected;
  el("shock-index").disabled = quote.scenarios.length < 2;
  renderScenario();
}

function addPair(parent, label, value) {
  const pair = node("div");
  pair.append(node("dt", label), node("dd", value));
  parent.append(pair);
}

function renderFlows() {
  if (!view.quote) return;
  const visible = view.quote.cashFlows.filter((flow) => flow.status !== "PAID" || el("paid-toggle").checked);
  const fragment = document.createDocumentFragment();
  for (const flow of visible) {
    const row = node("tr");
    const dates = node("td");
    const detail = node("details");
    detail.append(node("summary", flow.paymentDate), node("p", "Accrual " + flow.accrualStart + " → " + flow.accrualEnd));
    for (const reference of flow.referencePeriods) {
      detail.append(node("p", "Reference " + reference.start + " → " + reference.end));
    }
    detail.append(node("p", "Scheduled coupon " + amount(flow.scheduledCoupon)));
    detail.append(node("p", "Accrued amount " + amount(flow.accruedAmount)));
    dates.append(detail);
    const status = node("td");
    const badge = node("span", states[flow.status] || flow.status);
    badge.className = "status " + flow.status.toLowerCase().replace(/_/g, "-");
    status.append(badge);
    row.append(dates, status, node("td", fmt(flow.dayCountFraction)), node("td", amount(flow.entitledCoupon)),
      node("td", amount(flow.entitledPrincipal)), node("td", fmt(flow.pvPer100)));
    fragment.append(row);
  }
  const rows = el("flow-rows");
  rows.textContent = "";
  rows.append(fragment);
}

function renderScenario() {
  const scenario = view.quote?.scenarios[view.selected];
  const shock = scenario ? (Number(scenario.shockBps) > 0 ? "+" : "") + scenario.shockBps : "—";
  write("shock-label", scenario ? shock + " bp" : "—");
  el("shock-index").setAttribute("aria-valuetext", scenario ? shock + " basis points" : "No shocks");
  write("shock-price", scenario ? fmt(scenario.cleanPer100) : "—");
  const delta = scenario?.cleanPer100 == null ? null : Number(scenario.cleanPer100) - Number(view.quote.price.cleanPer100);
  write("shock-delta", delta == null ? "—" : signed(delta, 6));
  write("shock-demand", scenario ? amount(scenario.hypotheticalQuantity) + (scenario.outsideObservedRange ? " *" : "") : "—");
  el("shock-demand").title = scenario?.outsideObservedRange ? "Outside the observed price range" : "";
  note("shock-note", scenario?.error?.message || (scenario?.outsideObservedRange ? "Demand is extrapolated outside the fitted price range." : ""));
  drawChart();
}

function drawChart() {
  const canvas = el("shock-chart");
  const bounds = canvas.getBoundingClientRect();
  const w = bounds.width;
  const h = bounds.height;
  if (!w || !h) return;
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  const context = canvas.getContext("2d");
  if (!context) return;
  context.scale(scale, scale);
  const scenarios = view.quote?.scenarios || [];
  if (!scenarios.length) {
    context.fillStyle = "#9aafbc";
    context.font = "12px system-ui";
    context.fillText("No shocks requested.", 5, 25);
    canvas.setAttribute("aria-label", "No rate shocks requested.");
    return;
  }
  const points = scenarios.map((s, index) => ({index, price: s.cleanPer100 == null ? NaN : Number(s.cleanPer100)}))
    .filter(({price}) => Number.isFinite(price));
  if (!points.length) {
    context.fillStyle = "#9aafbc";
    context.font = "12px system-ui";
    context.fillText("No scenario prices fit the chart scale. See the quote JSON for exact values.", 5, 25, w - 10);
    canvas.setAttribute("aria-label", "Scenario chart unavailable at this scale. Exact prices are in the quote JSON.");
    return;
  }
  const scaleY = Math.max(1, ...points.map(({price}) => Math.abs(price)));
  const values = points.map(({price}) => price / scaleY);
  const shocks = scenarios.map((s) => Number(s.shockBps));
  const high = Math.max(...values);
  const low = Math.min(...values);
  const range = Math.max(high - low, Math.abs(high) * 1e-10, 1e-10);
  const yMax = high + range * .13;
  const yMin = low - range * .13;
  const xStart = w < 370 ? 42 : 50;
  const xEnd = w - 34;
  const yStart = 18;
  const yEnd = h - 25;
  const last = points[points.length - 1];
  const xRange = shocks[shocks.length - 1] - shocks[0];
  const xAt = (i) => xRange ? xStart + ((shocks[i] - shocks[0]) / xRange) * (xEnd - xStart) : (xStart + xEnd) / 2;
  const yAt = (value) => yEnd - ((value - yMin) / (yMax - yMin)) * (yEnd - yStart);
  context.font = "10px ui-monospace, monospace";
  context.fillStyle = "#a7bdc7";
  context.textAlign = "right";
  context.textBaseline = "middle";
  for (let i = 0; i < 5; i += 1) {
    const mid = yMin + (yMax - yMin) * i / 4;
    const y = yAt(mid);
    context.beginPath();
    context.strokeStyle = "#2b3b47";
    context.moveTo(xStart, y);
    context.lineTo(xEnd, y);
    context.stroke();
    context.fillText(fmt(mid * scaleY, 2), xStart - 7, y, xStart - 8);
  }
  context.textAlign = "center";
  const labels = [...new Set([0, Math.floor(shocks.length / 2), shocks.length - 1])];
  for (const i of labels) context.fillText(signed(shocks[i]) + " bp", xAt(i), h - 9);
  context.save();
  context.beginPath();
  context.moveTo(xAt(points[0].index), yEnd);
  for (const [i, value] of values.entries()) context.lineTo(xAt(points[i].index), yAt(value));
  context.lineTo(xAt(last.index), yEnd);
  context.closePath();
  const fill = context.createLinearGradient(0, yStart, 0, yEnd);
  fill.addColorStop(0, "#4ecd9a44");
  fill.addColorStop(1, "#4ecd9a04");
  context.fillStyle = fill;
  context.fill();
  context.restore();
  context.beginPath();
  for (const [i, value] of values.entries()) {
    if (i) context.lineTo(xAt(points[i].index), yAt(value));
    else context.moveTo(xAt(points[i].index), yAt(value));
  }
  context.lineWidth = 2.5;
  context.strokeStyle = "#88ebc1";
  context.stroke();
  const selected = points.find(({index}) => index === view.selected);
  if (selected) {
    const cx = xAt(selected.index);
    const cy = yAt(selected.price / scaleY);
    context.beginPath();
    context.setLineDash([4, 4]);
    context.strokeStyle = "#ffc88795";
    context.lineWidth = 1;
    context.moveTo(cx, yStart);
    context.lineTo(cx, yEnd);
    context.stroke();
    context.setLineDash([]);
    context.beginPath();
    context.arc(cx, cy, 5, 0, Math.PI * 2);
    context.fillStyle = "#ffc887";
    context.fill();
  }
  const first = points[0];
  canvas.setAttribute("aria-label", "Clean price from " + fmt(first.price) + " at " + shocks[first.index]
    + " basis points to " + fmt(last.price) + " at " + shocks[last.index] + " basis points.");
}

function chooseFixture() {
  const fixture = view.examples.find((item) => item.id === el("fixture").value);
  if (!fixture) return;
  view.request = fixture.request;
  write("fixture-description", fixture.description);
  syncInputs(view.request);
  return runQuote(JSON.stringify(view.request));
}

async function verify(raw, fileName = "") {
  if (view.busy) return;
  setBusy(true);
  write("verify-status", "Repricing the saved inputs…");
  try {
    const receipt = await fetchJson("/api/v1/replay", raw);
    el("verify-status").dataset.verified = receipt.verified;
    const result = receipt.verified ? "Verified · exact result digest matched" : "Replay mismatch · inspect the saved quote";
    write("verify-status", fileName ? fileName + " · " + result : result);
  } catch (error) {
    el("verify-status").dataset.verified = "false";
    write("verify-status", error.message);
  } finally {
    setBusy(false);
  }
}

async function importReceipt(event) {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    if (file.size > 2 * 1024 * 1024) throw Error("This file exceeds 2 MiB. Replay it with the CLI.");
    await verify(await file.text(), file.name);
  } catch (error) {
    el("verify-status").dataset.verified = "false";
    write("verify-status", error.message);
  }
}

function download() {
  if (!view.quote) return;
  const blob = new Blob([JSON.stringify(view.quote, null, 2) + "\n"], {type: "application/json"});
  const url = URL.createObjectURL(blob);
  const a = node("a");
  a.href = url;
  a.download = "BondForge-" + view.quote.audit.quoteId.slice(0, 10) + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

el("fixture").addEventListener("change", chooseFixture);
el("quote-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (view.request) runQuote(formRequest());
});
el("model").addEventListener("change", () => {
  syncLabel();
  const yieldRate = view.quote?.yieldToMaturity.annualRate;
  el("pricing-input").value = el("model").value === "YIELD" ? yieldRate || "0.07" : view.request?.pricing?.zSpreadBps || "0";
});
el("run-json").addEventListener("click", () => {
  write("fixture-description", "Custom request from the JSON editor.");
  runQuote(el("request-json").value);
});
el("shock-index").addEventListener("input", (event) => {
  view.selected = Number(event.target.value);
  renderScenario();
});
el("paid-toggle").addEventListener("change", renderFlows);
el("replay").addEventListener("click", () => {
  if (view.quote) return verify(JSON.stringify(view.quote));
});
el("import-receipt").addEventListener("click", () => el("receipt-file").click());
el("receipt-file").addEventListener("change", importReceipt);
el("download").addEventListener("click", download);
new ResizeObserver(drawChart).observe(el("shock-chart").parentElement);

fetchJson("/api/v1/examples").then((examples) => {
  view.examples = examples;
  const select = el("fixture");
  select.textContent = "";
  select.append(...examples.map((fixture) => {
    const item = node("option", fixture.label);
    item.value = fixture.id;
    return item;
  }));
  return chooseFixture();
}).catch((error) => setError(error.message));
fetchJson("/evidence.json").then((evidence) => {
  addPair(el("evidence-list"), "Automated checks", evidence.tests + " passed");
  addPair(el("evidence-list"), "Independent pricing cases", evidence.referenceCases.toLocaleString("en-IN"));
  addPair(el("evidence-list"), "Warm batch kernel", numeric.format(evidence.warmQuotesPerSecond) + " quotes/s");
  addPair(el("evidence-list"), "Deterministic match", evidence.benchmarkQuotes.toLocaleString("en-IN") + " quotes");
  write("bench-note", "Measured locally on seeded inputs. Batch timing excludes HTTP and full audit reports.");
}).catch(() => {});
