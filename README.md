# CC Pulse

CC Pulse monitors public cybersecurity certification and standards sources, compares daily snapshots, and reports meaningful changes without treating collection failures as real removals.

[Live dashboard](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html)

GitHub Actions schedules collection every day at **06:17 UTC** and the weekly digest on Mondays at **07:00 UTC**. Actual start times can vary.

## Using the dashboard

- [Today](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html) shows **All changes**, ten source categories and **Priority alerts**. Select a box to open its details. Hover or use the Tab key for a breakdown. CSfC opens both products and program updates.
- [Cisco Watchlist](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=watchlist) opens on current records. Select NATO, CSfC, archived records or Cisco dates. A listed CSfC role can link to an archived NIAP record.
- [Competitors](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=competitors) compares changes in the NIAP PCL, CC Portal products and CSfC Components List. Use **Edit watchlist** to choose vendors in this browser. These choices affect the dashboard only. Select **Current products**, **Protection Profiles** or **Upcoming dates** to inspect the latest records.
- [Activity](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=history) combines history and trends. Filter by date range, source or vendor and use **Copy link** or **Export CSV**. **Upcoming dates** includes both Cisco products and Protection Profiles.

**Priority alerts** flag changes for closer review, such as a Cisco product entering evaluation or a notice mentioning a watch term like **TLS 1.3**. Select [Priority alerts](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=today&group=alerts) and open **What triggers a priority alert?** to search the rules, even on quiet days. A flagged change can also appear in **All changes**, so don't add the counts together. [Some NIAP notices](docs/NOTIFICATIONS.md) can still go to Webex on a day with zero priority alerts.

Team competitor alerts are off by default. [Preview potential alerts](docs/OPERATIONS.md#preview-competitor-alerts) using saved data without sending messages.

**0** means no changes were recorded. A **dash (—)** means the check was incomplete and no changes could be confirmed. A marked box with a count shows the changes that could be verified. **Hide quiet sources** keeps these boxes visible. Select **Source dates** to see when each collection was last confirmed.

**International** includes the CC Portal, NATO, ND-iTC, CCTL labs and EUCC. **EUCC / ENISA** isolates that feed. These filters describe where an event was observed. A certificate can appear in multiple registries.

In Competitors, changes count individual observations. IDs count distinct records within each registry. A product can have multiple CSfC roles and can appear in both NIAP and the Portal. New listings and new certifications are reported separately. NATO tracks Cisco alone, and EUCC records without a vendor are available through Activity.

**In evaluation** groups NIAP products with a source status of **In Progress** or **In Review**. An evaluation entry in Changes means the product joined this group. Current products shows the individual status. A product that leaves evaluation is only marked certified when NIAP reports certification.

Expand **Current CC Portal documents** on a matching record to open the Security Target, Protection Profile, PP certificate or supporting document. These links point to current PDFs, including when you open a historical change.

If competitor comparisons are unavailable, **Changes** remains usable. A warning explains which current listings are missing. **Capture age unknown** means the NATO capture date needs verification.

[Team walkthrough](https://kr15tyk.github.io/CC-pulse/cc-pulse-team-walkthrough.html) · [Webex setup](https://kr15tyk.github.io/CC-pulse/webex.html) · [How to read the notifications](docs/NOTIFICATIONS.md)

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

The tool detects additions, revisions, status changes, removals and document replacements. Suspiciously empty or incomplete collections retain their last-known-good data. The dashboard shows incomplete checks and source dates. Operators receive diagnostics and escalation emails.

## Quick start

Use Python 3.10 or newer. CI uses Python 3.11. From the repository root, install the dependencies and connect a separate copy of the production data. If you already have a data-only `snapshot-store/` checkout, follow the [existing checkout instructions](docs/OPERATIONS.md#preview-locally-including-email) instead.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt

git fetch origin snapshots
git worktree add --detach ../cc-pulse-data origin/snapshots
export CC_SNAPSHOT_DIR=../cc-pulse-data
export CC_DIFF_DIR="$CC_SNAPSHOT_DIR/diffs"
latest=$(find "$CC_SNAPSHOT_DIR" -maxdepth 1 -name "????-??-??.json" | sort | tail -1)
python main.py --preview --date "$(basename "$latest" .json)"
```

Open `preview/index.html` locally (on macOS, run `open preview/index.html`). This private folder can include operator emails. Preview sends no messages. Omit the date to preview a fresh collection. Create the data checkout once and repeat the two exports in each new shell. See [Operations](docs/OPERATIONS.md) for refreshing stored data, schedules and recovery.

## Documentation

- [Monitoring coverage and change detection](docs/MONITORING.md)
- [Operations, health checks, and validation](docs/OPERATIONS.md)
- [Notification routing](docs/NOTIFICATIONS.md)
- [Development and testing](docs/DEVELOPMENT.md)

The scheduled workflow is defined in [`.github/workflows/cc_pulse.yml`](.github/workflows/cc_pulse.yml).
