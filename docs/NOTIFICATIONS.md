# How to read CC Pulse notifications

If Webex is quiet, open [Today](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html) to see what CC Pulse recorded in the latest collection.

## What are Priority alerts?

[Priority alerts](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=today&group=alerts) are items that CC Pulse flags for the team to review. Open the box to see the reason or matched terms. Examples include a Cisco listing moving into evaluation, a notice mentioning a watch term such as **TLS 1.3**, or an update to an IETF CNSA profile.

A change can appear in both a source count and **Priority alerts**. For example, if one of six changes is a Cisco certification that triggers an alert, the total stays **6 changes**. You’ll also see **1 priority alert**.

Webex can group several priority alerts into one post. New NIAP Technical Decisions, new profiles, sunset changes and NIAP announcements can get their own posts even when **Priority alerts** shows zero.

Following a vendor in **Competitors** changes what you see in this browser. It doesn’t subscribe you to personal alerts or change what the team receives.

### Why an item was flagged

Open **What triggers a priority alert?** inside the Priority alerts card. Search the automatic rules, general watch terms and government news terms. The two term lists come from the same configuration used by the collectors and daily comparison.

- **Cisco activity** covers direct Cisco matches, including product changes, entries into evaluation and departures from evaluation. A protocol or Protection Profile alone does not make a change Cisco activity.
- **Certification and standards** includes watched profiles, Technical Decisions, cryptography standards and document revisions. Several references to one unambiguous CSfC package or annex version change can share a single priority alert. The numbered History links lead to the individual records.
- **Industry intelligence** covers other qualifying developments, including any [optional competitor alerts](OPERATIONS.md#preview-competitor-alerts).

The general scan accepts variants like “post quantum” and “post-quantum”, or “FIPS PUB 186-5” and “FIPS 186-5”. It checks NIAP announcement text, profile names, related requirements and affected profiles on Technical Decisions, and available text from policy and addendum records. File changes are also monitored. The matcher does not extract text from policy attachments.

New NIAP Technical Decisions have their own Webex post. If a new decision shares a title with an archived one, their identifiers distinguish them. An archived priority item still appears in the general message. Historical replay does not resend either item.

## Read the 12 boxes on Today

The row shows **All changes**, ten source categories and **Priority alerts**. Hover over a box or use Tab to see a breakdown. Select the box to open its details.

| Source box | What it means |
|---|---|
| **0** | CC Pulse recorded no changes for that source. |
| **—** | The check was incomplete and CC Pulse could not confirm any changes. Open the box for details or select **Source dates** for the last confirmed check. |
| **A number with a warning marker** | CC Pulse verified that many changes. Others may be missing. |

Select **Hide quiet sources** or press **F** to hide quiet categories. The total, priority alerts and sources with incomplete checks stay visible. Press **F** again to restore the row. The browser remembers this setting.

## What arrives by email and Webex

| Delivery | What to expect |
|---|---|
| Daily operator email | Recorded changes, priority matches, names and source links, delivery outcomes, upcoming reminders, collection warnings and recovered pages. |
| Immediate email and Webex | Priority items grouped by Cisco activity, certification and standards, and industry intelligence. Use **History** in email or **CC Pulse alert context** in Webex when available. In grouped Webex messages, select the linked count to open **Activity → History**. |
| Dedicated Webex announcements | New NIAP Technical Decisions, new profiles, sunset changes and NIAP announcement, event and policy changes. These items are excluded from the same day's general Webex message. |
| Cisco announcement and email | New NIAP NDcPP certifications, Cisco CSfC and NATO listings and EUCC certificates. Capture resets and renames do not trigger celebrations. |
| Monday operator email | The previous Monday through Sunday in UTC, with an executive summary, missing days, source health, upcoming dates, Cisco, standards and industry activity. |
| Monday team Webex | One recap with highlights and links to the reporting week and upcoming dates. Operational warnings stay in operator email. |
| Optional webhook | Daily priority items and one weekly recap. |

When set, **CC_OPERATOR_RECIPIENTS** receives the daily report, weekly digest, escalations and workflow failure email. The default is **CC_EMAIL_RECIPIENTS**. Review that list before enabling delivery. Team messages and public feeds omit private delivery information. GitHub history and artifacts inherit the repository's visibility.

## Understanding Cisco listings

Select [CSfC on Today](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=today&group=csfc-all) to open both sections behind the combined count. A separate box counts NSA and CISA news.

- **CSfC products** counts changes to individual component listings. A product can have several roles under one NIAP record. [Cisco Watchlist → CSfC](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=watchlist&subset=csfc) shows the [NSA list](https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Components-List/) and NIAP statuses separately. A NIAP archive date alone does not establish a CSfC removal.
- **CSfC program** covers guidance, selection documents, capability packages, announcements and projected schedule changes. A projected date may change before a publication appears.
- **NSA / CISA news** covers feeds and advisories. Those stories do not increase the CSfC product count.
- [Cisco Watchlist → NATO](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=nato) shows the most recent manual capture. **Capture age unknown** means the date needs verification. A new version on an existing listing is an update. The issue and **Activity → History** include removals and likely renames. Only new listings trigger the new-listing announcement.

## What changed

- **New** means a source added an item. **Updated** includes edits to a known ID, title, document, date or status. Check the previous and current values when available.
- **Removed** means the listing disappeared from the monitored page. Check the issuer before inferring revocation. **Archived** requires a source status change.
- **CC Portal** compares the day CC Pulse first observed a removal with the last listed archive date. The result is **before** or **on or after** that date. When no reliable archive date is available, the change stays **Removed**.
- **NIAP** can still show **Certified** after the listed sunset date. CC Pulse keeps that official status and shows any active maintenance records. Check the NIAP listing for the effective dates.
- **CISA** articles show the publication date when available. The Activity date is when CC Pulse detected the article.
- A NIAP evaluation that becomes certified appears once. The Cisco subset contributes to the same NIAP total. When an archive also disappears from CC Portal, CC Pulse joins the two only if both the report VID and the normalized product title match.
- Filter **Activity → History** by the day CC Pulse detected a change. A certification may be older. Check [Cisco Watchlist → Dates](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=cisco-dates&view=all) for Cisco deadlines or [Activity → Upcoming dates](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=milestones&view=all) for Cisco and Protection Profile dates.
- The daily report includes reminders 90, 60, 30, 14, 7 and 0 days before explicit archive, sunset or expiration dates. It does not calculate expiration from certification age. The weekly recap shows up to three approaching dates and links to the full list.
- A source warning on the third consecutive failed run or every seventh failure also triggers a separate operator escalation. See [Monitoring](MONITORING.md) for review holds.

## Subscribe or share

Open [Activity → History](https://kr15tyk.github.io/CC-pulse/cc_dashboard.html?tab=history&period=all) and select a title to check the source. **Copy link** beside a change shares that record. **Copy link** beside the filters shares the filtered results. **Export CSV** includes all matching rows. Saved filters, seen alerts and the vendors you follow in **Competitors** stay in this browser.

To subscribe, copy a feed address into your RSS reader. Choose [all changes](https://kr15tyk.github.io/CC-pulse/cc_pulse.rss), [Cisco](https://kr15tyk.github.io/CC-pulse/cc_pulse_cisco.rss), [standards](https://kr15tyk.github.io/CC-pulse/cc_pulse_standards.rss), [international](https://kr15tyk.github.io/CC-pulse/cc_pulse_international.rss) or [industry](https://kr15tyk.github.io/CC-pulse/cc_pulse_industry.rss). Feeds cover 30 calendar days. A record may belong to multiple feeds under the same GUID.

The [team walkthrough](https://kr15tyk.github.io/CC-pulse/cc-pulse-team-walkthrough.html) covers the four dashboard views. The [Webex guide](https://kr15tyk.github.io/CC-pulse/webex.html) shows how to add a shared website tab. See the [operations guide](OPERATIONS.md) for previews, delivery status, recovery and intentional resends. Provider acceptance is the last status CC Pulse can verify.
