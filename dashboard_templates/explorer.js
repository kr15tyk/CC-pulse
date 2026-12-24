(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const data = JSON.parse(el("pulse-data").textContent);
  el("pulse-data").remove();
  const tabs = Array.from(document.querySelectorAll("#region-tabs a"));
  const daily = Array.from(el("latest").querySelectorAll("details"));
  const form = el("filters");
  const asOf = data.as_of || data.events[0]?.date || new Date().toISOString().slice(0,10);
  const firstDate = data.history_start || data.events.at(-1)?.date || asOf;
  const pageSize = 50;
  let tab, rows, results, page, eventId, hideEmpty, filterKeys;

  function node(tag, text, cls) {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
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
  function family(record) {
    if (record.family) return record.family;
    const name = (record.title || "").replace(/^Cisco(?: Systems)?\s+/i, "");
    const known = name.match(/^(Catalyst|Nexus|Meraki|Firepower|Secure Firewall|Secure Client|ASA|ASR|ISR|IOS XR|IOS XE|UCS|Webex|AnyConnect|Identity Services Engine|ISE|SD-WAN|Wireless|[0-9]000 Series)\b/i);
    return known ? known[0] : name.split(/\s+/).slice(0,2).join(" ");
  }
  for (const row of data.inventory) row.family = family(row);
  const nato = data.inventory.filter(row => /^nato/i.test(row.source));
  const natoAge = data.nato_age ? " · " + data.nato_age + " as of " + asOf : "";
  const natoLinks = nato.filter(row => row.url && !row.catalogue_search).length;

  const views = {
    history: ["History", "Search by product, certificate ID or keyword. Dates show when CC Pulse recorded the change."],
    watchlist: ["Cisco Watchlist", "Each row represents a source listing. A product can have several CSfC roles and can remain listed after NIAP archives its record."],
    nato: ["Cisco NATO listings", "Last manual capture · " + (data.nato_date || "Unavailable") + natoAge +
      ". Direct product links for " + natoLinks + " of " + nato.length + " listings. Confirm current details in the NATO catalogue."],
    milestones: ["Upcoming milestones", "Published archive, sunset and expiration dates as of " + asOf + ". Records without an explicit date are excluded."],
    trends: ["Trends & competitor activity", "Counts use the date CC Pulse detected each change. A single product may appear at several stages or in several registries."],
  };
  function isHistory() { return tab === "history" || tab === "trends"; }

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
    el("fields").append(wrap);
    filterKeys.push(name);
  }

  function createFilters(params) {
    el("fields").replaceChildren();
    filterKeys = [];
    el("exact-vendor").hidden = !isHistory();
    form.elements.exact.checked = false;
    const choices = key => [...new Set(rows.map(row => row[key]).filter(Boolean))].sort();
    const select = (name, label) => createFilter(name, label, "select",
      [["", "All"], ...choices(name).map(value => [value, value])]);
    createFilter("q", "Search", "search");
    if (isHistory()) {
      createFilter("period", "Date range", "select", [
        ["7","Last 7 days"], ["30","Last 30 days"], ["90","Last 90 days"],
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
        ["","All"], ["cisco","Cisco"], ["standards","Standards"],
        ["international","International"], ["industry","Industry"], ["peers","Other vendors"]
      ]);
    } else if (tab === "milestones") {
      createFilter("days", "Due within", "select", [
        ["","All dates"], ["0","Today"], ...[7,14,30,60,90].map(day => [String(day), day + " days"])
      ]);
      select("deadline_type", "Milestone");
      select("source", "Source");
      createFilter("vendor", "Vendor", "search", choices("vendor"));
    } else {
      select("family", "Product family");
      if (tab === "watchlist") {
        select("source", "Scheme or source");
        select("status", "Status");
        select("role", "CSfC role");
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
      const value = name === "source" ? params.get(name).replace(/^CSfC Feed · /, "") : params.get(name);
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
    }
    if (tab === "trends" && !params.has("period")) form.elements.period.value = "30";
  }

  function getFilters() {
    const filters = {};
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
        row.compliance, row.notes]);
      searchIndex.set(row, text.toLowerCase());
    }
    return searchIndex.get(row);
  }
  function matches(row, filters, start, end, terms) {
    if (isHistory() && (row.date < start || row.date > end)) return false;
    if (filters.days && (row.days == null || row.days < 0 || row.days > Number(filters.days))) return false;
    if (filters.tag && !(filters.tag === "peers" ? isPeer(row) : row.tags?.includes(filters.tag))) return false;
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
      ? ["date","source","scope","kind","title","vendor","product_id","vid","role","version","profile","before","after","detail","url","related_url","tags","id"]
      : ["source","title","family","version","status","vendor","product_id","vid","niap_status","csfc_status","role","csfc_date","lab","compliance","notes","profile","certified","deadline_type","deadline","days","detail","url","csfc_url"];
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
    const label = isHistory() ? row.kind : tab === "milestones" ? row.deadline_type : row.status;
    const tone = /^(new|added|listed|certified|reactivated|evaluation)$/i.test(label) ? "new" :
      /^(removed|archived|deactivated)$/i.test(label) ? "removed" : "updated";
    article.append(node("span", String(label || "Listing").replaceAll("_"," "), "tl-badge " + tone), body);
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
        row.deadline && (row.deadline_type || "Due") + " " + row.deadline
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
      article.tabIndex = -1;
      const share = node("button", "Copy link");
      share.setAttribute("aria-label", "Copy link to " + row.title);
      share.onclick = () => copy(makeURL("history", {}, row.id).href);
      article.append(share);
    } else if (tab === "milestones") {
      article.append(node("strong", !row.days ? "Today" : row.days === 1 ? "Tomorrow" : row.days + " days"));
    } else {
      const a = node("a", "Search history", "permalink");
      a.href = makeURL("history", {period:"all", q:row.product_id || row.title});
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
    if (!results.length) return;
    const charts = node("div", null, "breakdowns");
    if (tab === "trends") {
      // Count each result once. Calendar buckets include quiet dates, with
      // incomplete windows marked to distinguish missing reports from zeroes.
      const lo = start < firstDate ? firstDate : start;
      const hi = end > asOf ? asOf : end;
      const days = 1 + Math.round((Date.parse(hi) - Date.parse(lo)) / 86400000);
      const step = Math.max(1, Math.ceil(days / 12));
      const buckets = [], windows = new Map(), byDay = new Map();
      const peers = results.filter(isPeer);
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
        bars("Most active sources", counts(results, "source").slice(0,8),
          name => makeURL("history", {...filters, source:name})),
        bars("Other vendors by activity", counts(peers, "vendor").slice(0,8),
          name => makeURL("history", {...filters, vendor:name, exact:"1"}))
      );
      const drill = node("a", "Browse " + peers.length + " changes from other vendors →");
      drill.href = makeURL("history", {...filters, tag:"peers"});
      const note = node("p", "Vendor counts exclude Cisco and records with no identified vendor. ", "trend-actions");
      if (peers.length && (!filters.tag || filters.tag === "peers")) note.append(drill);
      box.append(charts, note);
    } else if (tab === "milestones") {
      const limits = [0,7,14,30,60,90];
      charts.append(bars("Upcoming dates · cumulative", limits.map(days =>
        [days ? "Within " + days + " days" : "Today", results.filter(r => r.days <= days).length])),
        bars("Milestone types", counts(results, "deadline_type")));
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
    const title = isHistory() ? "changes" : tab === "milestones" ? "milestones" : "listings";
    el("results-heading").textContent = results.length + " " + (results.length === 1 ? title.slice(0,-1) : title)
      + (pages > 1 ? " · Page " + (page+1) + " of " + pages : "");
    el("pagination").hidden = pages < 2;
    el("previous").disabled = page === 0;
    el("next").disabled = page + 1 >= pages;
    el("export").disabled = !results.length;
    if (!results.length) {
      list.append(node("p", rows.length ? "No matches. Try a wider date range or reset the filters." :
        "No records are available in this view."));
      return;
    }
    let lastKey, card;
    for (const row of results.slice(offset, offset + pageSize)) {
      const key = isHistory() ? row.date : tab === "milestones" ? row.deadline : row.source;
      if (key !== lastKey || !card) {
        card = node("section", null, "card");
        card.append(node("h4", key || "Other", "group-heading"));
        list.append(card);
        lastKey = key;
      }
      card.append(entry(row));
    }
  }

  function filterResults() {
    const filters = getFilters();
    const [start, end] = interval(filters);
    const out = el("coverage");
    message("");
    out.hidden = !isHistory();
    if (isHistory()) {
      const gaps = data.gaps.filter(day => day >= start && day <= end);
      out.textContent = start > end ? "Choose a start date on or before the end date." :
        "Available history · " + firstDate + " through " + asOf;
      if (gaps.length) {
        const missing = node("details");
        missing.append(node("summary", "* No saved report for " + gaps.length +
          (gaps.length === 1 ? " date" : " dates") + " in this range"), node("p", gaps.join(", ")));
        out.append(missing);
      }
    }
    const terms = filters.q ? filters.q.toLowerCase().split(/\s+/) : [];
    results = rows.filter(row => matches(row, filters, start, end, terms));
    page = 0;
    if (eventId) {
      const position = results.findIndex(row => row.id === eventId);
      if (position >= 0) page = Math.floor(position / pageSize);
      else message("This event is outside the available history. Use the source link in the original message or search the records below.");
    }
    drawOverview(filters, start, end);
    showPage();
  }

  function showDaily(target) {
    let visible = 0;
    for (const card of daily) {
      const area = card.dataset.area;
      const outside = area && tab !== "today" && tab !== area;
      card.hidden = card !== target && (outside || (hideEmpty && !Number(card.dataset.count)));
      if (!card.hidden && Number(card.dataset.count)) visible++;
    }
    el("daily-empty").hidden = visible > 0 || !hideEmpty;
    el("hide-empty").textContent = hideEmpty ? "Show empty" : "Hide empty";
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
    const value = params.get("tab");
    tab = tabs.some(t => t.dataset.tab === value) ? value : "today";
    if (eventId || hash === "sec-history") tab = "history";
    else if (target) tab = target.dataset.area || "today";
    for (const link of tabs) {
      const current = link.dataset.tab === tab;
      link.classList.toggle("active", current);
      if (current) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    message("");
    const explore = Object.hasOwn(views, tab);
    el("latest").hidden = explore;
    el("explore").hidden = !explore;
    if (explore) {
      el("view-title").textContent = views[tab][0];
      el("view-help").textContent = views[tab][1];
      rows = isHistory() ? data.events : tab === "nato" ? nato : data[tab === "watchlist" ? "inventory" : "milestones"];
      const requested = eventId ? new URLSearchParams({period:"all"}) :
        params.size > 1 ? params : new URLSearchParams(read(tab, ""));
      createFilters(requested);
      filterResults();
    } else {
      showDaily(target);
      if (target) target.open = true;
    }
    const focus = eventId ? el("event-" + eventId) : target?.querySelector("summary");
    if (focus) {
      focus.focus({preventScroll:true});
      focus.scrollIntoView({block:"start"});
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
    createFilters(new URLSearchParams());
    changeFilter();
    if (save(tab, "")) message("Filters and the saved default for this view were reset.");
  });
  el("save-filters").onclick = () => {
    const saved = save(tab, new URLSearchParams(getFilters()).toString());
    message(saved ? "Filters saved in this browser. Reset filters clears this default." :
      "This browser blocks saved preferences. Use Copy link to keep your filters.");
  };
  el("share").onclick = () => copy(makeURL(tab, {...getFilters(), view:"filtered"}).href);
  el("export").onclick = download;
  for (const name of ["next","previous"]) {
    el(name).onclick = () => {
      page += name === "next" ? 1 : -1;
      if (eventId) {
        eventId = "";
        updateURL(makeURL(tab, getFilters()));
      }
      showPage();
      el("results-heading").focus();
    };
  }
  function expand(open) {
    for (const card of daily) if (!card.hidden) card.open = open;
  }
  el("expand").onclick = () => expand(true);
  el("collapse").onclick = () => expand(false);
  hideEmpty = read("hide-empty", false);
  el("hide-empty").onclick = () => {
    hideEmpty = !hideEmpty;
    save("hide-empty", hideEmpty);
    showDaily();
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
      if (el("explore").hidden && !navigate(makeURL("history"))) return;
      form.elements.q.focus();
    } else if (/^[1-9]$/.test(key)) tabs[Number(key)-1].click();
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
    if (navigate(url) && !url.hash) el("region-tabs").scrollIntoView({block:"nearest"});
  });
  window.addEventListener("popstate", route);
  window.addEventListener("hashchange", route);
  try {
    const dark = localStorage.getItem("cc-pulse-theme") === "dark";
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    updateHamDarkLabel(!dark);
  } catch {}
  initSeen();
  route();
})();
