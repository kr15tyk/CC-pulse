"""Restore validated NIAPCL links from local records, without contacting NATO."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess


PRODUCT_URL = r"https://www\.ia\.nato\.int/niapc/Product/[A-Za-z0-9][A-Za-z0-9_+.-]*"
INDEX = Path("links/nato.json")


def name_key(product: dict) -> str:
    return " ".join(str(product.get("name") or "").split()).casefold()


def valid_link(url):
    return isinstance(url, str) and bool(re.fullmatch(PRODUCT_URL, url, re.IGNORECASE))


def _historical_catalogue(store):
    # A text-only capture may have replaced all URLs. Its parent commit
    # still has the preceding snapshot, even after the 30-day rotation.
    if not (store / ".git").exists():
        return
    result = subprocess.run([
        "git", "-C", str(store), "log", "--format=%H", "--name-only",
        "--grep=NATO Cisco baseline update via issue", "--", "*.json",
    ], text=True, capture_output=True)
    if result.returncode:
        return
    for line in result.stdout.splitlines():
        if re.fullmatch(r"[0-9a-f]{40,64}", line):
            revision = line
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", line):
            prior = subprocess.run(["git", "-C", str(store), "show", f"{revision}^:{line}"],
                                   capture_output=True)
            if prior.returncode == 0:
                yield json.loads(prior.stdout)


def catalogue(snapshot_dir):
    """Read the durable index, recovering its initial contents from available history."""
    store = Path(snapshot_dir)
    if (store / INDEX).is_file():
        return {key: url for key, url in json.loads((store / INDEX).read_text()).items()
                if valid_link(url)}

    links = {}
    for snapshot in _historical_catalogue(store):
        for row in snapshot.get("nato", {}).get("cisco_products", []):
            if valid_link(row.get("link")):
                links.setdefault(name_key(row), row["link"])
    # A detached export may have no Git history. Search newest to oldest.
    if not links:
        for path in sorted(store.glob("????-??-??.json"), reverse=True):
            for row in json.loads(path.read_text()).get("nato", {}).get("cisco_products", []):
                if valid_link(row.get("link")):
                    links.setdefault(name_key(row), row["link"])
    return links


def fill_missing(products, links):
    """Use only an exact normalized name and never reuse a URL in one capture."""
    used = {row["link"].casefold() for row in products if row.get("link")}
    for row in products:
        url = links.get(name_key(row))
        if not row.get("link") and valid_link(url) and url.casefold() not in used:
            row["link"] = url
            used.add(url.casefold())


def with_product_links(products, snapshot_dir):
    """Return a copy for rendering without mutating the snapshot or writing any files."""
    result = [dict(row) for row in products]
    for row in result:
        if not valid_link(row.get("link")):
            row["link"] = None
    if any(not row["link"] for row in result):
        fill_missing(result, catalogue(snapshot_dir))
    return result
