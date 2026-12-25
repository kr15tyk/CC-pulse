# CC Pulse

CC Pulse monitors public cybersecurity certification and standards sources, compares daily snapshots, and reports meaningful changes without treating collection failures as real removals.

[Live dashboard](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html)

GitHub Actions schedules collection every day at **06:17 UTC** and the weekly digest on Mondays at **07:00 UTC**. Actual start times can vary.

## Using the dashboard

- [Today](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html) shows **All changes**, ten source categories and **Priority alerts**. Select a box to open its details. Hover or use the Tab key for a breakdown. CSfC opens both products and program updates. Priority alerts can overlap changes.
- [Cisco Watchlist](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=watchlist) opens on current records. Select NATO, CSfC, archived records or Cisco dates. A listed CSfC role can link to an archived NIAP record.
- [Competitors](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=competitors) compares changes in the NIAP PCL, CC Portal products and CSfC Components List. Use **Edit watchlist** to choose vendors in this browser. These choices affect the dashboard only. Select **Current products**, **Protection Profiles** or **Upcoming dates** to inspect the latest records.
- [Activity](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=history) combines history and trends. Filter by date range, source or vendor and use **Copy link** or **Export CSV**. **Upcoming dates** includes both Cisco products and Protection Profiles.

**0** means no changes were recorded. A **dash (—)** means the check was incomplete and no changes could be confirmed. A marked box with a count shows the changes that could be verified. **Hide quiet sources** keeps these boxes visible. Select **Source dates** to see when each collection was last confirmed.

**International** includes the CC Portal, NATO, ND-iTC, CCTL labs and EUCC. **EUCC / ENISA** isolates that feed. These filters describe where an event was observed. A certificate can appear in multiple registries.

In Competitors, changes count individual observations. IDs count distinct records within each registry. A product can have multiple CSfC roles and can appear in both NIAP and the Portal. New listings and new certifications are reported separately. NATO tracks Cisco alone, and EUCC records without a vendor are available through Activity.

**In evaluation** groups NIAP products with a source status of **In Progress** or **In Review**. An evaluation entry in Changes means the product joined this group. Current products shows the individual status. A product that leaves evaluation is only marked certified when NIAP reports certification.

Expand **Current CC Portal documents** on a matching record to open the Security Target, Protection Profile, PP certificate or supporting document. These links point to current PDFs, including when you open a historical change.

If competitor comparisons are unavailable, **Changes** remains usable. A warning explains which current listings are missing. **Capture age unknown** means the NATO capture date needs verification.

[Team walkthrough](docs/cc-pulse-team-walkthrough.html) · [Webex setup](docs/webex.html) · [How to read the notifications](docs/NOTIFICATIONS.md)

## Coverage

| Source | Monitored content |
|---|---|
| NIAP | Products, Protection Profiles, Technical Decisions, announcements, events, and policy letters |
| NSA CSfC | Components by role and version, announcements, selection documents, capability packages, annexes and the projected schedule |
| NSA and CISA news | Government news, press releases and advisories, counted separately from CSfC products and program changes |
| CC Portal | International news, Protection Profiles, and certified products |
| NATO NIAPCL | Cisco listings, maintained manually via the weekly capture reminder and GitHub issue intake (ia.nato.int blocks automated access) |
| EUCC / ENISA | Scheme requirements and certificates |
| ND-iTC | NIT RFIs (ND-iTC Technical Decisions, distinct from NIAP TDs) and Allowed-With lists |
| CCTL labs | Lightship Security and atsec posts |
| IETF and IEEE | CNSA profile documents and IEEE 802.11 post-quantum work |
| CC Crypto | Publications, news and working group changes |

The tool detects additions, revisions, status changes, removals, and document replacements. Suspiciously empty or incomplete collections retain their last-known-good data. Operational failures stay out of the public dashboard and Webex; persistent failures are escalated internally.

## Quick start

Requires Python 3.10 or newer (the code uses `X | None` type syntax). On macOS the system `python3` is 3.9; install a newer interpreter (e.g. `brew install python@3.12`) and build the venv from it.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt

git fetch origin
git worktree add --detach snapshot-store origin/snapshots
latest=$(find snapshot-store -maxdepth 1 -name "????-??-??.json" | sort | tail -1)
python main.py --preview --date "$(basename "$latest" .json)"
```

Open [preview/index.html](preview/index.html) on this computer. Choose a stored UTC date for a historical replay or omit the date to preview a fresh collection. Preview writes only to the chosen preview folder and sends no messages. Production jobs run on GitHub Actions. See [Operations](docs/OPERATIONS.md) for storage paths, schedules and recovery.

## Documentation

- [Monitoring coverage and change detection](docs/MONITORING.md)
- [Operations, health checks, and validation](docs/OPERATIONS.md)
- [Notification routing](docs/NOTIFICATIONS.md)
- [Development and testing](docs/DEVELOPMENT.md)

The scheduled workflow is defined in [`.github/workflows/cc_pulse.yml`](.github/workflows/cc_pulse.yml).
