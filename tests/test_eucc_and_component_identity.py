"""Offline continuity checks for EUCC pages and NSA component identities."""
import copy
import importlib
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def app(monkeypatch):
    # Isolate real HTML parsing and settings from other test modules' stubs.
    for name in ("config", "bs4", "collector", "source_health", "differ"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    cfg = importlib.import_module("config")
    cfg.EUCC_PAGES = {"certificates": "/certificates_en"}
    cfg.PAGE_RETRY_DELAYS = ()
    collector = importlib.import_module("collector")
    monkeypatch.setattr(collector, "get_html", Mock(side_effect=AssertionError("network disabled")))
    return SimpleNamespace(c=collector, cfg=cfg, health=importlib.import_module("source_health"),
                           differ=importlib.import_module("differ"))


def listing(app, start, size=50, pages=(), header=""):
    cards = "".join(
        f'<article class="ecl-card"><div class="ecl-content-block__title">'
        f'<a href="/certificates/{i}">{"Cisco" if i == 171 else "Model"} {i}</a></div></article>'
        for i in range(start, start + size))
    links = "".join(f'<a href="?sort=date&amp;page={n}">{n + 1}</a>' for n in pages)
    return app.c.BeautifulSoup(
        f'<main><div class="view-header">{header}</div>{cards}'
        f'<nav class="ecl-pagination">{links}</nav></main>', "html.parser")


def read(app, *pages):
    url = app.cfg.EUCC_CERTIFICATES_URL
    expected = [url] + [f"{url}?page={i}" for i in range(1, len(pages))]
    app.c.get_html = Mock(side_effect=pages)
    result = app.c.collect_eucc()
    assert [call.args[0] for call in app.c.get_html.call_args_list] == expected
    return result


def prefix(app):
    return listing(app, 0, pages=[1]), listing(app, 50, pages=[2]), listing(app, 100)


def test_missing_next_on_full_page_does_not_lose_last_certificates(app):
    data = read(app, *prefix(app), listing(app, 150, 22))
    assert data["certificates_all_pages"]
    assert len(data["pages"]["certificates"]) == 172
    assert [r["name"] for r in data["cisco_certs"]] == ["Cisco 171"]


def test_enisa_heading_total_checks_unique_rows_even_when_final_page_is_short(app):
    header = "<h2>EU Cybersecurity Certificates <span> (172)</span></h2>"
    pages = [listing(app, start, header=header) for start in (0, 50, 100)]
    # Drupal's range label is not a total. One duplicated listing leaves only
    # 171 distinct records, even though the number of cards matches the heading.
    short = listing(app, 149, 22, header=header + "<div>Showing results 150 to 172</div>")
    assert not read(app, *pages, short)["certificates_all_pages"]
    valid = listing(app, 150, 22, header=header)
    assert len(read(app, *pages, valid)["pages"]["certificates"]) == 172


def test_current_page_marker_must_advance_even_if_results_shift(app):
    wrong = '<li class="ecl-pagination__item--current"><span class="ecl-pagination__text--summary">1</span></li>'
    data = read(app, listing(app, 0, pages=[1]), listing(app, 1, 49, header=wrong))
    assert not data["certificates_all_pages"]


@pytest.mark.parametrize("tail", ["failed", "no cards", "repeat", "unreadable card", "wrong total"])
def test_incomplete_certificates_keep_prior_data_and_suppress_false_removals(app, tail):
    prior = read(app, *prefix(app), listing(app, 150, 22))
    final = {
        "failed": None,
        "no cards": listing(app, 150, 0),
        "repeat": listing(app, 100),
        "unreadable card": listing(app, 150, 21, header='<article class="ecl-card"></article>'),
        "wrong total": listing(app, 150, 22, header="171 results"),
    }[tail]
    raw = read(app, *prefix(app), final)
    assert raw["certificates_all_pages"] is False and not raw["pages"]["certificates"]
    checks = app.health.retain_pages({"eucc": raw}, {"eucc": prior})
    assert checks["eucc"]["pages.certificates"]["status"] == "stale"
    assert raw == prior
    changes = app.differ.diff_eucc(prior, raw)
    assert not changes["cisco_removed"] and not changes["pages"].get("certificates")


@pytest.mark.parametrize("evidence", ["count", "empty result"])
def test_confirmed_exact_multiple_still_reports_genuine_removals(app, evidence):
    prior = read(app, *prefix(app), listing(app, 150, 22))
    pages = list(prefix(app))
    if evidence == "count":
        pages[-1] = listing(app, 100, header="Showing 101–150 of 150")
    else:
        pages.append(listing(app, 150, 0, header='<div class="view-empty">No results</div>'))
    current = read(app, *pages)
    checks = app.health.retain_pages({"eucc": current}, {"eucc": prior})
    assert checks["eucc"]["pages.certificates"]["status"] == "healthy"
    changes = app.differ.diff_eucc(prior, current)
    assert len(changes["pages"]["certificates"]["removed"]) == 22
    assert [r["name"] for r in changes["cisco_removed"]] == ["Cisco 171"]


def test_advertised_page_is_required_even_when_intermediate_pager_is_missing(app):
    first = listing(app, 0, 3, pages=[1, 2])
    data = read(app, first, listing(app, 3, 3), listing(app, 6, 0, header="0 results"))
    assert not data["certificates_all_pages"]


def test_inconsistent_result_totals_and_page_cap_do_not_publish_a_prefix(app):
    data = read(app, listing(app, 0, header="172 results"), listing(app, 50, header="173 results"))
    assert not data["certificates_all_pages"]
    app.cfg.EUCC_MAX_CERT_PAGES = 3
    data = read(app, *prefix(app))
    assert not data["certificates_all_pages"]


URL = "https://www.niap-ccevs.org/products/2026.1096"
OTHER_ROUTE = "https://www.niap-ccevs.org/Products/International-Product/2026.1096/?ref=1#details"


def model(name, href=URL, role="Firewall", version="1"):
    return dict(name=name, type=role, href=href, text=f"{role} | Vendor | {name} | {version}", version=version)


def test_niap_routes_preserve_distinct_models_and_roles_and_only_report_true_edits(app):
    old = [model("Model A"), model("Model B"), model("Model C"), model("Model A", role="VPN")]
    new = [model("Model B", OTHER_ROUTE, version="2"), model("Model A", OTHER_ROUTE),
           model("Model D", OTHER_ROUTE)]
    original = copy.deepcopy((old, new))
    diff = app.differ._diff_csfc_apl(old, new)
    assert [(r["name"], r["type"]) for r in diff["added"]] == [("Model D", "Firewall")]
    assert {(r["name"], r["type"]) for r in diff["removed"]} == {("Model C", "Firewall"), ("Model A", "VPN")}
    update, = diff["updated"]
    assert update["name"] == "Model B" and update["old_values"]["version"] == "1"
    assert "href" not in update["changed_fields"] and update["href"] == OTHER_ROUTE
    assert original == (old, new)


@pytest.mark.parametrize("other", [
    "https://www.niap-ccevs.org/products/2026.1097",
    "https://www.niap-ccevs.org/products/2026",
    "https://fake-niap-ccevs.org/products/2026.1096",
    "https://www.niap-ccevs.org@unrelated.example/products/2026.1096",
    "https://www.niap-ccevs.org/products/2026.1096/extra",
])
def test_another_record_or_non_registry_link_remains_distinct(app, other):
    old, new = model("A"), model("A", other)
    assert app.differ._diff_csfc_apl([old], [new]) == {"removed": [old], "added": [new], "updated": []}


def test_niap_url_change_and_role_rename_do_not_duplicate_a_listing(app):
    old = app.health.component_rows([model("A", role="Certification Authority")])
    new = app.health.component_rows([model("A", OTHER_ROUTE, "Certificate Authority")])
    assert old[0]["product_id"] == new[0]["product_id"] == "2026.1096"
    current, checks = {"pages": {"apl": new}}, {}
    app.health._component_role_guards(current, old, new, checks)
    assert current["pages"]["apl"] == new
    result = app.differ._diff_csfc_apl(old, new)
    assert not result["added"] and not result["removed"]
    assert result["updated"][0]["old_values"]["type"] == "Certification Authority"


def test_changed_url_does_not_hide_a_move_between_existing_roles(app):
    others = [model("B"), model("C", role="VPN")]
    old, new = model("A"), model("A", OTHER_ROUTE, role="VPN")
    result = app.differ._diff_csfc_apl(others + [old], others + [new])
    assert result == {"removed": [old], "added": [new], "updated": []}
