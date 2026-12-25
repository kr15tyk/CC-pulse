// Compare the same registries and dates for Cisco and every selected vendor.
const competitors = (() => {
  const niap = "NIAP PCL", portal = "CC Portal Products", csfc = "CSfC APL";
  const registries = [niap, portal, csfc];
  const views = ["Changes", "Current products", "Protection Profiles", "Upcoming dates"];
  const kinds = ["All changes", "In evaluation", "Certified", "New listings", "Updates", "Removed or archived"];
  const initial = ["Fortinet", "Juniper", "HPE Aruba", "Palo Alto Networks"];
  const catalogUnavailable = data.catalog_unavailable || !data.catalog?.products?.length;
  const products = catalogUnavailable ? [] : data.catalog.products;
  const profiles = catalogUnavailable ? {} : data.catalog.pp || {};
  // Missing registry data is different from zero matches for a vendor.
  const missingSources = registries.filter(name => !products.some(r => r.source === name));
  const current = products.filter(r => r.source === niap && r.status !== "Archived");
  const shared = data.events.filter(r => registries.includes(r.source));
  const profileName = id => profiles[id]?.[0] || String(id);
  const profileKeys = [...new Set(current.flatMap(r => r.pps || []))]
    .sort((a,b) => profileName(a).localeCompare(profileName(b)));
  const defaultProfile = profileKeys.find(id => /^CPP_ND_V3\.0E$/i.test(profileName(id))) || profileKeys[0] || "";
  const knownGaps = new Set(data.gaps || []);
  const size = 4;
  const start = period => calendarOffset(asOf, 1 - Number(period));
  const recent = r => r.date >= start(30) && r.date <= asOf;
  const dayCount = period => Math.max(0, Number(period) - missing(period).length);
  const join = (...parts) => parts.filter(v => v || v === 0).join(" · ");
  const qty = (n,label) => n + " " + label + (n === 1 ? "" : "s");
  const ids = rows => new Set(rows.filter(r => r.product_id).map(r => r.source + "|" + r.product_id)).size;

  // Keep the source's spelling on each record. Only these explicit aliases
  // are grouped in vendor selections, totals and the following list.
  const brands = [
    [/^Cisco(?:$| Systems\b)/i, "Cisco"],
    [/^(?:HPE )?Juniper(?: |,|$)/i, "Juniper"],
    [/^Fortinet(?:,|$)/i, "Fortinet"],
    [/^Palo Alto Networks\b/i, "Palo Alto Networks"],
    [/^(?:HPE Aruba Networking|Aruba, a Hewlett Packard Enterprise Company)\b/i, "HPE Aruba"],
    [/^SonicWall(?:,|$)/i, "SonicWall"],
    [/^Red Hat(?:,|$)/i, "Red Hat"],
    [/^Arista Networks\b/i, "Arista Networks"]
  ];
  function brand(r) {
    if (r.tags?.includes("cisco")) return "Cisco";
    const name = (r.vendor || "").trim().replace(/\s+/g," ");
    if (!name || /^(unknown|n\/a)$/i.test(name)) return "";
    return brands.find(([pattern]) => pattern.test(name))?.[1] || name;
  }
  const peers = [...new Set([...shared, ...products].map(brand))]
    .filter(v => v && v !== "Cisco").sort((a,b) => a.localeCompare(b));
  const defaults = {
    follow:initial, scope:"Following", focus:"", view:views[0], period:"30", reg:"All",
    kind:0, profile:defaultProfile, ppVendor:"", productFilter:"All", horizon:"All",
    pQuery:"", page:0, editing:false
  };
  const reset = {focus:"", pQuery:"", ppVendor:"", kind:0, reg:"All", horizon:"All", productFilter:"All"};
  const storageKey = "competitor-settings";
  const state = {...defaults};
  let main;
  let stored = true;

  function restore(saved) {
    if (!saved || typeof saved !== "object") return;
    const values = {
      scope:["Following","All vendors"], view:views, period:["7","30"], reg:["All", ...registries],
      horizon:["All","30","60","90"], profile:profileKeys, kind:kinds.map((_,i) => i)
    };
    for (const [name, options] of Object.entries(values)) {
      if (options.includes(saved[name])) state[name] = saved[name];
    }
    if (Array.isArray(saved.follow)) {
      state.follow = [...new Set(saved.follow.filter(v => typeof v === "string" && v && v !== "Cisco"))];
    }
    if (typeof saved.pQuery === "string") state.pQuery = saved.pQuery.slice(0,160);
    if (typeof saved.productFilter === "string") state.productFilter = saved.productFilter;
    const choices = state.scope === "Following" ? state.follow : peers;
    state.focus = choices.includes(saved.focus) ? saved.focus : "";
    state.ppVendor = saved.ppVendor === "Cisco" || choices.includes(saved.ppVendor) ? saved.ppVendor : "";
    // A saved product search should not hide changes during a catalog outage.
    if (catalogUnavailable && state.view !== views[0]) {
      Object.assign(state, reset, {view:views[0]});
    }
  }
  restore(read(storageKey, null));
  function persist() {
    stored = save(storageKey, {...state, page:0, editing:false});
  }
  function change(patch, trigger) {
    const label = trigger?.getAttribute("aria-label") || trigger?.textContent;
    Object.assign(state, {page:0}, patch);
    persist();
    render();
    if (!main || !label) return;
    const controls = Array.from(main.querySelectorAll("button,select"));
    const replacement = controls.find(control =>
      (control.getAttribute("aria-label") || control.textContent) === label && !control.disabled);
    if (Object.hasOwn(patch,"page")) {
      main.querySelector(".pc-list h3")?.focus();
    } else if (patch.view === views[2] && trigger.classList.contains("pc-link")) {
      main.querySelector("select.pc-wide")?.focus();
    } else if (replacement) {
      replacement.focus({preventScroll:true});
    } else if (patch.follow || patch.editing) {
      main.querySelector('[aria-label="Follow another vendor"], .pc-edit')?.focus({preventScroll:true});
    }
  }
  function isFollowed(event) { return state.follow.includes(brand(event)); }
  function selected(r) {
    const vendor = brand(r);
    return vendor && vendor !== "Cisco" && (state.scope === "All vendors" || state.follow.includes(vendor));
  }
  function focused(r) { return !state.focus || state.focus === brand(r); }
  function missing(period) {
    const result = [];
    for (let i=0; i<Number(period); i++) {
      const date = calendarOffset(asOf, -i);
      if (date < firstDate || knownGaps.has(date)) result.push(date);
    }
    return result.reverse();
  }
  function dateLabel(stamp, year=false) {
    return new Date(stamp+"T12:00:00Z").toLocaleDateString("en-US", {
      month:"short", day:"numeric", year:year ? "numeric" : undefined, timeZone:"UTC"
    });
  }
  function type(r) {
    if (r.kind === "evaluation") return 1;
    if (r.kind === "certified") return 2;
    if (r.kind === "new" || r.kind === "listed") return 3;
    if (r.kind === "removed" || r.kind === "archived") return 5;
    return 4;
  }
  function changeLabel(r) {
    if (r.kind === "evaluation") return "In evaluation";
    if (r.kind === "updated" && r.detail?.includes("Changed vendor id name")) return "Name edit";
    if (r.kind === "updated" && r.detail?.includes("Changed link")) return "Link edit";
    return (r.kind || "Change").replace(/^./, c => c.toUpperCase());
  }

  function add(parent, tag, cls="", text) {
    const child = document.createElement(tag);
    if (cls) child.className = cls;
    if (text != null) child.textContent = text;
    parent.append(child);
    return child;
  }
  const row = (p,cls="") => add(p,"div","pc-flex " + cls);
  const apart = p => row(p,"pc-apart");
  const box = (p,cls="") => add(p,"section","pc-box " + cls);
  const hint = (p,t) => add(p,"div","pc-sub",t);
  const heading = (p,t) => add(p,"h3","",t);
  function button(p, text, patch, pressed, cls="") {
    const b = add(p,"button",cls,text);
    b.type = "button";
    if (pressed != null) b.setAttribute("aria-pressed",String(pressed));
    b.onclick = typeof patch === "function" ? patch : () => change(patch,b);
    return b;
  }
  const link = (p,text,patch) => button(p,text+" →",patch,null,"pc-link");
  function options(p, key, choices, clear) {
    const bar = row(p);
    for (const [value,label] of choices) button(bar,label,{[key]:value,...clear},state[key]===value);
  }
  function select(p, key, name, choices, clear={}, cls="") {
    const field = add(p,"select",cls);
    field.setAttribute("aria-label",name);
    for (const item of choices) {
      const [value,label] = Array.isArray(item) ? item : [item,item];
      field.add(new Option(label,value));
    }
    field.value = state[key];
    field.onchange = () => change({[key]:field.value,...clear},field);
    return field;
  }
  function metric(p, count, title, patch, active) {
    const b = button(p,"",patch,active);
    add(b,"b","",count);
    add(b,"span","",title);
    b.setAttribute("aria-label",title+" · "+count);
  }
  function track(p, n, max, cisco) {
    const line = add(p,"span","pc-track");
    line.setAttribute("aria-hidden","true");
    add(line,"i",cisco ? "pc-a" : "pc-b").style.width = 100*n/Math.max(1,max)+"%";
  }
  function manage() {
    const top = apart(main);
    options(top,"scope",[["Following","Following ("+state.follow.length+")"],["All vendors","All vendors"]],reset);
    const right = row(top,"pc-vendor-controls");
    const choices = state.scope === "Following" ? state.follow : peers;
    select(right,"focus","Focus vendor",[["","Compare all"],...choices],
      {pQuery:"",kind:0,ppVendor:"",productFilter:"All"},"pc-smallselect");
    button(right,state.editing ? "Done" : "Edit watchlist",{editing:!state.editing},state.editing,"pc-edit");
    if (state.editing) {
      const editor = box(main,"pc-stack");
      heading(editor,"Vendors to follow");
      const chips = row(editor,"pc-chips");
      for (const v of state.follow) {
        const remove = button(chips,v+" ×",{...reset,scope:"Following",follow:state.follow.filter(a=>a!==v)});
        remove.setAttribute("aria-label","Remove "+v);
      }
      const line = row(editor);
      const pick = add(line,"select","pc-fill");
      pick.setAttribute("aria-label","Follow another vendor");
      pick.add(new Option("Add a vendor…",""));
      for (const v of peers) if (!state.follow.includes(v)) pick.add(new Option(v,v));
      pick.onchange = () => {
        if (pick.value) change({...reset,follow:[...state.follow,pick.value],scope:"Following"},pick);
      };
      button(line,"Restore defaults",{...reset,follow:initial,scope:"Following"});
      hint(editor,"Saved in this browser. Juniper includes HPE Juniper and Juniper Networks. Each record shows the source name.");
    }
    if (!stored) hint(main,"This browser blocks saved preferences. Changes last until you reload.");
    if (!state.follow.length && state.scope === "Following") {
      hint(main,"No vendors followed. Edit the watchlist or choose All vendors.");
    }
  }

  const recentById = new Map();
  for (const event of shared.filter(recent)) {
    if (!event.product_id) continue;
    const key = event.source+"|"+event.product_id+"|"+(event.role||"");
    if (!recentById.has(key)) recentById.set(key,[]);
    recentById.get(key).push(event);
  }
  function record(parent, r, mode) {
    const due = mode === "due", event = mode === "change";
    const shell = add(parent,"details","pc-record");
    const summary = add(shell,"summary");
    const label = due ? r.deadline_type : event ? changeLabel(r) : r.status;
    const tone = ["New","Certified","Listed","In evaluation"].includes(label) ? "pc-positive" :
      ["Removed","Archived"].includes(label) ? "pc-negative" : "";
    add(summary,"span","pc-label "+tone,label);
    const body = add(summary,"span");
    add(body,"span","pc-title",r.title);
    const meta = join(due ? dateLabel(r.deadline,true) : event ? dateLabel(r.date) : "",
      r.source,r.vendor,r.product_id && "ID "+r.product_id,
      r.vid && r.vid!==r.product_id && "VID "+r.vid,r.role,
      r.source===csfc && r.niap_status && "NIAP "+r.niap_status);
    add(body,"span","pc-sub",meta);
    if (!event && r.past_sunset) add(body,"span","pc-sub",sunsetNote(r));
    const more = add(shell,"div","pc-more");
    function detail(name,value) {
      if (!value) return;
      const line = add(more,"div");
      add(line,"strong","",name+"  ");
      add(line,"span","",value);
    }
    detail("Details",r.detail);
    detail("Version",r.version);
    detail("Lab",r.lab);
    detail("Profile",r.profile);
    detail("Certified",r.certified);
    if (!r.past_sunset) detail(r.deadline_type,r.deadline);
    detail("Before",r.before);
    detail("After",r.after);
    detail("Notes",r.notes);
    portalDocuments(more,r);
    if (!event) {
      const matches = recentById.get(r.source+"|"+r.product_id+"|"+(r.role||"")) || [];
      detail("Last 30 days", matches.length ? matches.map(e=>dateLabel(e.date)+" · "+changeLabel(e)).join(" / ") :
        "No exact match in the "+dayCount(30)+" days compared");
    }
    if (typeof r.url === "string" && /^https?:\/\//i.test(r.url)) {
      const a = add(more,"a","","Open source ↗");
      a.href = r.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
    }
    if (state.view !== views[2] && r.source === niap) {
      const found = current.find(item => item.product_id && String(item.product_id) === String(r.product_id));
      if (found?.pps?.length) {
        const profile = found.pps.includes(defaultProfile) ? defaultProfile : found.pps[0];
        link(more,"Compare "+profileName(profile)+" with Cisco",{
          ...reset,view:views[2],profile,focus:brand(r)
        });
      }
    }
    if (!more.childElementCount) detail("Source",r.source);
  }
  function list(rows, mode, label, note, empty="No matches for these filters.") {
    const area = box(main,"pc-stack pc-list");
    const search = add(area,"input","pc-search");
    search.type = "search";
    search.placeholder = "Search product, ID, lab or profile";
    search.setAttribute("aria-label",search.placeholder);
    search.maxLength = 160;
    search.value = state.pQuery;
    const results = add(area,"div");
    function refresh() {
      const words = state.pQuery.trim().toLowerCase().split(/\s+/).filter(Boolean);
      const matches = words.length ? rows.filter(r => {
        const text = join(r.title,r.vendor,brand(r),r.lab,r.version,r.role,r.detail,r.source,r.profile,
          r.product_id,r.vid,r.niap_status,r.status,r.scheme,r.deadline,r.notes,r.before,r.after,sunsetNote(r)).toLowerCase();
        return words.every(word => text.includes(word));
      }) : rows;
      results.replaceChildren();
      const top = apart(results);
      top.classList.add("pc-toolbar");
      const count = heading(top,qty(matches.length,label));
      count.setAttribute("aria-live","polite");
      count.tabIndex = -1;
      if (note) hint(top,note);
      if (!matches.length) {
        add(results,"div","pc-blank",rows.length ? "No matching record. Try another search." : empty);
        return;
      }
      const last = Math.ceil(matches.length / size)-1;
      state.page = Math.min(state.page,last);
      const offset = state.page*size;
      for (const item of matches.slice(offset,offset+size)) record(results,item,mode);
      if (last) {
        const footer = apart(results);
        footer.classList.add("pc-pages");
        hint(footer,(offset+1)+"–"+Math.min(offset+size,matches.length)+" of "+matches.length);
        const controls = row(footer);
        button(controls,"Previous",{page:state.page-1}).disabled = state.page===0;
        button(controls,"Next",{page:state.page+1}).disabled = state.page===last;
      }
    }
    search.oninput = () => {
      state.pQuery = search.value;
      state.page = 0;
      refresh();
    };
    search.onchange = persist;
    refresh();
  }

  function timeline(parent, rows, cisco, label, gaps) {
    const step = state.period==="30" ? 6 : 1;
    const buckets = [];
    for (let i=0; i<Number(state.period); i+=step) {
      const from = calendarOffset(start(state.period),i);
      const to = calendarOffset(from,step-1);
      const count = items => items.filter(r => r.date >= from && r.date <= to).length;
      buckets.push({from,to,partial:gaps.some(d=>d>=from && d<=to),values:[count(cisco),count(rows)]});
    }
    heading(parent,"Cisco vs. "+label);
    const legend = row(parent,"pc-sub");
    for (const name of ["Cisco",label]) {
      const item = add(legend,"span");
      add(item,"i","pc-swatch "+(name==="Cisco" ? "pc-a" : "pc-b"));
      add(item,"span","",name);
    }
    const chart = add(parent,"div","pc-plot");
    const max = Math.max(1,...buckets.flatMap(b=>b.values));
    for (const bucket of buckets) {
      const group = add(chart,"div","pc-plot-group");
      const description = join(dateLabel(bucket.from),step>1 && "through "+dateLabel(bucket.to),
        "Cisco "+bucket.values[0]+" and "+label+" "+bucket.values[1],bucket.partial && "partial coverage");
      group.setAttribute("role","img");
      group.setAttribute("aria-label",description);
      group.title = description;
      const bars = add(group,"div","pc-pair");
      bucket.values.forEach((n,i)=>{
        const column = add(bars,"div","pc-col");
        add(column,"span","",n);
        add(column,"i",i===0 ? "pc-a" : "pc-b").style.height = 82*n/max+"px";
      });
      add(group,"span","",bucket.from.slice(5).replace("-","/")+(bucket.partial ? "*" : ""));
    }
    hint(parent,join(step===1 ? "Daily changes" : "Six-day periods by start date",
      gaps.length>0 && "* No comparison for "+gaps.map(d=>dateLabel(d)).join(", ")));
  }
  function grouped(rows, names=[]) {
    const groups = new Map(names.map(name => [name,[]]));
    for (const r of rows) {
      const key = brand(r);
      if (!groups.has(key)) groups.set(key,[]);
      groups.get(key).push(r);
    }
    return [...groups].sort((a,b)=>b[1].length-a[1].length || a[0].localeCompare(b[0]));
  }
  function ranking(p, rows, cisco) {
    const sorted = grouped(rows,state.scope==="Following" ? state.follow : []);
    const shown = sorted.slice(0,5);
    if (state.focus && !shown.some(([v])=>v===state.focus)) {
      shown.splice(4,1,sorted.find(([v])=>v===state.focus) || [state.focus,[]]);
    }
    shown.unshift(["Cisco",cisco]);
    const max = Math.max(...shown.map(([,items])=>items.length));
    heading(p,"Changes by vendor");
    const header = add(p,"div","pc-rank pc-sub");
    for (const title of ["Vendor","","Changes","IDs"]) add(header,"span","",title);
    const grid = add(p,"div","pc-bars");
    for (const [vendor,items] of shown) {
      const reference = vendor==="Cisco";
      const jump = reference ? () => showActivity({
        period:state.period,source:state.reg,vendor:"Cisco shared",area:"All sources"
      }) : {focus:state.focus===vendor ? "" : vendor,pQuery:"",kind:0};
      const line = button(grid,"",jump,reference ? null : state.focus===vendor,"pc-rank");
      line.setAttribute("aria-label",join(vendor,qty(items.length,"change"),qty(ids(items),"source ID")));
      add(line,"span","",vendor);
      track(line,items.length,max,reference);
      add(line,"b","",items.length);
      add(line,"span","",ids(items));
    }
    hint(p,join(sorted.length>5 && "Top vendors shown","IDs counted separately by registry"));
  }
  function changes() {
    const bar = apart(main);
    const from = start(state.period);
    const gaps = missing(state.period);
    const within = r => r.date>=from && r.date<=asOf;
    const base = shared.filter(r => within(r) && (state.reg==="All" || r.source===state.reg));
    const cisco = base.filter(r=>brand(r)==="Cisco");
    const other = base.filter(selected);
    const subset = other.filter(focused);
    const label = state.focus || (state.scope==="Following" ? "followed vendors" : "all other vendors");
    hint(bar,join(dateLabel(from)+" – "+dateLabel(asOf),
      (Number(state.period)-gaps.length)+" of "+state.period+" days compared","Observed changes"));
    select(bar,"reg","Comparison source",[["All","All 3 shared registries"],...registries],{pQuery:"",kind:0});
    const panels = add(main,"div","pc-panels");
    ranking(box(panels),other,cisco);
    timeline(box(panels),subset,cisco,label,gaps);
    const info = apart(main);
    heading(info,join(state.focus||state.scope,qty(ids(subset),"source ID")));
    hint(info,state.reg==="All" ? "NIAP PCL · CC Portal products · CSfC APL" : state.reg);
    const tiles = add(main,"div","pc-grid");
    kinds.forEach((title,i) => metric(tiles,i ? subset.filter(r=>type(r)===i).length : subset.length,
      title,{kind:i,pQuery:""},state.kind===i));
    const fits = r => !state.kind || type(r)===state.kind;
    const matches = subset.filter(fits).sort((a,b)=>b.date.localeCompare(a.date) || type(a)-type(b));
    if (!matches.length) {
      const others = base.filter(r=>brand(r) && brand(r)!=="Cisco" && fits(r));
      if (others.length) link(main,"Show "+others.length+" across all other vendors",
        {scope:"All vendors",focus:"",pQuery:""});
    }
    list(matches,"change","change",join(kinds[state.kind],state.focus||state.scope),
      "No matching events in the dates compared.");
    const eucc = data.events.filter(r=>within(r) &&
      (data.areas ? data.areas[r.source]==="eu" : /^(eucc|enisa)/i.test(r.source)));
    const foot = add(main,"div","pc-foot");
    const unknown = eucc.filter(r=>r.source==="EUCC Certificates" && !r.vendor);
    hint(foot,join("NATO tracks Cisco only",unknown.length ?
      qty(unknown.length,"EUCC certificate change")+" without a vendor name" : "EUCC is reviewed separately"));
    const euLabel = eucc.some(r=>/^enisa/i.test(r.source)) ? "EUCC / ENISA" : "EUCC";
    link(foot,"Review "+qty(eucc.length,euLabel+" change"),() => showActivity({
      period:state.period,source:"All",vendor:"All",area:"EUCC / ENISA"
    }));
  }

  function currentProducts() {
    if (!registries.includes(state.reg)) state.reg = niap;
    const group = products.filter(r=>selected(r) && focused(r));
    const filters = add(main,"div","pc-filter");
    const registryLabel = add(filters,"label","pc-sub","Registry");
    select(registryLabel,"reg","Product registry",
      registries.map(name=>[name,name+" ("+(missingSources.includes(name) ? "unavailable" :
        group.filter(r=>r.source===name).length)+")"]),
      {productFilter:"All",pQuery:""});
    if (missingSources.includes(state.reg)) return;
    const source = group.filter(r=>r.source===state.reg);
    const category = r => state.reg===csfc ? r.role : r.status;
    const choices = [...new Set(source.map(category).filter(Boolean))].sort();
    if (!choices.includes(state.productFilter)) state.productFilter = "All";
    if (choices.length > 1) {
      const label = add(filters,"label","pc-sub",state.reg===csfc ? "Component role" : "Listing status");
      select(label,"productFilter","Product status or role",["All",...choices],{pQuery:""});
    }
    const rows = source.filter(r => state.productFilter==="All" || category(r)===state.productFilter);
    rows.sort((a,b)=>Number(b.status==="In Progress")-Number(a.status==="In Progress") || a.title.localeCompare(b.title));
    const archived = source.filter(r=>r.niap_status==="Archived").length;
    const details = state.reg===niap ? registryTotals(source) :
      state.reg===csfc ? join(qty(ids(source),"linked NIAP ID"),qty(archived,"role")+" linked to archived NIAP records") :
      "Portal listings can also appear in NIAP.";
    list(rows,"item",state.reg===csfc ? "role listing" : "record",details);
  }
  function registryTotals(rows) {
    const count = status => rows.filter(r=>r.status===status).length;
    const review = count("In Review");
    return join(count("Certified")+" certified",count("In Progress")+" in progress",review>0 && review+" in review");
  }
  function profileComparison() {
    const panel = box(main,"pc-stack");
    if (!profileKeys.length) {
      hint(panel,"No current NIAP profile records are available.");
      return;
    }
    const keys = profileKeys.map(id => [id,join(profileName(id),profiles[id]?.[1])]);
    select(panel,"profile","NIAP Protection Profile, module or package",keys,
      {ppVendor:"",pQuery:""},"pc-wide");
    const all = current.filter(r=>r.pps?.includes(state.profile));
    const cisco = all.filter(r=>brand(r)==="Cisco");
    const others = all.filter(r=>selected(r) && focused(r));
    const people = state.focus ? [state.focus] : state.scope==="Following" ? state.follow : [];
    const groups = [["Cisco",cisco], ...grouped(others,people)];
    const max = Math.max(...groups.map(([,items])=>items.length));
    const title = apart(panel);
    heading(title,"Active NIAP records");
    hint(title,join("All vendors",registryTotals(all)));
    const header = add(panel,"div","pc-rank pc-profile pc-sub");
    for (const caption of ["Vendor","Total","Certified","In progress"]) add(header,"span","",caption);
    const grid = add(panel,"div","pc-bars");
    if (!groups.some(([vendor])=>vendor===state.ppVendor)) state.ppVendor="";
    for (const [vendor,items] of groups.slice(0,8)) {
      const line = button(grid,"",{ppVendor:vendor===state.ppVendor ? "" : vendor,pQuery:""},
        vendor===state.ppVendor,"pc-rank pc-profile");
      line.setAttribute("aria-label",join(vendor,qty(items.length,"record"),registryTotals(items)));
      add(line,"span","",vendor);
      const total = add(line,"span","pc-pp-total");
      track(total,items.length,max,vendor==="Cisco");
      add(total,"span","",items.length);
      add(line,"b","",items.filter(r=>r.status==="Certified").length);
      add(line,"b","",items.filter(r=>r.status==="In Progress").length);
    }
    if (groups.length>8) hint(panel,"Cisco and seven leading vendors shown. Choose a vendor above to compare it directly.");
    hint(panel,join("NIAP profile ID "+state.profile,profiles[state.profile]?.[1]));
    const rows = [...cisco,...others].filter(r=>!state.ppVendor || brand(r)===state.ppVendor);
    list(rows,"item","record",state.ppVendor || "Cisco and selected vendors");
  }
  function dates() {
    if (state.reg!==portal && state.reg!==niap) state.reg="All";
    const bar = apart(main);
    heading(bar,"Published dates for active records");
    select(bar,"reg","Deadline registry",[
      ["All","Both registries"],[portal,"CC Portal archives"],[niap,"NIAP sunsets"]
    ],{horizon:"All",pQuery:""});
    if (missingSources.includes(state.reg) || [niap,portal].every(name=>missingSources.includes(name))) return;
    const rows = products.filter(r => (r.source===portal || r.source===niap) && selected(r) && focused(r)
      && r.deadline && r.deadline>=asOf && (state.reg==="All" || state.reg===r.source))
      .sort((a,b)=>a.deadline.localeCompare(b.deadline));
    const within = days => days==="All" ? rows : rows.filter(r=>r.deadline<=calendarOffset(asOf,Number(days)));
    const tiles = add(main,"div","pc-grid pc-four");
    for (const days of ["30","60","90","All"]) {
      metric(tiles,within(days).length,days==="All" ? "All known dates" : "Within "+days+" days",
        {horizon:days,pQuery:""},state.horizon===days);
    }
    hint(main,"Counts cover records with a published date. One product may appear in both registries.");
    const empty = rows.length ? "No dates in this window. Next known date · "+dateLabel(rows[0].deadline,true) :
      "No future date is listed for this selection.";
    list(within(state.horizon),"due","date",state.focus||state.scope,empty);
  }

  function render() {
    const section = document.getElementById("competitors");
    if (!section) return;
    section.replaceChildren();
    main = add(section,"div","pc-content");
    const head = apart(main);
    const title = add(head,"div");
    add(title,"h2","","Competitor dashboard");
    hint(title,state.view===views[0] ? "Changes in shared registries" : "Current listings as of "+dateLabel(asOf,true));
    if (state.view===views[0]) options(head,"period",[["7","7 days"],["30","30 days"]],{kind:0,pQuery:""});
    if (missingSources.length) {
      const note = catalogUnavailable ?
        "Competitor catalog unavailable. Recorded changes are still available. Current products, Protection Profiles and upcoming dates cannot be shown." :
        "Current listings unavailable for " + missingSources.join(", ") + ". Recorded changes are still available.";
      const warning = add(main,"p","notice",note);
      warning.id = "competitor-warning";
      warning.setAttribute("role","status");
    }
    manage();
    const bar = add(main,"div","pc-tabs");
    for (const view of views) {
      const tab = button(bar,view,{view,kind:0,pQuery:"",ppVendor:"",reg:view===views[1] ? niap : "All",
        productFilter:"All",horizon:"All"},state.view===view);
      if (catalogUnavailable && view !== views[0]) {
        tab.disabled = true;
        tab.setAttribute("aria-describedby","competitor-warning");
      }
    }
    [changes,currentProducts,profileComparison,dates][views.indexOf(state.view)]();
  }
  function open(params={}) {
    restore({...state,...reset,...params});
    state.editing=false;
    state.page=0;
    persist();
    render();
  }
  return {render, isFollowed, open};
})();
