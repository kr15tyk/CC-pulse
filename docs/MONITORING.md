# How CC Pulse evaluates a change

Start with the date shown on **Today**. Open **Source dates** to see when a source was last confirmed. In the daily operator email, use **Source checks** and **Collection and recovery** to investigate warnings.

## If a source looks wrong

| What you see | What CC Pulse used | What to do |
| --- | --- | --- |
| No changes recorded | The available data yielded no reportable changes for that view. | Check the selected filters and source dates before concluding that a listing stayed the same. |
| Check incomplete or Changes unconfirmed | CC Pulse could not verify all the latest data for this source. A zero count cannot establish that the source was unchanged. | Check the last confirmed date and the operator email. Confirmed changes from other pages remain visible. |
| Missing comparison in Activity | No saved daily comparison was found for that UTC date. A star in Trends marks a period that contains a gap. | Expand the missing dates under **days compared**. The next saved comparison may span several days. |
| Healthy | The current collection passed its checks. | Review any reported changes. |
| Recovered | A retry succeeded or a previously unavailable page returned. | Look for updates since the last good read. An initial read with no prior baseline is normally silent. |
| Partial coverage | One page or feed could not be verified while other data remained usable. | Check the affected page in the report. A warning on one feed does not invalidate every listing from that source. |
| Stale | One or more reads failed or were held. CC Pulse kept the last usable data where available. | Check the affected page, its last successful date and the counts in the report. Other pages can still have changed. |
| Failed | A required read has no usable prior data. | Check the source and collector logs. Review the next successful run for restored coverage. |
| Pending | The read was usable but the size or contents changed sharply. | Review the source before approving that specific change. |
| Empty | The CSfC landing page returned no trackable rows, as in previous reads. | Check the separate component, guidance and announcement pages for coverage. |

For example, **Lightship Security 0/10** means this read found zero usable entries against ten known entries. The ten remain in the comparison baseline. That result does not establish that any article was withdrawn.

An incomplete **delivery** is a separate issue. Check the [run receipt](OPERATIONS.md#recover-a-run) before retrying a message. A day can have a saved comparison even when a notification failed.

### When NSA coverage is incomplete

The operator email groups the CSfC program, NSA News and NSA Press Releases into one warning. CISA coverage is independent. A current Components List can coexist with a missing announcement page or an unverified PDF. When the Capability Packages index fails, CC Pulse cannot discover the current documents on that page. The document totals show how many checks were affected by that one failure.

1. Use **View run diagnostics** to open the **Collect (csfc)** job. Look for the affected resource and the final outcome. An initial HTTP 403 can be followed by a successful read. A final HTTP 403 means access was denied. The response alone does not establish why.
2. Check the dated snapshot under `source_health.csfc`. The `pages` and `feeds` sections distinguish retained data from a first check that has never succeeded. The `retries` section identifies the resource, attempts, recovery, and HTTP status when available. Zero attempts means the read was deferred.
3. On the next scheduled daily run, check the previously missing sections, product roles and selection links. A changed file at an existing role is compared with the last known link even if the original PDF was unavailable. A first successful read with no previous link or content establishes a baseline quietly.

For independent notification of program updates, see [NSA's CSfC Questions and Site Updates](https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Overview/). You can request inclusion by emailing [csfc@nsa.gov](mailto:csfc@nsa.gov). This is optional. CC Pulse does not enroll recipients, read their mail or use an email as proof that a collection succeeded.

### Reading listing dates

**Activity** uses the UTC date of the saved comparison. For a manual NATO listing it uses the capture date. Publication, certification and planned archive dates come from the issuer and can differ from the date CC Pulse detected the change.

- **CC Portal products.** When a product disappears, CC Pulse compares the observation date with the last listed archive date. **Removed before listed archive date** and **Removed on or after listed archive date** describe the timing. If the date is missing or invalid, the label stays **Removed**. Check the issuer for the reason and effective date, especially after a gap in coverage.
- **NIAP products.** A product can stay **Certified** after its listed sunset date. CC Pulse keeps NIAP's status and flags the passed date. **Maintenance on file** indicates an active maintenance record. Verify any extension with NIAP.
- **CISA articles.** The **Published** date comes from the feed when available. A later Activity date means CC Pulse observed the article later.
- **NATO.** **Overdue** means the last manual capture is 8–14 days old. **Stale** means more than 14 days have passed. **Capture age unknown** means the stored date is missing, invalid or in the future. Verify the date and [submit the current capture](OPERATIONS.md#nato-manual-captures) even if the product list is unchanged.

### Review a held change

1. Find the source, page, previous count, observed count and reason in the daily report. The snapshot for that UTC date also records `source_health.<domain>.pending`, including example identifiers when available.
2. Open the original source and check the reported differences. For CSfC, check the roles under which each component appears and whether the source changed its table layout. For ND-iTC, check the affected Allowed-With list and its published version independently.
3. If the source is incomplete or the parser missed rows, leave the hold in place. A return to ordinary results clears it automatically. Persistent holds need investigation.
4. If the change is genuine, open **Actions → CC Pulse — Daily & Weekly Run → Run workflow** on `main`. On the next UTC day, before the 06:17 UTC collection, select **daily** and paste the reviewed token into **approved_sources**. Separate multiple tokens with commas. Leave **date** blank and **dry_run** unchecked. This publishes and sends the day's normal notifications. An existing snapshot for that UTC date blocks approval.
5. Confirm that the report lists the page as approved. If the candidate changed, review the new observation. A stale token cannot approve a different response.

The workflow passes the input as `CC_APPROVED_SOURCES`. The comparison includes the source, page, row contents and duplicate counts. Reordering rows leaves the token unchanged. A token must match a hold in the previous snapshot and the fresh read must still pass validation. A failed fetch or invalid response cannot be approved. Repeated failures never release data automatically.

## What the collector checks

- Requests use bounded timeouts and up to four network attempts with waits of 1, 2 and 4 seconds. Required feeds retry when they return no usable entries. Selected page parsers also retry empty or incomplete results after 15 and 30 seconds. A request that exhausts its network attempts stops the page retry loop.
- CSfC pages and feeds run before PDF checks. The collector checks one PDF at a time, with starts at least two seconds apart per host. A final 403 or 429 ends retries for that resource and pauses the host for at least 15 seconds. Longer server waits are respected, including a 503 with a Retry-After header. If the wait exceeds a minute or the 20-minute NSA collection budget would be exceeded, the affected check is deferred. Other sources can continue.
- The collector uses the previous verified PDF's ETag or modification date at the exact same address. A valid HTTP 304 confirms the saved content. A changed document is downloaded and hashed. Missing metadata triggers normal downloads. Unverified content never replaces a known good copy.
- NIAP product, profile and technical decision records require distinct identifiers. Announcements, policy letters and events have separate pagination checks. A successful events query can be empty. Some public profile PDFs expose only file identifiers and names. CC Pulse compares hashes when both reads have them.
- CC Portal products and profiles each have a minimum count and must retain their certificate IDs. News, communities, publications, profile RSS and the CC Crypto page collections have separate coverage checks.
- The two ND-iTC Allowed-With lists keep their own entries and version metadata. If the firewall list fails, the network-device list can still advance. The active and archived decision pages are checked separately.
- CSfC components and their structured records move together. Selection links, announcements, other guidance pages, capability document hashes and government feeds have separate checks. EUCC keeps the certificate list, its Cisco subset and pagination coverage together.
- IETF full texts and IEEE status data can fall back independently. NATO uses the manual capture date and its own freshness check.

For a monitored collection with at least eight prior rows, the default review triggers are a decrease greater than 30% (20% for CSfC components), an increase greater than 50%, or replacement of more than 40% of the prior identities or tracked content. Rotating lab feeds use the count checks. Required minimums, response validity and existing source-specific completeness rules also apply. Values live in [config.py](../config.py). The guard runs before the diff so a held page cannot generate a mass-removal report.

### Other monitoring rules

- NIAP compares announcements by ID and content. It distinguishes the active and archived versions of a policy with the same number. Public policy and addendum PDFs are hashed to catch replacements under an unchanged filename. For unavailable historical files the API metadata remains useful. The snapshot records hash coverage separately.
- ND-iTC decisions appear as **NIT RFIs** in CC Pulse to distinguish them from NIAP technical decisions.
- NATO uses the **NATO Cisco Baseline Update** issue form. An exact normalized product name can recover a verified URL from earlier captures. Other products link to the Cisco search. A matching model with the same versions can be a rename. An expanded version set is an update.
- CSfC checks component roles as well as the overall count. The first expanded collection establishes a baseline for newly tracked documents and the [projected schedule](https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Capability-Package-Annex-Schedule/). The original capability packages remain under comparison. Document hashes detect updates at unchanged URLs. When both reads have the same hash, a new URL token alone does not trigger a document alert.
- The expanded [capability package coverage](https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Capability-Packages/) includes Data at Rest, Enterprise Gray, WIDS/WIPS, Continuous Monitoring and draft EUD composition guidance. The draft and projected milestones are tracked separately from approved releases.
- A comparison can also flag a baseline reset when the source changes its format or record keys. EUCC, NATO and ND-iTC have separate safeguards against announcing a backlog as new.

## Reading a saved diff

| Collection | Matching and change details |
| --- | --- |
| NIAP technical decisions | `td_id` links revisions and archives even if the source leaves `removed_on` blank. |
| NIAP products | `product_id` links evaluation, certification, metadata updates and archival. `old_status` and `new_status` expose the transition when both sides exist. |
| CC Portal products and profiles | Certificate `id` distinguishes additions, updates and removals. Supplemental document filenames enrich the dashboard without generating change alerts. |
| EUCC certificates | The collector checks unique records against ENISA's reported total and follows evidence of later pages. An incomplete read retains the previous valid list. Detail URL, product name and certificate date help reconcile URL changes. |
| CSfC components | The NIAP ID and component role group matching listings even when the NIAP URL changes. Other links retain their URL identity. Models under the same certificate remain distinct. |
| ND-iTC | RFIs use `rfi_id`. Allowed-With entries use list, section and object ID. |

Revised records include `changed_fields` and `old_values` where available. Current values remain on the record. A missing date on the new record may mean that the source cleared the date.

## How the weekly digest counts changes

The Monday digest uses the dated events in **Activity** for the previous Monday through Sunday in UTC. Each distinct event counts once on its recorded day. A product updated on Tuesday and again on Thursday contributes two changes. A NIAP evaluation that becomes certified contributes one transition on that day, even when multiple monitored lists report it.

The operator email reports how many of the seven daily comparisons are available, lists missing dates and includes source warnings from retained daily comparisons. A saved comparison with zero changes counts toward coverage. The team Webex recap summarizes activity and upcoming dates. See [notification routing](NOTIFICATIONS.md) for the differences between channels.

For operational recovery and delivery procedures, see [Operations](OPERATIONS.md).
