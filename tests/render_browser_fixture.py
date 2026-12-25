"""Render the working tree's dashboard from synthetic records, without collecting or sending."""
from pathlib import Path
import sys
from unittest.mock import patch

import dashboard
import pulse_events


DAY = "2026-12-24"


def render(directory, capture):
    # Enough listings to exercise pagination even on days with very few changes.
    profile = dict(pp_id=81, pp_short_name="CPP_ND_V3.0E", pp_name="Network Devices")
    products = [dict(product_id=i, product_name=f"Switch {i}", vendor_id_name="Cisco",
                     status_sort="Certified", protection_profiles=[profile]) for i in range(1, 61)]
    products[0]["sunset_date"] = "2027-01-05"
    products[1].update(sunset_date="2026-05-21", active_maintenances=[{"maintenance_id": 100}])
    products[-1]["status_sort"] = "Archived"
    products.append(dict(product_id=61, product_name="Gateway", vendor_id_name="Juniper",
                         protection_profiles=[profile], status_sort="Certified", sunset_date="2026-06-22",
                         active_maintenances=[{"maintenance_id": 101}]))
    policy = dict(policy_num=19, policy_title="Example policy", url="https://www.niap-ccevs.org/policies")
    router = dict(id="2026.0001", name="Test router", vendor="Cisco", pps=["2025.0001"],
                  _security_target="Test ST.pdf", archive_date="2027-03-15")
    peer = dict(router, id="2026.0002", vendor="Juniper", name="Juniper router")
    portal_pp = dict(id="2025.0001", name="Test router PP",
                     pdf="https://www.commoncriteriaportal.org/nfs/ccpfiles/files/ppfiles/PP.pdf",
                     _pp_certificate="PP Cert.pdf", _supporting_document="PP SD.pdf")
    nato = dict(name="Test NATO router", manufacturer="Cisco",
                link="https://www.ia.nato.int/niapc/Product/Test-router_01")
    eucc = dict(name="EUCC gateway", vendor="Cisco")
    component = dict(name="Switch 1", vendor="Cisco", type="Firewall",
                     href="https://www.niap-ccevs.org/products/1")
    snapshot = {
        "niap": {"pcl": products, "pps": [profile], "policies": [policy]},
        "cc_portal": {"products": [router, peer], "pps": [portal_pp]},
        "csfc": {"apl_structured": [component]},
        "nato": {"captured_at": capture, "cisco_products": [nato]},
        "eucc": {"cisco_certs": [eucc]},
        "source_health": {"cctl_labs": {"label": "CCTL Labs", "status": "stale",
                                        "last_success_at": "2026-12-23T06:00:00Z"}},
    }
    diff = {
        "period_start": "2026-12-23", "period_end": DAY,
        "niap": {"pcl_all": {"added": [products[0], products[-1]]}, "policies": {"revised": [policy]}},
        "cc_portal": {"products": {"added": [router, peer], "removed": [
            {"id":"2024.0001", "name":"Absent router", "archive_date":"2027-04-22"},
            {"id":"2024.0002", "name":"Former router", "archive_date":"2026-12-24"}]}},
        "csfc": {"pages": {"apl": {"added": [component]},
                           "schedule": {"updated": [{"name": "Program schedule"}]}},
                 "feeds": {"CISA News": [{"title": "Agency bulletin", "id": "/node/26007",
                                          "published": "Wed, 23 Dec 26 12:00:00 +0000"}]}},
        "eucc": {"cisco_added": [eucc]},
    }
    # An explicit empty archive avoids reading a local checkout of the snapshot branch.
    diff["_view"] = pulse_events.view(snapshot, DAY, diff, archive=({}, []), include_catalog=True)
    dashboard.render_dashboard(diff, str(directory))


if __name__ == "__main__":
    output = Path(sys.argv[1])
    render(output, "2026-12-15")
    with patch("competitor_data.build_catalog", side_effect=ValueError("simulated catalog failure")):
        render(output / "unavailable", "2026-02-30")
