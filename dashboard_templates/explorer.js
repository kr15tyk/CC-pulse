  // Included in the dashboard's private script scope with competitors.js.
  const el = id => document.getElementById(id);
  const data = JSON.parse(el("pulse-data").textContent);
  el("pulse-data").remove();
  const tabs = Array.from(document.querySelectorAll("#region-tabs a"));
  const daily = Array.from(el("latest").querySelectorAll("details.card"));
  const form = el("filters");
  const asOf = data.as_of || data.events[0]?.date || new Date().toISOString().slice(0,10);
  const firstDate = data.history_start || data.events.at(-1)?.date || asOf;
  const pageSize = 20;
  let tab, rows, results, page, eventId, hideEmpty, filterKeys, subset, area, recordKey;

  function node(tag, text, cls) {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  }

  // Match only current CC Portal IDs, never a similar NIAP ID or product name.
  // Keep the product-to-profile mapping out of the historical change counts.
  const portalProducts = new Map((data.catalog?.products || [])
    .filter(r => r.source === "CC Portal Products").map(r => [r.product_id, r]));
  function portalDocuments(parent, row) {
    const product = row.source === "CC Portal Products" && portalProducts.get(row.product_id);
    if (!product && row.source !== "CC Portal PPs") return;
    const panel = node("details", null, "portal-documents");
    panel.append(node("summary", "Current CC Portal documents"));
    function pdf(line, title, directory, file) {
      if (typeof file !== "string" || !/^[^/\\:?#%<>\x00-\x1f]+\.pdf$/i.test(file)) return;
      const a = node("a", title + " ↗");
      a.href = "https://www.commoncriteriaportal.org/nfs/ccpfiles/files/" + directory + "/" + encodeURIComponent(file);
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      if (line.querySelector("a")) line.append(" · ");
      line.append(a);
    }
    if (product?.target) {
      const line = node("p");
      pdf(line, "Security Target", "epfiles", product.target);
      if (line.childElementCount) panel.append(line);
    }
    const ids = product ? (product.profile || "").split(", ") : [row.product_id];
    for (const id of new Set(ids)) {
      const files = data.catalog?.portal_profiles?.[id];
      if (!files) continue;
      const line = node("p", "PP " + id + " · ");
      pdf(line, "Protection Profile", "ppfiles", files.profile);
      pdf(line, "PP certificate", "ppfiles", files.certificate);
      pdf(line, "Supporting document", "ppfiles", files.support);
      if (line.childElementCount) panel.append(line);
    }
    if (panel.childElementCount > 1) parent.append(panel);
  }
  const todayRecords = new Map(data.events.filter(r => r.date === asOf).map(r => [r.id, r]));
  for (const item of el("latest").querySelectorAll("[data-event]")) {
    const row = todayRecords.get(item.dataset.event);
    if (row) portalDocuments(item.querySelector("div"), row);
  }

  // Browser storage may be disabled in embedded views.
  function read(key, fallback) {
    try { return JSON.parse(localStorage.getItem("cc-view-" + key)) ?? fallback; }
    catch { return fallback; }
  }
  function save(key, value) {
    try {
      localStorage.setItem("cc-view-" + key, JSON.stringify(value));
      return true;
    } catch { return false; }
  }
  function message(text) {
    el("message").textContent = text;
    el("message").hidden = !text;
  }

  function calendarOffset(date, days) {
    const value = new Date(date + "T00:00:00Z");
    value.setUTCDate(value.getUTCDate() + days);
    return value.toISOString().slice(0,10);
  }
  function interval(filters) {
    if (filters.period === "custom") return [filters.from || firstDate, filters.to || asOf];
    if (!filters.period || filters.period === "all") return [firstDate, asOf];
    return [calendarOffset(asOf, 1 - Number(filters.period)), asOf];
  }
  function contains(value, text) {
    return String(value || "").toLowerCase().includes(text.toLowerCase());
  }
  function join(values) { return values.filter(Boolean).join(" · "); }
  function sunsetNote(row) {
    if (!row.past_sunset || !row.sunset_date) return "";
    return join(["Listed sunset passed " + row.sunset_date,
      row.maintenance_count && "Maintenance on file"]);
  }
  function family(record) {
    if (record.family) return record.family;
    const name = (record.title || "").replace(/^Cisco(?: Systems)?\s+/i, "");
    const known = name.match(/^(Catalyst|Nexus|Meraki|Firepower|Secure Firewall|Secure Client|ASA|ASR|ISR|IOS XR|IOS XE|UCS|Webex|AnyConnect|Identity Services Engine|ISE|SD-WAN|Wireless|[0-9]000 Series)\b/i);
    return known ? (/^firepower$/i.test(known[0]) ? "Firepower" : known[0]) : name.split(/\s+/).slice(0,2).join(" ");
  }
  for (const row of data.inventory) row.family = family(row);
  const nato = data.inventory.filter(row => /^nato/i.test(row.source));
  const natoAge = data.nato_age ? " · " + data.nato_age + " as of " + asOf : "";
  const natoLinks = nato.filter(row => row.url && !row.catalogue_search).length;

  const views = {
    history: ["Activity", "Dates show when CC Pulse recorded each change."],
    watchlist: ["Cisco Watchlist", "Each row represents a source listing. A product can have several CSfC roles and can remain listed after NIAP archives its record."],
    nato: ["Cisco NATO listings", "Last manual capture · " + (data.nato_date || "Unavailable") + natoAge +
      ". Direct product links for " + natoLinks + " of " + nato.length + " listings. Confirm current details in the NATO catalogue."],
    milestones: ["Activity", "Published archive, sunset and expiration dates as of " + asOf + "."],
    "cisco-dates": ["Cisco Watchlist", "Published dates for Cisco products as of " + asOf + "."],
    trends: ["Activity", "Counts use the date CC Pulse detected each change."],
  };
  function isHistory() { return tab === "history" || tab === "trends"; }
  function isDates() { return tab === "milestones" || tab === "cisco-dates"; }
  function isCisco(row) { return row.tags?.includes("cisco"); }
  function inArea(region, selected) {
    return !selected || selected === "today" || selected === region || (selected === "intl" && region === "eu");
  }
  const regions = [["", "All sources"], ["us", "US"], ["intl", "International"], ["eu", "EUCC / ENISA"]];
  const scopeText = {
    intl:"International includes CC Portal, NATO, ND-iTC, CCTL labs and EUCC / ENISA.",
    eu:"Only the EUCC / ENISA feed is selected.",
    us:"US includes NIAP, CSfC, agency news, CNSA / PQC and CC Crypto."
  };
  const ciscoDates = data.milestones.filter(isCisco);
  const inventories = {
    current: data.inventory.filter(r => r.status !== "Archived").sort((a,b) =>
      Number(b.status === "In Progress") - Number(a.status === "In Progress") ||
      (a.deadline || "9999").localeCompare(b.deadline || "9999")),
    archived: data.inventory.filter(r => r.status === "Archived"),
    csfc: data.inventory.filter(r => r.source === "CSfC APL"),
    all: data.inventory
  };

  function createFilter(name, label, type, options) {
    const wrap = node("label", label);
    const field = node(type === "select" ? "select" : "input");
    field.name = name;
    if (type === "select") {
      for (const [value, text] of options) field.add(new Option(text, value));
    } else {
      field.type = type;
      if (type === "date") { field.min = firstDate; field.max = asOf; }
      if (name === "q") field.placeholder = "Product, ID, keyword…";
      if (options?.length) {
        const list = node("datalist");
        list.id = "list-" + name;
        for (const option of options) list.append(new Option(option, option));
        field.setAttribute("list", list.id);
        wrap.append(list);
      }
    }
    wrap.append(field);
    const advanced = ["family","role","profile","lab","version"].includes(name) ||
      (name === "niap_status" && subset !== "csfc") ||
      (isHistory() && ["vendor","kind"].includes(name) && window.matchMedia("(max-width:690px)").matches);
    el(advanced ? "extra-fields" : "fields").append(wrap);
    filterKeys.push(name);
  }

  function createFilters(params) {
    el("fields").replaceChildren();
    // Keep the vendor checkbox registered while rebuilding the filter fields.
    form.querySelector(".actions").prepend(el("exact-vendor"));
    el("extra-fields").replaceChildren();
    el("advanced").open = false;
    filterKeys = [];
    el("exact-vendor").hidden = !isHistory();
    form.elements.exact.checked = false;
    const choices = key => [...new Set(rows.map(row => row[key]).filter(Boolean))].sort();
    const select = (name, label) => createFilter(name, label, "select",
      [["", "All"], ...choices(name).map(value =>
        [value, name === "kind" && value === "evaluation" ? "In evaluation" : value])]);
    createFilter("q", "Search", "search");
    if (isHistory()) {
      createFilter("period", "Date range", "select", [
        ["7","Last 7 days"], ["1","Today"], ["30","Last 30 days"], ["90","Last 90 days"],
        ["365","Last year"], ["custom","Custom dates"], ["all","All history"]
      ]);
      createFilter("from", "From", "date");
      createFilter("to", "Through", "date");
      createFilter("vendor", "Vendor", "search", choices("vendor"));
      filterKeys.push("exact");
      const sources = [...new Set([...choices("scope"), ...choices("source")])];
      createFilter("source", "Source", "select", [["","All"], ...sources.map(name => [name,name])]);
      select("kind", "Change");
      createFilter("tag", "Relevance", "select", [
        ["","All"], ["cisco","Cisco"], ["following","Followed vendors"], ["peers","Other vendors"],
        ["standards","Standards"], ["industry","Industry"], ["shared-cisco","Cisco · shared registries"]
      ]);
    } else if (isDates()) {
      if (tab === "milestones") createFilter("scope", "Date type", "select",
        [["","All"],["cisco","Cisco products"],["profiles","Protection Profiles"]]);
      createFilter("days", "Due within", "select", [
        ["","All dates"], ["0","Today"], ...[7,14,30,60,90].map(day => [String(day), day + " days"])
      ]);
      select("deadline_type", "Milestone");
      select("source", "Source");
      createFilter("vendor", "Vendor", "search", choices("vendor"));
    } else {
      select("family", "Product family");
      if (tab === "watchlist") {
        if (subset !== "csfc") select("source", "Scheme or source");
        if (subset !== "csfc" && subset !== "archived") select("status", "Listing status");
        if (subset !== "archived") select("role", "CSfC role");
        select("niap_status", "NIAP status");
        createFilter("profile", "Protection profile", "search", choices("profile"));
        select("lab", "Lab");
      }
      createFilter("version", "Version", "search", choices("version"));
    }
    for (const name of filterKeys) {
      const field = form.elements.namedItem(name);
      if (!params.has(name)) continue;
      // Preserve links and preferences created before agency feeds were separated.
      let value = name === "source" ? params.get(name).replace(/^CSfC Feed · /, "") : params.get(name);
      if (name === "family" && /^firepower$/i.test(value)) value = "Firepower";
      if (field.type === "checkbox") {
        field.checked = value === "1";
        continue;
      }
      // Keep shared filters meaningful even if the value has aged out.
      if (field.tagName === "SELECT" && !Array.from(field.options).some(opt => opt.value === value)) {
        if (["days", "period", "tag"].includes(name)) continue;
        field.add(new Option(value, value));
      }
      field.value = value;
      if (value && field.closest("#extra-fields")) el("advanced").open = true;
    }
    const vendorField = form.elements.namedItem("vendor");
    const exact = el("exact-vendor");
    if (vendorField?.closest("#extra-fields")) {
      el("extra-fields").append(exact);
      if (form.elements.exact.checked) el("advanced").open = true;
    }
    el("advanced").hidden = !el("extra-fields").childElementCount;
    el("forget").hidden = !read(tab, "");
    if (tab === "trends" && !params.has("period")) form.elements.period.value = "30";
  }

  function getFilters() {
    const filters = {};
    if (tab === "watchlist") filters.subset = subset;
    if (area) filters.area = area;
    if (recordKey) filters.record = recordKey;
    for (const name of filterKeys) {
      const field = form.elements.namedItem(name);
      if (field.type === "checkbox" && !field.checked) continue;
      if (name === "from" || name === "to") {
        field.parentElement.hidden = filters.period !== "custom";
        if (field.parentElement.hidden) continue;
      }
      if (field.value.trim()) filters[name] = field.value.trim();
    }
    return filters;
  }

  function isPeer(row) {
    return row.vendor && !/^cisco\b/i.test(row.vendor) && !/^(unknown|n\/a)$/i.test(row.vendor);
  }
  // Only build a row's searchable text if it passes the cheaper filters.
  // Reuse it while typing, switching tabs or changing the date range.
  const searchIndex = new WeakMap();
  function searchable(row) {
    if (!searchIndex.has(row)) {
      const text = join([row.title, row.vendor, row.product_id, row.profile, row.source,
        row.kind, row.detail, row.version, row.status, row.family, row.lab, row.before,
        row.after, row.deadline, row.deadline_type, row.certified, row.scope, row.role,
        row.vid, row.vid && "VID " + row.vid, row.niap_status, row.csfc_status, row.csfc_date,
        row.compliance, row.notes, sunsetNote(row)]);
      searchIndex.set(row, text.toLowerCase());
    }
    return searchIndex.get(row);
  }
  function matches(row, filters, start, end, terms) {
    if (isHistory() && (row.date < start || row.date > end)) return false;
    if (area && !inArea(data.areas[row.source], area)) return false;
    if (filters.scope && (filters.scope === "cisco") !== Boolean(isCisco(row))) return false;
    if (filters.record && identity(row) !== filters.record) return false;
    if (filters.tag === "peers") { if (!isPeer(row)) return false; }
    else if (filters.tag === "following") { if (!competitors.isFollowed(row)) return false; }
    else if (filters.tag === "shared-cisco") {
      if (!isCisco(row) || !["NIAP PCL","CSfC APL","CC Portal Products"].includes(row.source)) return false;
    } else if (filters.tag && !row.tags?.includes(filters.tag)) return false;
    if (filters.source && row.source !== filters.source && !(isHistory() && row.scope === filters.source)) return false;
    for (const key of ["kind","family","lab","deadline_type","status","role","niap_status"]) {
      if (filters[key] && row[key] !== filters[key]) return false;
    }
    if (filters.version && !contains(row.version || row.title, filters.version)) return false;
    if (filters.profile && !contains(row.profile, filters.profile)) return false;
    if (filters.vendor && (filters.exact ? row.vendor !== filters.vendor : !contains(row.vendor, filters.vendor))) return false;
    if (terms.length) {
      const haystack = searchable(row);
      if (!terms.every(word => haystack.includes(word))) return false;
    }
    return true;
  }

  function makeURL(selectedTab, filters = {}, id = "") {
    const url = new URL(location.href);
    url.search = new URLSearchParams({tab: selectedTab, ...filters});
    url.hash = id ? "event-" + id : "";
    return url;
  }
  function identity(row) {
    return JSON.stringify([row.source, String(row.product_id || row.vid ||
      (row.catalogue_search ? row.title : row.url || row.title)), row.role || ""]);
  }
  function showActivity({period, source, vendor, area:group}) {
    const filters = {period};
    if (source && source !== "All") filters.source = source;
    if (vendor === "Cisco shared") filters.tag = "shared-cisco";
    if (group === "EUCC / ENISA") filters.area = "eu";
    navigate(makeURL("history", filters));
    el("region-tabs").scrollIntoView({block:"nearest"});
  }
  function navigate(url) {
    // Local file previews and some embedded browsers restrict History API calls.
    try { history.pushState(null, "", url); }
    catch { location.assign(url); return false; }
    route();
    return true;
  }
  function updateURL(url) {
    try { history.replaceState(null, "", url); }
    catch { /* Keep the controls usable when the address can't be updated. */ }
  }
  async function copy(url) {
    if (location.protocol === "file:") {
      const local = new URL(url);
      url = el("dashboard-home").href + local.search + local.hash;
    }
    try {
      await navigator.clipboard.writeText(url);
      message("Link copied.");
    } catch { window.prompt("Copy this link", url); }
  }
  function download() {
    const fields = isHistory()
      ? ["date","source","scope","kind","title","vendor","product_id","vid","role","version","profile","before","after","detail","url","related_url","tags","id","archive_date","archive_timing","sunset_date","past_sunset","maintenance_count"]
      : ["source","title","family","version","status","vendor","product_id","vid","niap_status","csfc_status","role","csfc_date","lab","compliance","notes","profile","certified","deadline_type","deadline","days","detail","url","csfc_url","sunset_date","past_sunset","maintenance_count"];
    function quote(input) {
      let text = Array.isArray(input) ? input.join(" | ") : String(input ?? "");
      if (/^\s*[=+@\-]/.test(text)) text = "'" + text;
      return '"' + text.replace(/"/g, '""') + '"';
    }
    const lines = [fields.join(","), ...results.map(row => fields.map(key => quote(row[key])).join(","))];
    const link = node("a");
    link.download = "CC-Pulse-" + tab + "-" + asOf + ".csv";
    link.href = URL.createObjectURL(new Blob(["\ufeff",lines.join("\r\n")], {type:"text/csv;charset=utf-8"}));
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function entry(row) {
    const article = node("article", null, "record");
    const body = node("div");
    const label = isHistory() ? row.kind : isDates() ? row.deadline_type : row.status;
    const tone = /^(new|added|listed|certified|reactivated|evaluation)$/i.test(label) ? "new" :
      /^(removed|archived|deactivated)$/i.test(label) ? "removed" : "updated";
    const displayLabel = label === "evaluation" ? "In evaluation" : String(label || "Listing").replaceAll("_"," ");
    article.append(node("span", displayLabel, "tl-badge " + tone), body);
    const component = row.source === "CSfC APL";
    const source = component ? "CSfC Components List" : row.source;
    body.append(node("small", join([source, row.vendor, row.vid && "VID " + row.vid,
      row.product_id && row.product_id !== row.vid && "ID " + row.product_id])));
    if (row.url) {
      if (row.catalogue_search) body.append(node("strong", row.title));
      const a = node("a", row.catalogue_search ? "Search NATO catalogue" : row.title);
      a.href = row.url;
      a.target = "_blank";
      a.rel = "noopener";
      body.append(a);
    } else body.append(node("strong", row.title));
    if (!isHistory()) {
      if (row.csfc_status) {
        const text = join(["CSfC " + row.csfc_status, row.role, "NIAP " + (row.niap_status || "status unavailable")]);
        body.append(node("p", text, "delta"));
      }
      const info = join([
        row.version && (component ? "Software " : "Version ") + row.version, row.lab && "Lab · " + row.lab,
        row.profile, row.csfc_date && "NIAP date on CSfC list " + row.csfc_date,
        row.certified && row.certified !== row.csfc_date && "Certified " + row.certified,
        sunsetNote(row) || (row.deadline && (row.deadline_type || "Due") + " " + row.deadline)
      ]);
      if (info) body.append(node("p", info));
    }
    if (row.related_url) {
      const report = node("a", "CC Portal report");
      report.href = row.related_url;
      report.target = "_blank";
      report.rel = "noopener";
      body.append(report);
    }
    if (isHistory() && row.profile) body.append(node("p", "Profile · " + row.profile));
    if (row.detail && (isHistory() || (!component && row.detail !== join([row.status,row.lab])))) body.append(node("p", row.detail));
    if (row.notes) body.append(node("p", "NSA notes · " + row.notes));
    portalDocuments(body, row);
    if (row.csfc_url && row.csfc_url !== row.url) {
      const sourceLink = node("a", "NSA Components List");
      sourceLink.href = row.csfc_url;
      sourceLink.target = "_blank";
      sourceLink.rel = "noopener";
      body.append(sourceLink);
    }
    if (row.before || row.after) body.append(node("p", "Before · " + (row.before || "—") +
      "  →  After · " + (row.after || "—"), "delta"));
    if (isHistory()) {
      article.id = "event-" + row.id;
      // pushState changes the URL without updating the browser's :target.
      if (row.id === eventId) article.classList.add("linked");
      article.tabIndex = -1;
      const share = node("button", "Copy link");
      share.setAttribute("aria-label", "Copy link to " + row.title);
      share.onclick = () => copy(makeURL("history", {}, row.id).href);
      article.append(share);
    } else if (isDates()) {
      article.append(node("strong", !row.days ? "Today" : row.days === 1 ? "Tomorrow" : row.days + " days"));
    } else {
      const a = node("a", "Search history", "permalink");
      a.href = makeURL("history", {period:"all", record:identity(row)});
      article.append(a);
    }
    return article;
  }

  function counts(records, field) {
    const stat = new Map();
    for (const record of records) {
      const key = record[field];
      if (key) stat.set(key, (stat.get(key) || 0) + 1);
    }
    return Array.from(stat).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }

  function bars(heading, groups, makeLink) {
    const card = node("section", null, "card");
    card.append(node("h3", heading));
    const max = Math.max(1, ...groups.map(pair => pair[1]));
    if (!groups.length) card.append(node("p", "No matching records."));
    for (const [name, count] of groups) {
      const line = node("div", null, "bar-row");
      const label = node(makeLink ? "a" : "span", name);
      if (makeLink) label.href = makeLink(name);
      const track = node("div", null, "track");
      const bar = node("div", null, "bar");
      bar.style.width = (100 * count / max) + "%";
      track.append(bar);
      line.append(label, track, node("b", count));
      card.append(line);
    }
    return card;
  }

  function drawOverview(filters, start, end) {
    const box = el("overview");
    box.replaceChildren();
    const details = el("charts");
    details.hidden = !results.length || tab === "nato" || isDates();
    details.querySelector("summary").textContent = isHistory() ? "Trends" : "Breakdown by status and source";
    if (details.hidden) return;
    const charts = node("div", null, "breakdowns");
    if (isHistory()) {
      // Count each result once. Calendar buckets include quiet dates, with
      // incomplete windows marked to distinguish missing reports from zeroes.
      const lo = start < firstDate ? firstDate : start;
      const hi = end > asOf ? asOf : end;
      const days = 1 + Math.round((Date.parse(hi) - Date.parse(lo)) / 86400000);
      const step = Math.max(1, Math.ceil(days / 7));
      const buckets = [], windows = new Map(), byDay = new Map();
      const short = lo.slice(0,4) === hi.slice(0,4);
      for (const row of results) byDay.set(row.date, (byDay.get(row.date) || 0) + 1);
      for (let day = lo; day <= hi; day = calendarOffset(day, step)) {
        const finish = calendarOffset(day, step - 1);
        const through = finish < hi ? finish : hi;
        const label = day === through ? day : short ? day.slice(5) + " – " + through.slice(5) : day + " – " + through;
        let n = 0;
        for (const [date, count] of byDay) if (day <= date && date <= through) n += count;
        const missing = data.gaps.some(gap => day <= gap && gap <= through);
        const name = label + (missing ? " *" : "");
        buckets.push([name, n]);
        windows.set(name, {from:day, to:through});
      }
      charts.append(
        bars("Changes by date", buckets,
          name => makeURL("history", {...filters, period:"custom", ...windows.get(name)})),
        bars("Most active sources", counts(results, "source").slice(0,7),
          name => makeURL("history", {...filters, source:name}))
      );
      box.append(charts);
    } else if (tab === "watchlist") {
      charts.append(bars("Status", counts(results, "status"), status => makeURL(tab, {...filters, status})),
        bars("Source", counts(results, "source"), source => makeURL(tab, {...filters, source})));
      box.append(charts);
      const components = results.filter(row => row.source === "CSfC APL");
      if (components.length) {
        const ids = new Set(components.map(row => row.product_id).filter(Boolean));
        const archived = components.filter(row => row.niap_status === "Archived").length;
        const summary = node("p", "Matching CSfC entries · " + components.length +
          " across " + ids.size + " linked NIAP records", "trend-actions");
        if (archived) {
          const link = node("a", archived + " entries with archived NIAP records");
          link.href = makeURL(tab, {...filters, source:"CSfC APL", niap_status:"Archived"});
          summary.append(" · ", link);
        }
        box.append(summary);
      }
    }
  }

  function showPage() {
    const list = el("results");
    list.replaceChildren();
    const offset = page * pageSize;
    const pages = Math.ceil(results.length / pageSize);
    const title = isHistory() ? "changes" : isDates() ? "milestones" : "listings";
    el("results-heading").textContent = results.length + " " + (results.length === 1 ? title.slice(0,-1) : title)
      + (pages > 1 ? " · Page " + (page+1) + " of " + pages : "");
    el("pagination").hidden = el("bottom-pages").hidden = pages < 2;
    el("previous").disabled = el("previous-bottom").disabled = page === 0;
    el("next").disabled = el("next-bottom").disabled = page + 1 >= pages;
    el("page-label").textContent = "Page " + (page+1) + " of " + pages;
    el("export").disabled = !results.length;
    if (!results.length) {
      list.append(node("p", recordKey ? "No recorded change for this exact listing during the selected period." :
        rows.length ? "No matching records. Try resetting the filters." :
        "No records are available in this view."));
      return;
    }
    let lastKey, card;
    for (const row of results.slice(offset, offset + pageSize)) {
      const key = isHistory() ? row.date : isDates() ? row.deadline : row.source;
      if (key !== lastKey || !card) {
        card = node("section", null, "card");
        card.append(node("h4", key || "Other", "group-heading"));
        list.append(card);
        lastKey = key;
      }
      card.append(entry(row));
    }
  }

  function filterResults(requestedPage = 1) {
    const filters = getFilters();
    const [start, end] = interval(filters);
    const out = el("coverage");
    message("");
    out.replaceChildren();
    out.hidden = !isHistory() && !area;
    if (isHistory()) {
      if (recordKey) {
        const item = data.inventory.find(r => identity(r) === recordKey);
        const line = node("div", "Exact listing · " + (item ? join([item.source, item.product_id, item.role, item.title]) : "Saved record") + " ");
        const clear = node("button", "Clear listing", "link-btn");
        clear.onclick = () => {recordKey = ""; changeFilter();};
        line.append(clear);
        out.append(line);
      }
      const gaps = data.gaps.filter(day => day >= start && day <= end);
      const lo = start > firstDate ? start : firstDate;
      const hi = end < asOf ? end : asOf;
      const days = Math.max(0, 1 + Math.round((Date.parse(hi) - Date.parse(lo))/86400000));
      out.append(start > end ? "Choose a start date on or before the end date." :
        days ? lo + " through " + hi + " · " + (days-gaps.length) + " of " + days + " days compared" :
        "No comparisons in this range.");
      if (gaps.length) {
        const missing = node("details");
        missing.append(node("summary", "* No saved report for " + gaps.length +
          (gaps.length === 1 ? " date" : " dates") + " in this range"), node("p", gaps.join(", ")));
        out.append(missing);
      }
    }
    if (area) out.append(node("div", scopeText[area]));
    const terms = filters.q ? filters.q.toLowerCase().split(/\s+/) : [];
    const eligible = isDates() ? {...filters, days:""} : filters;
    results = rows.filter(row => matches(row, eligible, start, end, terms));
    if (isDates()) {
      dateChoices(results, filters);
      if (filters.days) results = results.filter(r => r.days >= 0 && r.days <= Number(filters.days));
    }
    page = Math.max(0, Math.min((parseInt(requestedPage, 10)||1)-1, Math.ceil(results.length/pageSize)-1));
    if (eventId) {
      const position = results.findIndex(row => row.id === eventId);
      if (position >= 0) page = Math.floor(position / pageSize);
      else message("This event is outside the available history. Use the source link in the original message or search the records below.");
    }
    drawOverview(filters, start, end);
    showPage();
  }

  function choice(label, href, selected) {
    const link = node("a", label, "choice");
    link.href = href;
    if (selected) link.setAttribute("aria-current", "true");
    return link;
  }

  function dateChoices(eligible, filters) {
    const container = el("date-options");
    container.replaceChildren();
    for (const days of ["30","60","90",""]) {
      const count = eligible.filter(r => !days || (r.days >= 0 && r.days <= Number(days))).length;
      const button = node("button");
      button.setAttribute("aria-pressed", String((filters.days || "") === days));
      button.append(node("b", count), node("span", days ? "Within " + days + " days" : "All known dates"));
      button.onclick = () => {
        form.elements.days.value = days;
        changeFilter();
      };
      container.append(button);
    }
  }

  function sections() {
    const bar = el("sections");
    bar.replaceChildren();
    if (isHistory() || tab === "milestones") {
      bar.append(choice("History", makeURL("history"), isHistory()),
        choice("Upcoming dates", makeURL("milestones"), isDates()));
    } else {
      for (const [id, name, list] of [
        ["current","Current",inventories.current], ["nato","NATO",nato], ["csfc","CSfC",inventories.csfc],
        ["archived","Archived",inventories.archived], ["cisco-dates","Dates",ciscoDates], ["all","All records",inventories.all]
      ]) {
        const url = Object.hasOwn(inventories, id) ? makeURL("watchlist",{subset:id}) : makeURL(id,{view:"all"});
        bar.append(choice(name + " " + list.length, url, id === (tab === "watchlist" ? subset : tab)));
      }
    }
    const regionBar = el("areas");
    regionBar.replaceChildren();
    regionBar.hidden = !isHistory() && tab !== "milestones";
    if (!regionBar.hidden) {
      for (const [id, name] of regions) {
        const button = node("button", name);
        button.type = "button";
        button.setAttribute("aria-pressed", String(id === area));
        button.onclick = () => {
          area = id;
          form.elements.namedItem("source").value = "";
          recordKey = "";
          changeFilter();
          sections();
        };
        regionBar.append(button);
      }
    }
  }

  function configure(params) {
    area = regions.find(([id]) => id === params.get("area"))?.[0] || "";
    if (params.get("tag") === "international") area = "intl";
    if (tab !== "milestones" && !isHistory()) area = "";
    recordKey = isHistory() ? params.get("record") : "";
    subset = params.get("subset");
    if (!Object.hasOwn(inventories, subset)) {
      // Existing Watchlist deep links were created against all records.
      subset = params.get("source") === "CSfC APL" ? "csfc" :
        ["status","q","source","family","profile","version","lab","role","niap_status"].some(k => params.has(k))
          ? "all" : "current";
    }
    rows = isHistory() ? data.events : tab === "nato" ? nato : tab === "watchlist" ?
      inventories[subset] : tab === "cisco-dates" ? ciscoDates : data.milestones;
    el("view-title").textContent = views[tab][0];
    el("view-help").textContent = views[tab][1];
    if (tab === "watchlist" && subset === "csfc") {
      const count = new Set(rows.map(r => r.product_id).filter(Boolean)).size;
      el("view-help").textContent = rows.length + " CSfC listings · " + count + " linked NIAP IDs · " +
        rows.filter(r => r.niap_status === "Archived").length + " listings linked to archived NIAP records.";
    }
    if (tab === "watchlist" && subset === "current") {
      const next = ciscoDates[0];
      el("view-help").textContent = counts(rows,"status").map(([name,n]) => n + " " + name.toLowerCase()).join(" · ");
      if (next) el("view-help").append(" · Next " + (next.deadline_type || "date").toLowerCase() + " " + next.deadline);
    }
    el("date-options").hidden = !isDates();
    el("charts").open = isHistory() && !eventId && !recordKey &&
      (tab === "trends" || !window.matchMedia("(max-width:690px)").matches);
    sections();
    createFilters(params);
    filterResults(params.get("page"));
  }

  function highlights() {
    const today = data.events.filter(r => r.date === asOf);
    const pastWeek = data.events.filter(r => r.date >= calendarOffset(asOf, -6) && isCisco(r));
    const followed = today.filter(competitors.isFollowed).sort((a,b) =>
      Number(b.kind === "evaluation" || b.kind === "certified") - Number(a.kind === "evaluation" || a.kind === "certified"));
    const ids = new Set(followed.map(r => r.source + "|" + (r.product_id || r.id)));
    const qty = (n, name) => n + " " + name + (n === 1 ? "" : "s");
    const kinds = list => counts(list, "kind").map(([kind,n]) =>
      n + " " + (kind === "evaluation" ? "in evaluation" : kind.replaceAll("_"," "))).join(" · ");
    el("cisco-total").textContent = qty(today.filter(isCisco).length,"Cisco change") + " · ";
    el("cisco-week").textContent = qty(pastWeek.length,"change") + " in the last 7 days";
    el("cisco-summary").textContent = join([kinds(pastWeek),inventories.current.length + " current records",
      inventories.archived.length + " archived"]);
    el("peer-today").textContent = qty(followed.length,"change") + " today · " + qty(ids.size,"source ID");
    const summary = el("peer-summary");
    summary.replaceChildren();
    if (!followed.length) summary.textContent = "No recorded changes for your followed vendors today.";
    for (const r of followed.slice(0,2)) {
      const kind = r.kind || "change";
      const action = kind === "evaluation" ? "In evaluation" : kind === "updated" && r.detail?.includes("Changed link")
        ? "Link edit" : kind[0].toUpperCase() + kind.slice(1);
      const link = node("a", action + " · " + r.title);
      link.href = makeURL("history", {}, r.id);
      summary.append(link);
    }
    el("daily-highlights").hidden = false;
  }

  function describeTile(tile) {
    const line = el("daily-kinds");
    const source = tile || sourceBar.querySelector('[data-source="all"]');
    line.textContent = join([source.dataset.source !== "all" && source.dataset.label,
      source.querySelector(".stat-note").textContent.trim()]);
  }
  const sourceBar = document.querySelector("#latest .trend-bar");
  for (const tile of sourceBar.querySelectorAll(".stat")) {
    tile.addEventListener("mouseenter", () => describeTile(tile));
    tile.addEventListener("focus", () => describeTile(tile));
    tile.addEventListener("mouseleave", () => describeTile(sourceBar.querySelector(".stat:focus-visible") || sourceBar.querySelector(".stat[aria-current]")));
    tile.addEventListener("blur", () => describeTile(sourceBar.querySelector(".stat[aria-current]")));
  }

  function showDaily(target) {
    const group = new URLSearchParams(location.search).get("group");
    const combined = group === "csfc-all";
    const selected = daily.filter(card => combined ? ["sec-csfc","sec-csfc-program"].includes(card.id) : card.id === "sec-" + group);
    const scope = combined || ["csfc","csfc-program"].includes(group) ? "csfc-all" : group;
    let visible = 0;
    for (const card of daily) {
      const match = selected.includes(card);
      const outside = selected.length ? !match : !inArea(card.dataset.area,tab);
      card.hidden = card !== target && !match && (outside || (hideEmpty && !Number(card.dataset.count)));
      if (match) card.open = true;
      if (!card.hidden && card.dataset.area) visible += Number(card.dataset.count);
    }
    for (const tile of document.querySelectorAll(".stat[data-source]")) {
      const active = selected.length ? scope === tile.dataset.source : tab === "today" && tile.dataset.source === "all";
      tile.hidden = hideEmpty && tile.matches(".no-data:not(.partial)") && !active &&
        !["all","alerts"].includes(tile.dataset.source);
      if (active) tile.setAttribute("aria-current", "true");
      else tile.removeAttribute("aria-current");
    }
    for (const link of el("daily-areas").children) {
      if (!selected.length && link.dataset.area === tab) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
    el("daily-empty").hidden = visible > 0 || !hideEmpty || Boolean(selected.length);
    const current = document.querySelector(".stat[aria-current]");
    describeTile(current);
    const scopeLabel = combined ? "CSfC products and program" : selected[0]?.querySelector("summary")?.firstChild.textContent.trim();
    const count = group === "alerts" ? Number(el("sec-alerts").dataset.count) : visible;
    el("daily-scope").textContent = group === "alerts" ? count + (count === 1 ? " priority alert" : " priority alerts") :
      join([!count && current?.matches(".partial") ? "Changes unconfirmed" : count + (count === 1 ? " change" : " changes"),scopeLabel || scopeText[tab] ||
      "All sources. International includes EUCC / ENISA.",current?.matches(".partial") ? current.querySelector(".stat-note").textContent.trim() : ""]);
    el("hide-empty").textContent = hideEmpty ? "Show quiet sources" : "Hide quiet sources";
    el("hide-empty").setAttribute("aria-pressed", String(hideEmpty));
  }
  const aliases = {
    "sec-cisco":"niap", "sec-ietf-cnsa":"standards", "sec-ieee-pqc":"standards",
    "sec-eucc-req":"eucc", "sec-eucc-certs":"eucc", "sec-history":"history"
  };
  function route() {
    const params = new URLSearchParams(location.search);
    let hash = location.hash.slice(1);
    eventId = hash.startsWith("event-") ? hash.slice(6) : "";
    if (hash.startsWith("sec-niap-")) hash = "sec-niap";
    if (Object.hasOwn(aliases, hash)) hash = "sec-" + aliases[hash];
    const target = daily.find(card => card.id === hash);
    const value = params.get("tab") === "activity" ? "history" : params.get("tab");
    tab = Object.hasOwn(views, value) || ["us","intl","eu","competitors"].includes(value) ? value : "today";
    if (eventId || hash === "sec-history") tab = "history";
    else if (target) tab = target.dataset.area || "today";
    const section = isHistory() || tab === "milestones" ? "history" :
      ["watchlist","nato","cisco-dates"].includes(tab) ? "watchlist" : tab === "competitors" ? tab : "today";
    for (const link of tabs) {
      const current = link.dataset.tab === section;
      link.classList.toggle("active", current);
      if (current) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    message("");
    const explore = Object.hasOwn(views, tab);
    el("latest").hidden = section !== "today";
    el("competitors").hidden = section !== "competitors";
    el("explore").hidden = !explore;
    if (explore) {
      const requested = eventId ? new URLSearchParams({period:"all"}) :
        params.size > 1 ? params : new URLSearchParams(read(tab, ""));
      configure(requested);
    } else if (tab === "competitors") {
      if (["7","30"].includes(params.get("period"))) {
        competitors.open({period:params.get("period"), view:"Changes", scope:"Following"});
      } else competitors.render();
    } else {
      highlights();
      showDaily(target);
      if (target) target.open = true;
    }
    const selected = section === "today" && params.has("group") && daily.find(card => !card.hidden);
    const focus = eventId ? el("event-" + eventId) : (target || selected || null)?.querySelector("summary");
    if (focus) {
      focus.focus({preventScroll:true});
      (selected && !target ? el("daily-scope") : focus).scrollIntoView({block:"start"});
    }
  }

  function changeFilter() {
    eventId = "";
    filterResults();
    updateURL(makeURL(tab, {...getFilters(), view:"filtered"}));
  }
  form.addEventListener("input", changeFilter);
  form.addEventListener("submit", e => { e.preventDefault(); changeFilter(); });
  form.addEventListener("reset", e => {
    e.preventDefault();
    const params = new URLSearchParams();
    if (tab === "watchlist") params.set("subset", subset);
    configure(params);
    changeFilter();
  });
  el("save-filters").onclick = () => {
    const saved = save(tab, new URLSearchParams(getFilters()).toString());
    el("forget").hidden = !saved;
    message(saved ? "Filters saved in this browser." :
      "This browser blocks saved preferences. Use Copy link to keep your filters.");
  };
  el("forget").onclick = () => {
    if (save(tab, "")) {
      el("forget").hidden = true;
      message("Saved default cleared. Your current filters are unchanged.");
    }
  };
  const pageURL = () => makeURL(tab, {...getFilters(), view:"filtered", page:page+1});
  el("share").onclick = () => copy(pageURL().href);
  el("export").onclick = download;
  for (const name of ["next","previous"]) {
    el(name).onclick = el(name+"-bottom").onclick = () => {
      page += name === "next" ? 1 : -1;
      eventId = "";
      updateURL(pageURL());
      showPage();
      el("results-heading").focus();
    };
  }
  function expand(open) {
    for (const card of daily) if (!card.hidden) card.open = open;
  }
  el("expand").onclick = () => expand(true);
  el("collapse").onclick = () => expand(false);
  hideEmpty = read("hide-quiet-categories", false);
  el("hide-empty").onclick = () => {
    hideEmpty = !hideEmpty;
    save("hide-quiet-categories", hideEmpty);
    showDaily();
  };

  const prioritySearch = el("priority-search");
  function normalizeRule(text) {
    return text.toLowerCase().replace(/fips\s+pub\.?\s+/g, "fips ")
      .replace(/[‐‑‒–—−_-]/g, " ").replace(/\s+/g, " ").trim();
  }
  prioritySearch.oninput = () => {
    const query = normalizeRule(prioritySearch.value);
    let found = 0;
    for (const section of el("priority-guide").querySelectorAll("section")) {
      const sectionMatch = normalizeRule(section.querySelector("h3").textContent).includes(query);
      let visible = 0;
      for (const item of section.querySelectorAll("li,p")) {
        item.hidden = !sectionMatch && !normalizeRule(item.textContent).includes(query);
        if (!item.hidden) visible++;
      }
      section.hidden = !visible;
      found += visible;
    }
    el("priority-result").textContent = !query ? "" : found ?
      found + (found === 1 ? " match" : " matches") : "No matching terms or rules.";
  };

  function initSeen() {
    const alerts = Array.from(el("sec-alerts").querySelectorAll("[data-alert]"));
    if (!alerts.length) return;
    const stored = read("seen", []);
    const seen = new Set(Array.isArray(stored) ? stored : []);
    function apply() {
      for (const row of alerts) {
        const done = seen.has(row.dataset.alert);
        row.classList.toggle("read", done);
        const button = row.querySelector("button");
        button.textContent = done ? "✓ Seen" : "Mark seen";
        button.setAttribute("aria-pressed", String(done));
      }
      save("seen", alerts.map(row => row.dataset.alert).filter(key => seen.has(key)));
    }
    for (const row of alerts) {
      row.querySelector("button").onclick = () => {
        const key = row.dataset.alert;
        if (seen.has(key)) seen.delete(key);
        else seen.add(key);
        apply();
      };
    }
    el("mark-all").onclick = () => {
      for (const row of alerts) seen.add(row.dataset.alert);
      apply();
    };
    apply();
  }

  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.matches("input,select,textarea,[contenteditable]")) return;
    if (el("sources-overlay").classList.contains("open")) {
      if (e.key === "Tab") {
        const links = el("sources-overlay").querySelectorAll("button,a");
        const first = links[0], last = links[links.length-1];
        if (e.shiftKey && e.target === first) { e.preventDefault(); last.focus(); }
        if (!e.shiftKey && e.target === last) { e.preventDefault(); first.focus(); }
      }
      return;
    }
    const key = e.key.toLowerCase();
    if (key === "/") {
      e.preventDefault();
      const search = el("competitors").querySelector('input[type="search"]');
      if (tab === "competitors" && search) { search.focus(); return; }
      if (el("explore").hidden && !navigate(makeURL("history"))) return;
      form.elements.q.focus();
    } else if (/^[1-4]$/.test(key)) tabs[Number(key)-1].click();
    else if (!el("latest").hidden) {
      if (key === "e") expand(true);
      if (key === "c") expand(false);
      if (key === "f") el("hide-empty").click();
    }
  });

  // Keep browser navigation, bookmarks and shared URLs in sync. Handle
  // repeated clicks on the same target, including a manually collapsed card.
  el("pulse").addEventListener("click", e => {
    const link = e.target.closest("a[href]");
    if (!link || link.target || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    const url = new URL(link.href);
    if (url.origin !== location.origin || url.pathname !== location.pathname) return;
    e.preventDefault();
    if (url.hash.startsWith("#event-")) url.search = "?tab=history";
    if (navigate(url) && !url.hash && !url.searchParams.has("group")) el("region-tabs").scrollIntoView({block:"nearest"});
  });
  window.addEventListener("popstate", route);
  window.addEventListener("hashchange", route);
  try {
    const dark = localStorage.getItem("cc-pulse-theme") === "dark";
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    updateHamDarkLabel(!dark);
  } catch {}
