"""CC Portal document enrichment must not trigger product or profile changes."""
import importlib
import json
import sys

import pytest


@pytest.fixture
def modules(monkeypatch):
    for name in ("config", "collector", "differ", "competitor_data", "source_health"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    return tuple(importlib.import_module(name) for name in ("collector", "differ", "competitor_data"))


def test_portal_link_rollout_preserves_change_counts(modules):
    collector, differ, catalog = modules
    product = {"id": "2026.0031", "vendor_name": "Vendor", "name": "Gateway",
               "pdf_cert": "Cert.pdf", "pdf_st": "Target (2).pdf", "pps": "2024.0001"}
    profile = {"ID": "2024.0001", "Name": "Network", "PDF_PP": "Network PP.pdf",
               "PDF_SD": "SD.pdf", "PDF_Cert": "Profile Certificate.pdf"}
    rows = {
        "products": collector.parsecc_products("let productList = " + json.dumps([product])),
        "pps": collector.parsecc_pps("let ppList = " + json.dumps([profile])),
    }
    for key, compare in (("products", differ.diff_cc_products), ("pps", differ.diff_cc_pps)):
        before = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows[key]]
        assert compare(before, rows[key]) == {"added": []}
        assert compare(rows[key], before) == {"added": []}
        after = [dict(rows[key][0], name="Revision")]
        assert compare(before, after)["updated"][0]["changed_fields"] == ["name"]
    result = catalog.build_catalog({"cc_portal": rows})
    assert result == catalog.public_catalog(result)
    assert result["products"][0]["target"] == "Target (2).pdf"
    assert result["portal_profiles"] == {"2024.0001": {
        "profile": "Network PP.pdf", "certificate": "Profile Certificate.pdf", "support": "SD.pdf"}}


@pytest.mark.parametrize("value", ["https://example.org/file.pdf", "../private.pdf",
                                   "%2fprivate.pdf", "url?token=private.pdf", "incomplete.pdf.crdownload",
                                   "attachment.docx", ["private.pdf"], None])
def test_public_catalog_only_exposes_portal_pdf_filenames(modules, value):
    _, _, catalog = modules
    raw = {"products": [{"source": catalog.PORTAL, "title": "Gateway", "vendor": "Vendor",
                         "product_id": "001", "target": value}],
           "portal_profiles": {"2": {"support": value, "secret": "private.pdf"},
                               "untrusted": {"profile": "private.pdf"}}}
    public = catalog.public_catalog(raw)
    assert "target" not in public["products"][0]
    assert "portal_profiles" not in public
