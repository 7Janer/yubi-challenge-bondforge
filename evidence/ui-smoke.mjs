import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createContext, runInContext } from "node:vm";
import { once } from "node:events";

const root = new URL("../", import.meta.url);
const child = spawn("python", ["-m", "bondforge", "serve", "--port", "0"], {
  cwd: root, stdio: ["ignore", "pipe", "ignore"],
});
const coordinates = (...values) => assert(values.every(Number.isFinite));
let frames = 0;
const drawing = {
  scale: coordinates, fillText: (_, ...points) => coordinates(...points),
  moveTo: coordinates, lineTo: coordinates, arc: coordinates, stroke() { frames += 1; },
  beginPath() {}, closePath() {}, fill() {}, save() {}, restore() {}, setLineDash() {},
  createLinearGradient: (...points) => { coordinates(...points); return {addColorStop() {}}; },
};
class Element {
  constructor(id) { this.id = id; this.children = []; this.dataset = {}; this.events = {}; this.attrs = {}; }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return (this.text ?? "") + this.children.map((child) => child.textContent).join(""); }
  append(...items) { this.children.push(...items.flatMap((item) => item.id === "fragment" ? item.children : [item])); }
  getContext() { return drawing; }
  getBoundingClientRect() { return {width: 580, height: 193}; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(key, callback) { this.events[key] = callback; }
  async emit(key, extra = {}) { await this.events[key]({target: this, preventDefault() {}, ...extra}); }
}
const until = async (predicate) => {
  const deadline = Date.now() + 5000;
  while (!predicate()) {
    assert(Date.now() < deadline, "Expected display update");
    await new Promise((resolve) => setTimeout(resolve, 15));
  }
};
try {
  const [started] = await once(child.stdout, "data");
  const m = String(started).match(/listening at (http:\/\/127\.0\.0\.1:\d+)/);
  assert(m, "Server did not report its address");
  const markup = await readFile(new URL("src/bondforge/static/index.html", root), "utf8");
  const items = new Map([...markup.matchAll(/\bid="([^"]+)"/g)].map((match) => [match[1], new Element(match[1])]));
  const get = (id) => {
    assert(items.has(id), "Missing element: " + id);
    return items.get(id);
  };
  get("fixture").value = "long-first";
  get("shock-chart").parentElement = new Element("chart-wrap");
  const options = {document: {getElementById: get, createElement: (tag) => new Element(tag),
      createDocumentFragment: () => new Element("fragment")},
    window: {devicePixelRatio: 1}, setTimeout, Blob, URL,
    ResizeObserver: class { observe() {} }, fetch: (path, options) => fetch(m[1] + path, options)};
  const body = await readFile(new URL("src/bondforge/static/app.js", root), "utf8");
  const context = createContext(options);
  runInContext("delete Array.prototype.at; delete String.prototype.replaceAll;", context);
  runInContext(body, context, {filename: "app.js"});
  await until(() => get("clean").textContent === "99.876342" && get("run").disabled === false);
  assert(get("flow-rows").children.length > 2);
  assert.match(get("fit-evidence").textContent, /7 observations/);
  assert(frames >= 7);
  get("shock-index").value = "9";
  await get("shock-index").emit("input");
  assert.equal(get("shock-label").textContent, "+100 bp");
  assert(Number(get("shock-delta").textContent) < 0);
  get("fixture").value = "ex-coupon";
  await get("fixture").emit("change");
  assert.match(get("flow-note").textContent, /2026-12-02/);
  assert.equal(get("accrued").textContent, "-0.067623");
  assert.match(get("flow-rows").children[0].textContent, /Ex-coupon/);
  assert.match(get("flow-rows").children[0].textContent, /2,00,000.00/);
  await get("replay").emit("click");
  assert.equal(get("verify-status").dataset.verified, true);
  const original = await readFile(new URL("tests/fixtures/replay-v1.0.0.json", root), "utf8");
  get("receipt-file").files = [{name: "prior-release.json", size: original.length, text: async () => original}];
  await get("receipt-file").emit("change");
  assert.equal(get("verify-status").dataset.verified, true);
  assert.match(get("verify-status").textContent, /prior-release.json/);
  const edited = JSON.parse(original);
  edited.price.cleanPer100 = "100";
  get("receipt-file").files = [{name: "edited.json", size: 1000, text: async () => JSON.stringify(edited)}];
  await get("receipt-file").emit("change");
  assert.equal(get("verify-status").dataset.verified, false);
  get("trade-date").value = "2026-12-10";
  await get("quote-form").emit("submit");
  await until(() => get("input-error").textContent.includes("STALE_MARKET"));
  assert.equal(get("accrued").textContent, "-0.067623");
  get("fixture").value = "excel-price";
  await get("fixture").emit("change");
  assert.equal(get("clean").textContent, "94.634362");
  const edge = JSON.parse(get("request-json").value);
  edge.pricing.yield = "-1.99999999999999999999999";
  edge.pricing.shockBps = [-1, 0, 1];
  get("request-json").value = JSON.stringify(edge);
  await get("run-json").emit("click");
  await until(() => get("risk-note").textContent.includes("compounding floor"));
  get("shock-index").value = "0";
  await get("shock-index").emit("input");
  assert.equal(get("shock-price").textContent, "—");
  assert.match(get("shock-note").textContent, /compounding floor/);
  assert.doesNotMatch(get("clean").textContent, /Infinity|NaN/);
  assert.match(get("evidence-list").textContent, /\d+ passed/);
  console.log("DOM harness passed: fixtures, price chart, shock handling, coupon entitlement, replay, prior receipt import, tamper detection and stale snapshot.");
  console.log("This test exercised the actual HTTP endpoints and JavaScript in a node-based DOM harness.");
} finally {
  child.kill();
}
