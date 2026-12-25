"""Priority matches use public record content, without fetching linked documents."""
import importlib
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def app(monkeypatch):
    # Other suites replace these imports with small configuration/HTTP stubs.
    for name in ("config", "differ", "collector", "bs4", "bs4.BeautifulSoup"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    return SimpleNamespace(**{name: importlib.import_module(name)
                              for name in ("config", "differ", "collector")})


def test_aliases_use_one_canonical_label_in_both_scans(app):
    text = "Post Quantum · post-quantum · post‑quantum · ML KEM · ML–DSA · SLH DSA · quantum resistant"
    expected = {"post-quantum", "ML-KEM", "ML-DSA", "SLH-DSA", "quantum-resistant"}
    alert, = app.differ.flag_alerts({"cctl_labs": {"test": [{"title": text}]}})
    assert sorted(alert["matched_keywords"]) == sorted(expected)
    assert sorted(app.collector.cc_relevance_matches(text)) == sorted(expected)


def test_standards_variants_and_word_boundaries(app):
    text = "FIPS PUB 186-4, FIPS Pub. 186–5, FIPS 203/ FIPS 204, FIPS PUB 205, CNSA and PQC"
    alert, = app.differ.flag_alerts({"niap": {"news": {"added": [{"title": text}]}}})
    assert set(alert["matched_keywords"]) == {
        "FIPS 186-4", "FIPS 186-5", "FIPS 203", "FIPS 204", "FIPS 205", "CNSA", "PQC",
    }
    assert "record_id" not in alert
    assert "FIPS 205" in app.collector.cc_relevance_matches(text)
    noise = "FIPS 2030, FIPS 186-40, XPQCTest, CNSAs, CPP_APP_SW_V1.0, IPsec, TLS and VPN"
    assert app.differ.flag_alerts({"niap": {"news": {"added": [{"title": noise}]}}}) == []


@pytest.mark.parametrize("change", ["added", "sunset_changes"])
def test_niap_profile_ids_and_full_names(app, change):
    families = list(app.config.NIAP_PQC_PP_PATTERNS)
    assert set(families) <= set(app.config.WATCH_KEYWORDS)
    rows = [dict(pp_id=i, pp_short_name=f"{family}_v2.0") for i, family in enumerate(families)]
    rows.extend([dict(pp_id=21, pp_short_name="MOD_WLANC_v1.0"),
                 dict(pp_id=22, pp_short_name="MOD_WLAN_AS_v1.0"),
                 dict(pp_id=23, pp_short_name="GENERIC", pp_name="Profile for TLS 1.3")])
    alerts = app.differ.flag_alerts({"niap": {"pps": {change: rows}}})
    assert len(alerts) == len(rows)
    for alert, row, term in zip(alerts, rows, families + ["MOD_WLAN", "MOD_WLAN", "TLS 1.3"]):
        assert alert["record_id"] == str(row["pp_id"])
        assert term in alert["matched_keywords"]


@pytest.mark.parametrize("change", ["added", "revised", "newly_archived", "removed"])
def test_td_uses_current_requirements_and_profile_names(app, change):
    td = dict(identifier="TD1052", title="Separation of test definitions", related_to="CPP_ND_V3.0E-SD",
              protection_profile=[dict(pp_short_name="MOD_VPNGW_v2.0", pp_overview="FIPS 205")],
              sunset_protection_profile=[dict(pp_name="Reference to ML-KEM")],
              old_values={"title": "CNSA"})
    alert, = app.differ.flag_alerts({"niap": {"tds": {change: [td]}}})
    assert alert["record_id"] == alert["detail"] == "TD1052"
    assert set(alert["matched_keywords"]) == {"CPP_ND", "MOD_VPNGW", "ML-KEM"}


@pytest.mark.parametrize("section", ["events", "news"])
def test_announcement_matches_visible_html_only(app, section):
    row = dict(id=3430, title="Policy update", announcement=(
        '<a href="/PQC">More</a><style>.CNSA {}</style><script>FIPS 204</script>'
        '<p>Post&nbsp;<b>Quantum</b> changes to ML&#8209;KEM</p>'))
    alert, = app.differ.flag_alerts({"niap": {section: {"added": [row]}}})
    assert alert["record_id"] == "3430"
    assert set(alert["matched_keywords"]) == {"post-quantum", "ML-KEM"}
    assert alert["title"] == "Policy update" and alert["detail"] == ""


def test_policy_includes_addendum_prose_but_ignores_filenames_and_hashes(app):
    item = dict(policy_num=33, policy_title="Policy #33", description="PQC",
                addendums=[dict(policy_title="FIPS 203", filename="ML-KEM.pdf", document_sha256="CNSA")])
    alert, = app.differ.flag_alerts({"niap": {"policies": {"revised": [item]}}})
    assert alert["record_id"] == "33"
    assert set(alert["matched_keywords"]) == {"PQC", "FIPS 203"}
