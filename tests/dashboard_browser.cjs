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
    const change = daily.find(r => r.source === "CC Portal Products" && r.product_id === "2026.0001");
    assert.ok(change);
    await checkDocuments(page.locator('[data-event="' + change.id + '"]'));
    await view("history#event-" + change.id);
    await checkDocuments(page.locator("#results article.linked"));
  }
  await view("watchlist");
  await count(data.inventory.filter(r => r.status !== "Archived").length);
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
    await page.getByLabel("Product registry").selectOption("CC Portal Products");
    const listing = page.locator("#competitors details.pc-record").filter({hasText:"Juniper router"});
    await listing.locator("summary").first().click();
    await checkDocuments(listing);
    await button("Changes");
  }
  for (const width of [320,390,768,1440]) {
    await page.setViewportSize({width,height:900});
    for (const tab of ["today","watchlist","competitors","history"]) {
      await view(tab);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, tab);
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
