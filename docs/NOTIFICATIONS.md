# How to read CC Pulse notifications

A change is an observation in a source listing. A priority alert is a change selected for attention. An announcement is a message sent to a channel. One announcement can cover several changes. A quiet Webex space can therefore coincide with a busy dashboard.

| Delivery | What to expect |
|---|---|
| Daily operator email | Recorded changes, priority matches, names and source links, delivery outcomes, upcoming reminders, collection warnings and recovered pages. |
| Immediate email and Webex | Priority items, sorted by Cisco relevance, standards and other topics. Large batches are grouped in Webex with links into History. |
| Dedicated Webex announcements | New NIAP Technical Decisions, new profiles, sunset changes and NIAP announcement, event and policy changes. These items are excluded from the same day's general Webex message. |
| Cisco announcement and email | New NIAP NDcPP certifications, Cisco CSfC and NATO listings and EUCC certificates. Capture resets and renames do not trigger celebrations. |
| Monday operator email | The previous Monday through Sunday in UTC, with an executive summary, missing days, source health, upcoming dates, Cisco, standards and industry activity. |
| Monday team Webex | One recap with highlights and links to the reporting week and upcoming dates. Operational warnings stay in operator email. |
| Optional webhook | Daily priority items and one weekly recap. |

When set, **CC_OPERATOR_RECIPIENTS** receives the daily report, weekly digest, escalations and workflow failure email. The default is **CC_EMAIL_RECIPIENTS**. Review that list before enabling delivery. Team messages and public feeds omit private delivery information. GitHub history and artifacts inherit the repository's visibility.

## Understanding Cisco listings

- **CSfC products** counts changes to individual component listings. A product can have several roles under one NIAP record. The Cisco Watchlist shows the [NSA list](https://www.nsa.gov/Resources/Commercial-Solutions-for-Classified-Program/Components-List/) and NIAP statuses separately. A NIAP archive date alone does not establish a CSfC removal.
- **CSfC program** covers guidance, selection documents, capability packages, announcements and projected schedule changes. A projected date may change before a publication appears.
- **NSA / CISA news** covers feeds and advisories. Those stories do not increase the CSfC product count.
- **NATO** reflects the most recent manual Cisco capture. A version added to an existing listing is an update. The issue and History include removals and likely renames. Only genuinely new listings trigger the new-listing announcement.

## What changed

- **New** means a source added an item. **Updated** includes edits to a known ID, title, document, date or status. Check the previous and current values when available.
- **Removed** means the listing disappeared from the monitored page. Check the issuer before inferring revocation. **Archived** requires a source status change.
- **CC Portal** compares the day CC Pulse first observed a removal with the last listed archive date. The result is **before** or **on or after** that date. When no reliable archive date is available, the change stays **Removed**.
- **NIAP** can still show **Certified** after the listed sunset date. CC Pulse keeps that official status and shows any active maintenance records. Check the NIAP listing for the effective dates.
- **CISA** articles show the publication date when available. The Activity date is when CC Pulse detected the article.
- A NIAP evaluation that becomes certified appears once. The Cisco subset contributes to the same NIAP total. When an archive also disappears from CC Portal, CC Pulse joins the two only if both the report VID and the normalized product title match.
- A certification date may precede the day the change appears in History. Filter History by the detection date. Watchlist and Milestones show published dates.
- The daily report includes reminders 90, 60, 30, 14, 7 and 0 days before explicit archive, sunset or expiration dates. It does not calculate expiration from certification age. The weekly recap shows up to three approaching dates and links to the full list.
- A source warning on the third consecutive failed run or every seventh failure also triggers a separate operator escalation. See [Monitoring](MONITORING.md) for review holds.

## Subscribe or share

Open a source title to verify the record. Use **History → Copy link** to share an event or a filtered set. **Save as default** and seen alerts are local to that browser.

The RSS feeds cover 30 calendar days. Use [all changes](cc_pulse.rss), [Cisco](cc_pulse_cisco.rss), [standards](cc_pulse_standards.rss), [international](cc_pulse_international.rss) or [industry](cc_pulse_industry.rss). A record may belong to multiple feeds under the same GUID.

See the [Webex guide](webex.html) for the shared website tab and the [operations guide](OPERATIONS.md) for preview, delivery status, recovery and intentional resends. Provider acceptance is the last status CC Pulse can verify.
