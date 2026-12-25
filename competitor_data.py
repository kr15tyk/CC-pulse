"""Current public registry listings used by the dashboard's vendor comparisons."""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import unquote

import config
from pulse_events import niap_sunset_context
from source_health import component_rows


NIAP = "NIAP PCL"
PORTAL = "CC Portal Products"
CSFC = "CSfC APL"
ACTIVE = ("Certified", "In Progress", "In Review")
_PUBLIC_TEXT = (
    "source", "vendor", "title", "status", "profile", "detail", "scheme", "lab",
    "role", "version", "niap_status", "deadline_type",
)


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _rows(value):
    return (row for row in _list(value) if isinstance(row, dict))


def _text(value):
    if not isinstance(value, str):
        return ""
    return " ".join(re.sub(r"[\x00-\x1f\ud800-\udfff]", " ", value).split())


def _number(value):
    # Preserve dotted certificate IDs and leading zeros. Floats lose precision.
    value = str(value) if type(value) is int else _text(value)
    return value if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) else ""


def _date(value):
    try:
        return date.fromisoformat(_text(value)[:10]).isoformat()
    except ValueError:
        return ""


def _link(source, pid, url):
    # Construct product links from the registry ID, never from a printed VID.
    if source == NIAP:
        path = "international-product/" if "." in pid else ""
        return f"{config.NIAP_BASE}/products/{path}{pid}"
    if source == CSFC:
        return config.CSFC_PRODUCT_LIST_URL
    if isinstance(url, str) and re.fullmatch(
        r"https://www\.commoncriteriaportal\.org/[^\\\s?#<>\x00-\x1f\ud800-\udfff]+", url
    ):
        return url
    return ""


def _pdf(value):
    """Only a local filename. The dashboard supplies the registry host and directory."""
    if not isinstance(value, str):
        return ""
    name = value.strip()
    if len(name) > 512 or not re.fullmatch(r'[^/\\:?#%<>\x00-\x1f\ud800-\udfff]+\.pdf', name, re.I):
        return ""
    return name


def _profile_files(rows):
    files = {}
    prefix = "https://www.commoncriteriaportal.org/nfs/ccpfiles/files/ppfiles/"
    for row in _rows(rows):
        key = _number(row.get("id"))
        if not key:
            continue
        pdf = _text(row.get("pdf"))
        files[key] = {
            "profile": unquote(pdf[len(prefix):]) if pdf.startswith(prefix) else "",
            "certificate": row.get("_pp_certificate"),
            "support": row.get("_supporting_document"),
        }
    return files


def _profiles(row, names):
    ids, labels = [], []
    for ref in _rows(row.get("protection_profiles")):
        pid = _number(ref.get("pp_id"))
        short = _text(ref.get("pp_short_name"))
        if pid:
            if pid not in names:
                names[pid] = [short or pid, _text(ref.get("pp_name"))]
            ids.append(pid)
            short = names[pid][0]
        if short:
            labels.append(short)
    return {"pps": list(dict.fromkeys(ids)), "profile": ", ".join(dict.fromkeys(labels))}


def _components(csfc):
    rows = csfc.get("apl_structured")
    if not _list(rows):
        rows = _mapping(csfc.get("pages")).get("apl")
    # The normalizer reads legacy pipe-delimited rows too. Pass only its
    # expected scalar inputs, so malformed cells can't hide other listings.
    fields = ("type", "vendor", "name", "version", "lab", "href", "link",
              "text", "raw_text", "certification_date")
    filtered = []
    for row in _rows(rows):
        item = {k: value for k in fields if (value := _text(row.get(k)))}
        if not (item.get("href") or item.get("link")):
            # Normalized rows may already have an ID. An explicit product
            # link, when supplied, always takes precedence over this value.
            item["product_id"] = _number(row.get("product_id"))
        filtered.append(item)
    return component_rows(filtered)


def build_catalog(snapshot, *, as_of=None):
    """Keep registries separate. An archived PCL product can remain on the APL."""
    snapshot = _mapping(snapshot)
    if as_of is None:
        as_of = snapshot.get("collected_at")
    niap = _mapping(snapshot.get("niap"))
    pcl = {pid: row for row in _rows(niap.get("pcl")) if (pid := _number(row.get("product_id")))}
    portal_rows = _mapping(snapshot.get("cc_portal")).get("products")
    portal = {pid: row for row in _rows(portal_rows) if (pid := _number(row.get("id")))}
    names = {pid: [_text(row.get("pp_short_name")) or pid, _text(row.get("pp_name"))]
             for row in _rows(niap.get("pps")) if (pid := _number(row.get("pp_id")))}
    products = []
    for pid, row in pcl.items():
        status = _text(row.get("status_sort"))
        if status not in ACTIVE:
            continue
        imported = row.get("from_cc_portal") is True
        detail = ""
        if imported:
            detail = "Also listed on the CC Portal" if pid in portal else "Imported from the CC Portal"
        products.append(dict(
            source=NIAP, product_id=pid, vendor=row.get("vendor_id_name"), title=row.get("product_name"),
            status=status, lab=row.get("assigned_lab_name"), certified=row.get("certification_date"),
            deadline=row.get("sunset_date"), deadline_type="Sunset", detail=detail,
            from_cc_portal=imported, vid=row.get("v_id"), **_profiles(row, names),
            **niap_sunset_context(row, as_of),
        ))
    for pid, row in portal.items():
        scheme = _text(row.get("scheme"))
        # The Portal uses a separate ID namespace. Never resolve these via NIAP.
        products.append(dict(
            source=PORTAL, product_id=pid, vendor=row.get("vendor"), title=row.get("name"),
            status="Listed", scheme=scheme, detail=f"Scheme · {scheme}" if scheme else "",
            profile=", ".join(filter(None, map(_number, _list(row.get("pps"))))),
            deadline=row.get("archive_date"), deadline_type="Archive",
            certified=row.get("certified"), url=row.get("link"), target=row.get("_security_target"),
        ))
    for row in _components(_mapping(snapshot.get("csfc"))):
        pid = _number(row.get("product_id"))
        linked = pcl.get(pid, {})
        products.append(dict(
            source=CSFC, product_id=pid, vendor=row.get("vendor"), title=row.get("name"),
            role=row.get("type"), version=row.get("version"), status="Listed",
            lab=row.get("lab") or linked.get("assigned_lab_name"), niap_status=linked.get("status_sort"),
            vid=row.get("v_id") or linked.get("v_id"), certified=linked.get("certification_date"),
            **_profiles(linked, names),
        ))
    return public_catalog({"products": products, "pp": names,
                           "portal_profiles": _profile_files(_mapping(snapshot.get("cc_portal")).get("pps"))})


def public_catalog(catalog, safe_url=None):
    """Allowlist public scalar fields and referenced NIAP profiles at the HTML boundary."""
    catalog = _mapping(catalog)
    products, pp = [], {}
    names = _mapping(catalog.get("pp"))
    for row in _rows(catalog.get("products")):
        item = {k: value for k in _PUBLIC_TEXT if (value := _text(row.get(k)))}
        source = item.get("source")
        pid = _number(row.get("product_id"))
        if source not in (NIAP, PORTAL, CSFC) or not item.get("vendor") or not item.get("title"):
            continue
        if source == CSFC and not item.get("role"):
            continue
        if not pid or (source == NIAP and item.get("status") not in ACTIVE):
            continue
        item["product_id"] = pid
        if source == NIAP and row.get("from_cc_portal") is True:
            item["from_cc_portal"] = True
        if (vid := _number(row.get("vid"))) and vid != pid:
            item["vid"] = vid
        for field in ("deadline", "certified"):
            if stamp := _date(row.get(field)):
                item[field] = stamp
        if "deadline" not in item:
            item.pop("deadline_type", None)
        if (source == NIAP and item.get("status") == "Certified" and row.get("past_sunset") is True
                and item.get("deadline_type") == "Sunset" and item.get("deadline")):
            item.update(past_sunset=True, sunset_date=item["deadline"])
            count = row.get("maintenance_count")
            if type(count) is int and count > 0:
                item["maintenance_count"] = count
        if source == PORTAL:
            if target := _pdf(row.get("target")):
                item["target"] = target
        else:
            ids = [key for key in map(_number, _list(row.get("pps"))) if key]
            if ids:
                item["pps"] = ids
            for key in ids:
                pair = _list(names.get(key))
                if len(pair) == 2:
                    pp[key] = [_text(pair[0]) or key, _text(pair[1])]
        link = _link(source, pid, row.get("url"))
        if link and safe_url:
            link = safe_url(link)
        if link:
            item["url"] = link
        products.append(item)
    # Portal profile IDs are independent of NIAP profile IDs. Store each
    # profile's documents once, even if many products reference the same ID.
    result = {"products": products, "pp": pp}
    documents = {}
    for key, row in _mapping(catalog.get("portal_profiles")).items():
        if pid := _number(key):
            files = {k: name for k in ("profile", "certificate", "support")
                     if (name := _pdf(_mapping(row).get(k)))}
            if files:
                documents[pid] = files
    if documents:
        result["portal_profiles"] = documents
    return result
