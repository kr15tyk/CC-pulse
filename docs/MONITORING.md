# How CC Pulse evaluates a change

A quiet day means the available sources yielded no reportable changes. Check the daily report’s **Source checks** section before concluding that every site was unchanged. A stale source can coexist with confirmed updates from other pages on that site.

## If a source looks wrong

| What you see | What CC Pulse used | What to do |
| --- | --- | --- |
| Healthy | The current collection passed its checks. | Review any reported changes. |
| Recovered | A retry succeeded or a previously unavailable page returned. | Look for updates since the last good read. An initial read with no prior baseline is normally silent. |
| Stale | One or more reads failed or were held. CC Pulse kept the last usable data where available. | Check the affected page, its last successful date and the counts in the report. Other pages can still have changed. |
| Failed | A required read has no usable prior data. | Check the source and collector logs. Review the next successful run for restored coverage. |
| Pending | The read was usable but the size or contents changed sharply. | Review the source before approving that specific change. |
| Empty | The CSfC landing page returned no trackable rows, as in previous reads. | Check the separate component, guidance and announcement pages for coverage. |

For example, **Lightship Security 0/10** means this read found zero usable entries against ten known entries. The ten remain in the comparison baseline. That result does not establish that any article was withdrawn.

### Review a held change

1. Find the source, page, previous count, observed count and reason in the daily report. The snapshot for that UTC date also records `source_health.<domain>.pending`, including example identifiers when available.
2. Open the original source and check the reported differences. For CSfC, check the roles under which each component appears and whether the source changed its table layout. For ND-iTC, check the affected Allowed-With list and its published version independently.
3. If the source is incomplete or the parser missed rows, leave the hold in place. A return to ordinary results clears it automatically. Persistent holds need investigation.
4. If the change is genuine, open **Actions → CC Pulse — Daily & Weekly Run → Run workflow**. Before the next UTC day’s scheduled collection, select **daily** and paste the reviewed token into **approved_sources**. A previously collected UTC date is protected against duplicate runs. Separate multiple reviewed tokens with commas. A manual daily run uses the normal production publishing and notification settings.
5. Confirm that the report lists the page as approved. If the candidate changed, review the new observation. A stale token cannot approve a different response.

The workflow passes the input as `CC_APPROVED_SOURCES`. The comparison includes the source, page, row contents and duplicate counts. Reordering rows leaves the token unchanged. A token must match a hold in the previous snapshot and the fresh read must still pass validation. A failed fetch or invalid response cannot be approved. Repeated failures never release data automatically.

## What the collector checks

- Requests use bounded timeouts and up to four network attempts with waits of 1, 2 and 4 seconds. Required feeds retry when they return no usable entries. Selected page parsers also retry empty or incomplete results after 15 and 30 seconds. A request that exhausts its network attempts stops the page retry loop.
- NIAP product, profile and technical decision records require distinct identifiers. Announcements, policy letters and events have separate pagination checks. A successful events query can be empty. Some public profile PDFs expose only file identifiers and names. CC Pulse compares hashes when both reads have them.
- CC Portal products and profiles each have a minimum count and must retain their certificate IDs. News, communities, publications, profile RSS and the CC Crypto page collections have separate coverage checks.
- The two ND-iTC Allowed-With lists keep their own entries and version metadata. If the firewall list fails, the network-device list can still advance. The active and archived decision pages are checked separately.
- CSfC components and their structured records move together. Selection links, announcements, other guidance pages, capability document hashes and government feeds have separate checks. EUCC keeps the certificate list, its Cisco subset and pagination coverage together.
- IETF full texts and IEEE status data can fall back independently. NATO uses the manual capture date and its own freshness check.

For a monitored collection with at least eight prior rows, the default review triggers are a decrease greater than 30% (20% for CSfC components), an increase greater than 50%, or replacement of more than 40% of the prior identities or tracked content. Rotating lab feeds use the count checks. Required minimums, response validity and existing source-specific completeness rules also apply. Values live in [config.py](../config.py). The guard runs before the diff so a held page cannot generate a mass-removal report.

### Other monitoring rules

- NIAP compares announcements by ID and content. It distinguishes the active and archived versions of a policy with the same number. Public policy and addendum PDFs are hashed to catch replacements under an unchanged filename. For unavailable historical files the API metadata remains useful. The snapshot records hash coverage separately.
- ND-iTC decisions appear as **NIT RFIs** in CC Pulse to distinguish them from NIAP technical decisions.
- The weekly NATO reminder requests a manual capture through the **NATO Cisco Baseline Update** issue form. The daily email flags a check overdue after seven days. Captures older than fourteen days are stale. An exact normalized product name can recover a verified URL from earlier captures. Other products link to the Cisco search. A matching model with the same versions can be a rename. An expanded version set is an update. See [capture and delivery recovery](OPERATIONS.md#nato-manual-captures).
- CSfC checks component roles as well as the overall count. The first expanded collection establishes a baseline for newly tracked documents and the [projected schedule](https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Capability-Package-Annex-Schedule/). The original capability packages remain under comparison. Document hashes detect updates at unchanged URLs. When both reads have the same hash, a new URL token alone does not trigger a document alert.
- The expanded [capability package coverage](https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Capability-Packages/) includes Data at Rest, Enterprise Gray, WIDS/WIPS, Continuous Monitoring and draft EUD composition guidance. The draft and projected milestones are tracked separately from approved releases.
- A comparison can also flag a baseline reset when the source changes its format or record keys. EUCC, NATO and ND-iTC have separate safeguards against announcing a backlog as new. Baseline resets are excluded from the relevant weekly change buckets.

## Reading a saved diff

| Collection | Matching and change details |
| --- | --- |
| NIAP technical decisions | `td_id` links revisions and archives even if the source leaves `removed_on` blank. |
| NIAP products | `product_id` links evaluation, certification, metadata updates and archival. `old_status` and `new_status` expose the transition when both sides exist. |
| CC Portal products and profiles | Certificate `id` distinguishes additions, updates and removals. Supplemental document filenames enrich the dashboard without generating change alerts. |
| EUCC certificates | The collector checks unique records against ENISA's reported total and follows evidence of later pages. An incomplete read retains the previous valid list. Detail URL, product name and certificate date help reconcile URL changes. |
| CSfC components | The NIAP ID and component role group matching listings even when the NIAP URL changes. Other links retain their URL identity. Models under the same certificate remain distinct. |
| ND-iTC | RFIs use `rfi_id`. Allowed-With entries use list, section and object ID. |

Revised records include `changed_fields` and `old_values` where available. Current values remain on the record. A missing date on the new record may mean that the source cleared the date. The weekly merge preserves distinct revisions and uses the latest source health and counts. Identical daily records are counted once per change category.

For operational recovery and delivery procedures, see [Operations](OPERATIONS.md).
