// Read a generated dashboard without using the network.
// Usage: node tests/dashboard_browser.cjs [path/to/cc_dashboard.html]
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

async function check(browser, file, fixture) {
  const html = fs.readFileSync(file, "utf8");
  const data = JSON.parse(html.match(/id="pulse-data">([\s\S]*?)<\/script>/)[1]);
  const page = await browser.newPage();
  const errors = [];
  const url = pathToFileURL(file).href;
  const click = selector => page.locator(selector).click();
  const view = tab => page.goto(url + "?tab=" + tab);
  const count = async n => assert.match(await page.innerText("#results-heading"), new RegExp("^" + n + " "));
  page.setDefaultTimeout(5000);
  page.on("pageerror", error => errors.push(error.message));
  await page.route(/^https?:/, route => route.abort());
  await view("today");
  assert.deepEqual(await page.locator("#region-tabs a").allTextContents(),
    ["Today", "Cisco Watchlist", "Competitors", "Activity"]);
  const daily = data.events.filter(r => r.date === data.as_of);
  assert.equal(await page.locator("[data-event]").count(), daily.length);
  assert.equal(await page.isVisible("#catalog-warning"), Boolean(data.catalog_unavailable));
  if (fixture) {
    assert.match(await page.innerText("#nato-warning"), /Overdue/);
    assert.doesNotMatch(await page.innerText("#latest"), /Partial coverage|\/node\/26007/);
    assert.match(await page.innerText("#sec-agency-news"), /Published 2026-12-23/);
    await page.getByRole("button", {name:"Source dates", exact:true}).click();
    assert.match(await page.innerText("#sources-overlay"), /CCTL Labs\s+2026-12-23/);
    await page.keyboard.press("Escape");
    await page.locator('.stat[data-source="cc-portal"]').hover();
    assert.match(await page.innerText("#daily-kinds"), /1 removed before listed archive date/);
    assert.match(await page.innerText("#daily-kinds"), /1 removed on or after listed archive date/);
    await checkTodayNavigation(page, view, daily.length);
    const change = daily.find(r => r.source === "CC Portal Products" && r.product_id === "2026.0001");
    assert.ok(change);
    await checkDocuments(page.locator('[data-event="' + change.id + '"]'));
    await view("history#event-" + change.id);
    await checkDocuments(page.locator("#results article.linked"));
  }
  await view("watchlist");
  await count(data.inventory.filter(r => r.status !== "Archived").length);
  if (fixture) {
    await view("watchlist&subset=current&q=maintenance");
    await count(1);
    assert.match(await page.innerText("#results"), /Listed sunset passed 2026-05-21 · Maintenance on file/);
    await view("watchlist&subset=current");
  }
  await click('#sections [href*="subset=all"]');
  await count(data.inventory.length);
  if (await page.isVisible("#next")) {
    await click("#next");
    await page.reload();
    assert.match(await page.innerText("#results-heading"), /Page 2 /);
  }
  await view("nato");
  await count(data.inventory.filter(r => r.source.startsWith("NATO")).length);
  await view("milestones");
  await count(data.milestones.length);
  await click("#date-options button:first-child");
  await count(data.milestones.filter(r => r.days >= 0 && r.days <= 30).length);
  await view("trends&period=all");
  await count(data.events.length);
  for (const [name, areas] of [["International", ["intl","eu"]], ["EUCC / ENISA", ["eu"]], ["US", ["us"]]]) {
    await page.locator("#areas").getByRole("button", {name, exact:true}).click();
    await count(data.events.filter(r => areas.includes(data.areas[r.source])).length);
  }
  if (data.events.length) {
    const id = data.events.at(-1).id;
    await view("history#event-" + id);
    assert.equal(await page.locator("#results article.linked").getAttribute("id"), "event-" + id);
  }
  await view("competitors");
  const button = name => page.locator("#competitors").getByRole("button", {name,exact:true}).click();
  await button("Edit watchlist");
  await button("Restore defaults");
  await button("Done");
  const catalogTabs = ["Current products","Protection Profiles","Upcoming dates"];
  for (const name of data.catalog_unavailable ? ["Changes"] : [...catalogTabs,"Changes"]) {
    await button(name);
    assert.equal(await page.locator('.pc-tabs button[aria-pressed="true"]').innerText(), name);
  }
  if (fixture) {
    await button("Current products");
    const gateway = page.locator("#competitors details.pc-record summary").filter({hasText:"Gateway"});
    assert.match(await gateway.innerText(), /Certified/i);
    assert.match(await gateway.innerText(), /Listed sunset passed 2026-06-22 · Maintenance on file/);
    await page.getByLabel("Product registry").selectOption("CC Portal Products");
    const listing = page.locator("#competitors details.pc-record").filter({hasText:"Juniper router"});
    await listing.locator("summary").first().click();
    await checkDocuments(listing);
    await button("Changes");
  }
  for (const [width,rows] of [[320,4],[390,3],[600,2],[768,1],[1440,1]]) {
    await page.setViewportSize({width,height:900});
    for (const tab of ["today","watchlist","competitors","history"]) {
      await view(tab);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, tab);
      if (tab === "today") await checkTodayLayout(page, width, rows);
    }
  }
  if (fixture) {
    const unavailable = pathToFileURL(path.join(path.dirname(file),"unavailable","cc_dashboard.html")).href;
    await page.goto(unavailable);
    assert.ok(await page.isVisible("#catalog-warning"));
    assert.match(await page.innerText("#nato-warning"), /Capture age unknown/);
    assert.doesNotMatch(await page.innerText("#nato-warning"), /Overdue|2026-02-30/i);
    assert.equal(await page.locator("[data-event]").count(), daily.length);
    await page.evaluate(() => localStorage.setItem("cc-view-competitor-settings",
      JSON.stringify({view:"Current products", pQuery:"stale product search"})));
    await page.goto(unavailable + "?tab=competitors");
    assert.ok(await page.isVisible("#competitor-warning"));
    for (const name of catalogTabs) {
      assert.ok(await page.getByRole("button", {name,exact:true}).isDisabled());
    }
    assert.equal(await page.innerText('.pc-tabs button[aria-pressed="true"]'), "Changes");
    assert.ok(await page.locator("#competitors .pc-record").count() > 0);
    assert.doesNotMatch(await page.innerText("#competitors"), /0 certified · 0 in progress/);
  }
  assert.deepEqual(errors, []);
  console.log("Dashboard browser checks passed.");
}

async function checkTodayLayout(page, width, rows) {
  const boxes = await page.locator("#latest .trend-bar .stat:visible").evaluateAll(items => items.map(item => ({
    id:item.dataset.source, top:item.getBoundingClientRect().top, clipped:item.scrollWidth > item.clientWidth
  })));
  assert.deepEqual(boxes.map(b => b.id), [
    "all","niap","csfc-all","agency-news","cc-portal","eucc",
    "nato","nd-itc","standards","cctl","cc-crypto","alerts"
  ]);
  assert.equal(new Set(boxes.map(b => b.top)).size, rows, "Today rows at " + width + "px");
  assert.deepEqual(boxes.filter(b => b.clipped), [], "Clipped source labels at " + width + "px");
}

async function checkTodayNavigation(page, view, total) {
  const tile = key => page.locator('#latest .stat[data-source="' + key + '"]');
  const number = key => tile(key).locator(".stat-num").innerText();
  const cards = () => page.locator("#latest details.card:visible").evaluateAll(items =>
    items.map(item => [item.id, item.open]).sort());
  assert.equal(await number("all"), String(total));
  assert.equal(await number("csfc-all"), "2");
  assert.equal(await number("agency-news"), "1");
  assert.equal(await number("alerts"), "0");
  assert.equal(await number("cc-crypto"), "0");
  assert.equal(await number("cctl"), "—");
  await tile("cctl").hover();
  assert.match(await page.innerText("#daily-kinds"), /CCTL Labs.*2026-12-23/);
  await tile("csfc-all").focus();
  assert.match(await page.innerText("#daily-kinds"), /CSfC.*1 new.*1 updated/);
  await page.keyboard.press("Enter");
  assert.deepEqual(await cards(), [["sec-csfc",true],["sec-csfc-program",true]]);
  assert.match(await page.innerText("#daily-scope"), /2 changes.*CSfC/);
  await tile("alerts").click();
  assert.deepEqual(await cards(), [["sec-alerts",true]]);
  assert.match(await page.innerText("#daily-scope"), /0 priority alerts/);
  await page.locator("#priority-guide summary").click();
  const search = page.getByLabel("Search terms and rules");
  await search.fill("FIPS PUB 203");
  assert.equal(await page.locator(".term-list li:visible").count(), 2);
  await search.fill("post quantum");
  assert.equal(await page.locator(".term-list li:visible").count(), 2);
  await search.fill("MOD_WLAN");
  assert.equal(await page.locator(".term-list li:visible").count(), 1);
  await search.fill("no such keyword");
  assert.match(await page.innerText("#priority-result"), /No matching/);
  await search.fill("");
  assert.match(await page.innerText("#priority-guide"), /Competitor alerts are off/);
  await page.locator("#priority-guide summary").click();
  await page.goBack();
  assert.equal(await tile("csfc-all").getAttribute("aria-current"), "true");
  assert.deepEqual(await cards(), [["sec-csfc",true],["sec-csfc-program",true]]);
  await view("today&group=csfc-program");
  assert.deepEqual(await cards(), [["sec-csfc-program",true]]);
  await tile("all").click();
  await page.click("#hide-empty");
  await page.setViewportSize({width:390, height:844});
  await page.reload();
  assert.ok(await tile("cc-crypto").isHidden());
  assert.ok(await tile("alerts").isVisible());
  assert.ok(await tile("cctl").isVisible());
  await tile("cctl").click();
  assert.deepEqual(await cards(), [["sec-cctl",true]]);
  const focus = await page.locator("#sec-cctl summary:focus").boundingBox();
  assert.ok(focus && focus.y >= 0 && focus.y + focus.height <= page.viewportSize().height);
  assert.match(await page.innerText("#daily-scope"), /Changes unconfirmed.*2026-12-23/);
  const details = await page.innerText("#sec-cctl");
  assert.match(details, /incomplete/i);
  assert.doesNotMatch(details, /No changes|0 changes/i);
  await page.keyboard.press("f");
  assert.ok(await tile("cc-crypto").isVisible());
  await tile("all").click();
  await page.setViewportSize({width:1280, height:720});
}

async function checkDocuments(record) {
  const panel = record.locator(".portal-documents");
  await panel.locator("summary").click();
  const links = await panel.locator("a").evaluateAll(anchors => anchors.map(a => a.href));
  assert.deepEqual(links, ["epfiles/Test%20ST.pdf", "ppfiles/PP.pdf", "ppfiles/PP%20Cert.pdf", "ppfiles/PP%20SD.pdf"]
    .map(file => "https://www.commoncriteriaportal.org/nfs/ccpfiles/files/" + file));
}

(async () => {
  const browser = await chromium.launch({ channel:process.env.CHROME_CHANNEL || undefined });
  try { await check(browser, process.argv[2] || "docs/cc_dashboard.html", process.argv.includes("--fixture")); }
  finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
