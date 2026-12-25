"""Regression tests for alert tier labeling (emailer._alert_tier).

Policy (from the 2026-07-09 double-alert incident): broad standards
identifiers such as "FIPS 140-3" tier as 2 (standards), not 1 (Cisco);
only genuine Cisco keyword matches are tier 1.

The CMVP MIP filtering tests that used to live here were removed along
with the NIST/CMVP domain itself.
"""
import sys

# This file sorts alphabetically before test_differ.py, so it may be the
# first to import differ/emailer. Configure the shared config stub (installed
# by conftest.py) with the same values test_differ.py's stub uses BEFORE the
# import — otherwise differ binds a bare MagicMock whose default __iter__ is
# empty, silently disabling every keyword check for the rest of the session.
_cfg = sys.modules["config"]
for _name, _value in {
    "WATCH_KEYWORDS": ["NDcPP", "CSfC", "FIPS 140-3", "TLS 1.3"],
    "NEWS_CATEGORY_KEYWORDS": {
        "POLICY": ["policy"], "PUBLICATION": ["publication"], "NEWS": [],
    },
    "CISCO_VENDOR_KEYWORDS": ["cisco"],
    "NDCPP_PP_KEYWORDS": ["CPP_ND"],
    "CSFC_PRODUCT_LIST_URL": "https://nsa.gov/csfc",
    "NATO_NIAPCL_URL": "https://nato.int/niapcl",
    "EUCC_REQUIREMENTS_URL": "https://enisa.eu/eucc",
    "EUCC_CERTIFICATES_URL": "https://enisa.eu/certs",
}.items():
    setattr(_cfg, _name, _value)

import emailer  # noqa: E402 — must come after config stub


def test_fips_140_3_alone_is_tier2_not_cisco():
    alert = {"matched_keywords": ["FIPS 140-3"]}
    assert emailer._alert_tier(alert) == 2


def test_cisco_keyword_is_tier1():
    alert = {"matched_keywords": ["cisco"]}
    assert emailer._alert_tier(alert) == 1


def test_direct_cisco_items_are_separate_from_relevant_topics_across_channels():
    alerts = [
        dict(source="CCTL Labs", kind="new", title="Industry event", matched_keywords=["emergency"]),
        dict(source="NIAP TD", kind="updated", title="FCS_CKM update", matched_keywords=["FCS_CKM"]),
        dict(source="NIAP PCL", kind="archived", title="Router", reason="Cisco listing changed"),
    ]
    subject, body = emailer.build_alert_email(alerts)
    for message in (subject, body, emailer.build_webex_alert(alerts), emailer.build_webhook_alert(alerts)):
        assert (message.index("Cisco activity") < message.index("Certification and standards")
                < message.index("Industry intelligence"))
    for message in (subject, body, emailer.build_webex_alert(alerts)):
        assert "Cisco activity (1)" in message and "Certification and standards (1)" in message
        assert "Industry intelligence (1)" in message
    assert "Cisco activity" not in emailer.build_webex_alert(alerts[:2])
