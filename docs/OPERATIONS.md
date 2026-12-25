# Operating CC Pulse

## Start with a preview

In [CC Pulse — Daily & Weekly Run](https://github.com/kr15tyk/CC-pulse/actions/workflows/cc_pulse.yml), select **Run workflow** and choose the branch to review. Leave **mode** on `preview` and **approved_sources** blank.

- Leave **date** blank to compare a fresh collection with the most recent production snapshot before today.
- Enter a saved UTC date (`YYYY-MM-DD`) to replay that day without contacting sources. The [snapshots branch](https://github.com/kr15tyk/CC-pulse/tree/snapshots) must have that day's snapshot and either an earlier snapshot or the saved daily comparison. With only the saved comparison, the preview uses the recorded changes.
- Download and unzip `cc-pulse-preview-<run_id>-<run_attempt>` from the Actions run summary. Open `daily-summary.html` for the changes and any differences from that date's saved comparison, `cc_dashboard.html` for the dashboard and `webex-preview.html` for team messages. Five RSS files are included.

The preview job has read-only repository access and receives no delivery credentials. Anyone with artifact access can read the files for three days. The artifact excludes the local index, email previews and private diagnostics. Selecting **dry_run** on this workflow also routes the request to preview. Approval tokens apply only to a live manual daily run.

### Preview locally, including email

Run these commands from the project root with Python dependencies installed. If you already have a sparse, data-only `snapshot-store/` checkout, skip the setup and path overrides. CC Pulse automatically uses `snapshot-store/` and `snapshot-store/diffs/` when the two variables below are unset.

For a new setup, create a separate checkout once. A sibling directory keeps historical Python files on the snapshots branch outside local test discovery.

```bash
git fetch origin snapshots
git worktree add --detach ../cc-pulse-data origin/snapshots
```

For the sibling checkout, set both paths in each new shell.

```bash
export CC_SNAPSHOT_DIR=../cc-pulse-data
export CC_DIFF_DIR=../cc-pulse-data/diffs
```

For either checkout, preview the latest saved day without collecting or sending.

```bash
latest=$(find "${CC_SNAPSHOT_DIR:-snapshot-store}" -maxdepth 1 -name "????-??-??.json" | sort | tail -1)
python main.py --preview --date "$(basename "$latest" .json)" --output-dir preview
```

Open `preview/index.html` locally for the dashboard, comparison and available Webex and email previews. Keep this folder private. To collect fresh data, run `python main.py --preview --output-dir preview`. A local `CC_DRY_RUN=true` suppresses CC Pulse notifications, but other commands may still write files.

To refresh a clean detached data checkout, run `git fetch origin snapshots` followed by `git -C ../cc-pulse-data switch --detach origin/snapshots`. Substitute `snapshot-store` for the directory if using the existing sparse checkout.

### Preview competitor alerts

With the [data checkout connected](#preview-locally-including-email), compare the retained snapshots using the current rules. These commands read saved files only. They never collect sources, save comparisons or send messages.

```bash
python -m scripts.preview_competitor_alerts
python -m scripts.preview_competitor_alerts --vendor Juniper --vendor Fortinet --json
```

The default preview covers Fortinet, Juniper, HPE Aruba and Palo Alto Networks. It counts **additional priority items** after removing existing matches. A day can combine multiple items into an existing message. Missing dates are listed separately. After a gap, the comparison uses the previous available snapshot.

Selected milestones include entry into NIAP evaluation, confirmed NIAP certification, CSfC role additions or removals, and CC Portal removals before the listed archive date. A matching profile is highlighted on a certification once. A new Portal listing by itself does not establish a new certification. An early removal does not establish revocation.

Team competitor alerts are disabled by default. The scheduled workflow does not set `CC_COMPETITOR_ALERT_VENDORS`. This optional comma-separated environment setting is independent of browser preferences. For a local message preview with selected vendors, use it only with `--preview` and a saved date.

## Production schedule and status

| Scheduled time (UTC) | What to expect |
|---|---|
| Every day at 06:17 | Collect sources, save the daily comparison, publish the dashboard and feeds, and deliver notifications. |
| Every day at 06:37 | Check the **previous UTC date** for missing or incomplete delivery. Tuesday's check includes Monday's weekly receipt. |
| Monday at 07:00 | Summarize the previous Monday through Sunday. |
| Friday at 12:00 | Email the reminder for a manual NATO capture. |

GitHub can start a run late. CC Pulse selects daily or weekly mode from the triggering schedule. The daily files use the UTC date when the merge runs. A delay across midnight can leave a gap on the originally scheduled date. Production operations require `main`. A shared writer queue serializes publication with NATO intake.

Read the run summary and check the commit steps. The [snapshots branch](https://github.com/kr15tyk/CC-pulse/tree/snapshots) stores dated snapshots, daily changes in `diffs/`, historical events in `events/`, manual captures in `manual/` and stage receipts in `delivery/`. A receipt is named `YYYY-MM-DD-daily.json` or `YYYY-MM-DD-weekly.json`. Check `completed`, `stages`, `errors` and `run_id`. A provider accepting a message does not establish that it appeared in the recipient's inbox.

[Delivery Watch](https://github.com/kr15tyk/CC-pulse/actions/workflows/delivery_watch.yml) allows a full day after the 06:17 UTC collection time before checking for the snapshot, daily comparison and completed receipt. It skips dates before receipt monitoring began. A failed scheduled check triggers an operator email. A manual check only reports its findings in Actions. Both workflows depend on GitHub Actions, so an outage can also delay the warning.

### Dashboard checks

In **Activity**, check **days compared** and expand any missing dates. A day with a saved comparison and zero changes counts toward coverage. An asterisk in Trends marks a period with a missing comparison. A source can still have [incomplete coverage](MONITORING.md#if-a-source-looks-wrong) on a day that was compared.

When the history import marker is missing or outdated, CC Pulse looks for missing comparisons in the full Git history of the snapshots branch. The daily run saves recovered events and upgrades `events/backfill.json` to version 2. Preview and `redash` read history without saving the import. Recovery preserves saved events and manual captures and sends no historical notifications. Dates without a recorded comparison remain gaps.

If the vendor catalog fails, the operator email and run summary show **Competitor catalog unavailable**. The daily receipt records `competitor_catalog_unavailable` in `warnings`. Check the dashboard render logs and the input registries. After fixing the problem, use `redash` to refresh the page without resending messages. A warning alone does not require a delivery retry.

The Tests workflow checks both the committed page and fresh synthetic dashboards in Chromium. To reproduce these checks with Node.js 24, npm and the Python dependencies installed, run the following commands from the project root.

```bash
npm ci --ignore-scripts
./node_modules/.bin/playwright install --only-shell chromium
fixture=$(mktemp -d)
python -m tests.render_browser_fixture "$fixture"
node tests/dashboard_browser.cjs "$fixture/cc_dashboard.html" --fixture
node tests/dashboard_browser.cjs docs/cc_dashboard.html
```

## Recover a run

First compare the [Actions run](https://github.com/kr15tyk/CC-pulse/actions/workflows/cc_pulse.yml) with the saved files and receipt. A missing comparison, an incomplete source check and an unconfirmed message require different responses. For a live recovery select **Run workflow** on `main` and leave **dry_run** unchecked.

| Symptom | Action |
|---|---|
| A daily receipt is incomplete | Choose `resume-daily` with the original UTC date. It requires that day's receipt and snapshot, plus either that day's comparison or an earlier snapshot to rebuild it. |
| A weekly receipt is incomplete | Choose `resume-weekly` with the Monday the digest was due. It requires that Monday's receipt and a saved snapshot dated on or before the requested date. |
| A send shows `started` or `unconfirmed` | Review the receipt and the provider's records first. The message may already have arrived. Resume leaves these sends on hold. Only resend after confirming the message is missing. |
| No run, receipt or snapshot | Check the original logs and the provider before attempting delivery. Resume cannot recreate a missing receipt or recollect an earlier date. If today's collection never ran and both the daily receipt and snapshot are missing, use `daily`. For a missed current digest with no weekly receipt, use `weekly`. |
| The snapshot exists but a source check was incomplete | Check **Source checks** in the operator email. Follow the [source review procedure](MONITORING.md#if-a-source-looks-wrong). Resume reuses the snapshot, including retained data. |
| The stored data is correct but publication failed | Choose `redash` to rebuild the dashboard and feeds from the latest saved comparison and its matching snapshot. Check the publishing step and the Pages deployment. |
| An individual alert was missed | [Preview the exact stored alert](#intentional-backfills). A backfill intentionally resends it. |

Resume skips stages marked `accepted`, `complete` or `skipped`. Check the updated receipt after recovery. A regular `daily` run skips the merge when today's snapshot already exists. Preserve that snapshot even when a later stage failed.

A scheduled daily or weekly workflow failure also triggers a separate operator email with job outcomes. If SMTP failed, check Actions directly.

`bootstrap` is intended for the first snapshot in an empty store. It creates no diff or alerts. `readme` posts the introductory message to Webex.

## Review a held change

The daily status reports degradation on the first failure. Persistent issues escalate on failure 3, 7, 14 and every seventh failure thereafter. See [Monitoring](MONITORING.md#review-a-held-change) for status definitions, thresholds and examples.

Review the source and the held candidate. To approve a specific candidate, enter its token in **approved_sources** on a manual `daily` run. Separate multiple tokens with commas. Start the run on the next UTC day before the scheduled 06:17 UTC collection. CC Pulse keeps one snapshot per day. A token only releases the corresponding previously held candidate when the next observation still matches and passes checks. A changed candidate needs fresh review. A failed fetch or invalid response cannot be approved.

## NATO manual captures

Use the Friday reminder to check the NATO catalogue. Paste all pages into the [NATO capture form](https://github.com/kr15tyk/CC-pulse/issues/new?template=nato-cisco-update.yml), with the actual capture date and the total count displayed by the site. Submit a capture even when listings are unchanged. The issue and the resulting records are public. Submit only the public catalogue text.

Opening or editing an issue labelled `nato-cisco-update` starts automatic processing for owners, members and collaborators. For other submissions, a maintainer can review the open, labelled issue and dispatch **NATO Cisco Issue Intake** with its number. Correct a rejected submission by editing that open issue.

If a large change or possible baseline reset is held, verify all pages, the total and the listed differences. Correct an incomplete paste on the open issue. When the change is genuine, a maintainer can run [NATO Cisco Issue Intake](https://github.com/kr15tyk/CC-pulse/actions/workflows/nato_issue_intake.yml) with the issue number and the exact `approval_token` printed in the comment. This token applies to the reviewed capture and prior baseline.

The workflow saves the baseline, product links, changes and pending deliveries before contacting either provider. A capture can be saved even if delivery or dashboard publication fails. Keep the issue open until both the publication and all required sends are confirmed. Check the comment, the run and the matching `manual/YYYY-MM-DD-ISSUE.json` on the snapshots branch.

| Channel state | Recovery |
|---|---|
| `accepted` | The provider accepted the message. A rerun skips it. |
| `pending` or `failed` | Resolve configuration errors, then dispatch intake with the same open issue number. |
| `started` or `unconfirmed` | Check the Webex space or email provider first. Select `webex-confirmed` or `email-confirmed` in `delivery_review` if it arrived. Only select `webex-missing` or `email-missing` when absence is confirmed. That choice sends again. |
| No deliveries due | Check the publication step. Rerunning intake on the same issue can finish publishing. |

Use one review decision per dispatch. Leave `delivery_review` at `none` for an ordinary retry. Preserve the original issue text after the baseline is saved and use a new issue for a later correction. Daily delivery recovery is independent of NATO intake.

## Intentional backfills

Choose the narrowest replay that covers the confirmed omission. These workflows use the retained snapshot or daily comparison. An Activity entry alone does not guarantee that a replay is possible.

- [Send Filtered Stored Alert](https://github.com/kr15tyk/CC-pulse/actions/workflows/send_filtered_stored_alert.yml) selects a single saved alert by UTC date, exact source and title. Choose Webex, webhook or email. For a NIAP announcement, use `NIAP News ID` as the source and the numeric ID as the title. That option reads the snapshot and supports Webex only.
- [Repost Missed Webex Alerts](https://github.com/kr15tyk/CC-pulse/actions/workflows/repost_missed_alerts.yml) selects saved alerts for one or more comma-separated UTC dates. Choose Webex or webhook. The Webex option also includes new NIAP Technical Decisions and avoids repeating them as general alerts.

Select one destination and keep **dry_run** checked. Review the matching records in Actions. Missing files and ambiguous exact matches stop the operation before sending. For the intended resend, repeat on `main` with **dry_run** unchecked. Messages carry the original date. Inspect each confirmation before retrying a partly successful backfill.

**Delete Webex Message** defaults to a local format check of one message ID. It does not fetch the message. An actual deletion requires clearing **dry_run**.

## Configuration

| Variable | Purpose |
|---|---|
| `CC_DRY_RUN` | Suppress outbound notifications locally |
| `CC_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |
| `CC_SNAPSHOT_DIR`, `CC_DIFF_DIR` | Snapshot and daily change directories. Actions uses `snapshot-store` and `snapshot-store/diffs` |
| `CC_WEBEX_BOT_TOKEN`, `CC_WEBEX_ROOM_ID` | Bot credential and destination |
| `CC_WEBHOOK_URL` | Optional generic webhook destination |
| `CC_SMTP_HOST`, `CC_SMTP_PORT` | SMTP server and port |
| `CC_EMAIL_USERNAME`, `CC_EMAIL_PASSWORD` | SMTP credentials |
| `CC_EMAIL_FROM`, `CC_EMAIL_RECIPIENTS` | Sender and comma-separated recipients |
| `CC_OPERATOR_RECIPIENTS` | Optional operator addresses for internal reporting. Defaults to the configured email recipients |
| `CC_NATO_REMINDER_RECIPIENT` | Optional replacement for the existing Friday reminder recipient |
| `CC_APPROVED_SOURCES` | Reviewed candidate tokens for the manual daily run |
