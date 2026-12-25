"""Identify priority items already covered by dedicated notifications."""


def covered_by(alert: dict, notices: dict[str, list[dict]]) -> bool:
    """Only suppress an alert for the same source and record.

    Older saved alerts may lack a history ID or a record ID. Use the record
    URL in that case, with a unique title as the last resort for legacy data.
    """
    source = alert.get("source")
    if source == "NIAP PP":
        source = "NIAP Protection Profiles"
    rows = notices.get(source)
    if not rows:
        return False
    # Only new decisions get a dedicated Webex message. An archived decision
    # may share the exact title of its replacement (TD1059 and TD1071).
    if source == "NIAP TD" and alert.get("kind") in ("archived", "removed", "updated"):
        return False

    import pulse_events as pe
    day = alert.get("date")
    records = [pe.record(day, source, "new", row) for row in rows]
    if alert.get("event_id") and day:
        return any(r["id"] == alert["event_id"] for r in records)
    if alert.get("record_id"):
        return any(r["product_id"] == str(alert["record_id"]) for r in records)

    url = alert.get("url")
    if url and url != pe.SOURCES.get(source):
        matches = [r for r in records if r["url"] == url]
        if len(matches) == 1:
            return True
        if not matches and any(r["url"] and r["url"] != pe.SOURCES.get(source) for r in records):
            return False
    title = pe.clean(alert.get("title"))
    return bool(title) and sum(
        title in (r["title"], row.get("pp_short_name")) for r, row in zip(records, rows)
    ) == 1
