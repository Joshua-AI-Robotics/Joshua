const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const {setTimeout: delay} = require("node:timers/promises");
const puppeteer = require("puppeteer-core");

test("slow panel polls preserve Stop priority and run-scoped tuning", async t => {
  const browser = await puppeteer.launch({
    executablePath: "/usr/bin/chromium", args: ["--no-sandbox"]
  });
  t.after(() => browser.close());
  const page = await browser.newPage();
  page.setDefaultTimeout(6000);
  const defaults = {min_confidence: 0.5, max_displacement_rad: 0.03};
  const config = {defaults, span: 4, maximum: 60};
  const read = name => fs.readFileSync(path.join(__dirname, name), "utf8");
  const html = read("pan_panel.html").replace("PANEL_CONFIG", JSON.stringify(config));
  const state = {state:"idle", videos:[], duration:60};
  let hold = false, pending, stopped = false, disconnected = false;
  const ids = [];
  await page.setRequestInterception(true);
  page.on("request", async request => {
    const respond = (contentType, body) => request.respond({contentType, body});
    const json = body => respond("application/json", JSON.stringify(body));
    switch (new URL(request.url()).pathname) {
      case "/": return respond("text/html", html);
      case "/tab_capture.js": return respond("text/javascript", read("tab_capture.js"));
      case "/frame.jpg":
        return request.respond({contentType:"image/svg+xml", headers:{"X-Frame-TTL-Ms":"500"},
          body:'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'});
      case "/run": {
        const snapshot = {...state};
        if (disconnected) return;
        if (hold) {
          pending = () => json(snapshot);
          return;
        }
        if (snapshot.state === "running") await delay(680);
        return json(snapshot);
      }
      case "/thresholds":
        ids.push([request.method(), request.headers()["x-run-id"]]);
        if (request.method() === "GET") await delay(1100);
        return json(defaults);
      case "/stop":
        stopped = true;
        state.state = "idle";
        return json(state);
      default: return request.abort();
    }
  });
  await page.goto("http://panel.test/", {waitUntil:"domcontentloaded"});
  await page.waitForSelector("#start:enabled");
  Object.assign(state, {state:"running", run_id:"trial"});
  await page.waitForSelector("#stop:enabled");
  await page.waitForSelector("#restore:enabled");
  await page.click("#restore");
  await page.waitForSelector("#restore:enabled");
  assert.ok(ids.some(([method]) => method === "POST"));
  assert.ok(ids.every(([,id]) => id === "trial"));
  hold = true;
  await page.waitForRequest(req => req.url().endsWith("/run"));
  await page.click("#stop");
  await page.waitForSelector("#start:enabled");
  assert.ok(stopped);
  assert.ok(pending);
  disconnected = true;
  await pending();
  await delay(150);
  assert.equal(await page.$eval("#status", el => el.textContent), "Ready");
  await page.waitForFunction(() => document.querySelector("#status").textContent === "Connection lost");
  await page.waitForSelector("#stop:enabled");
});
