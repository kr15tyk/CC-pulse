# Operating CC Pulse

## Start with a preview

In [Daily & Weekly Run](https://github.com/kr15tyk/CC-pulse/actions/workflows/cc_pulse.yml), select **Run workflow** and choose the branch to review. Leave **mode** on `preview`.

- Leave **date** blank to collect current data and compare it with production.
- Enter a saved UTC date (`YYYY-MM-DD`) to replay that day. Check that the [snapshots branch](https://github.com/kr15tyk/CC-pulse/tree/snapshots) has that day's snapshot and either an earlier snapshot or the daily diff.
- Download and unzip the `cc-pulse-preview` artifact from the run summary. Open `daily-summary.html` for the comparison with production, `cc_dashboard.html` for the dashboard and `webex-preview.html` for the team messages. Five RSS files are also included.

The preview job reads production history, has read-only repository access and receives no delivery credentials. Its artifact expires after three days. Anyone with access to Actions artifacts can read it. Keep private diagnostics and recipient details out of the artifact. Selecting **dry_run** on any mode routes the request to this same preview.

To preview locally in a checkout with Python dependencies installed, use a separate worktree for production data. Run the first two commands once, then refresh the worktree as needed.

```bash
git fetch origin snapshots
git worktree add --detach ../cc-pulse-data origin/snapshots
export CC_SNAPSHOT_DIR=../cc-pulse-data
export CC_DIFF_DIR=../cc-pulse-data/diffs
python main.py --preview --output-dir preview
python main.py --preview --date 2026-12-23 --output-dir preview
```

Replace the example date with a retained date. Open `preview/index.html` locally to review the comparison, dashboard, Webex messages and email previews. The Actions artifact excludes the local index and private email previews. To refresh a clean detached data worktree, run `git fetch origin snapshots` followed by `git -C ../cc-pulse-data switch --detach origin/snapshots`. Use the preview command for isolated output. A local `CC_DRY_RUN=true` suppresses outbound notifications but callers of other commands can still write files.

## Production schedule and status

The daily collection is scheduled for 06:17 UTC. The Monday digest is scheduled for 07:00 UTC. GitHub can start a run late. CC Pulse selects the mode by the triggering schedule and uses UTC dates for stored files. Production operations require `main`. A shared writer queue serializes publication with NATO intake.

Read the run summary and check the commit steps. The [snapshots branch](https://github.com/kr15tyk/CC-pulse/tree/snapshots) stores dated snapshots, daily changes in `diffs/`, historical events in `events/`, manual captures in `manual/` and stage receipts in `delivery/`. A receipt is named `YYYY-MM-DD-daily.json` or `YYYY-MM-DD-weekly.json`. Check `completed`, `stages`, `errors` and `run_id`. A provider accepting a message does not establish that it appeared in the recipient's inbox.

The [Delivery Watch](https://github.com/kr15tyk/CC-pulse/actions/workflows/delivery_watch.yml) workflow is scheduled separately at 06:37 UTC. After the 06:17 UTC cutoff it checks the preceding date for a snapshot, daily diff and completed daily receipt. It also checks Monday's weekly receipt when Monday is due. It skips scheduled times before receipt monitoring was introduced. An overdue result fails the check and triggers an operator email. A manual date check only reports the result. Both workflows depend on GitHub Actions, so an Actions outage can also delay the warning.

### Dashboard checks

The dashboard rebuild reads missing dated comparisons from the full Git history of the snapshots branch. It treats each rotated file as a separate comparison, including days with zero changes. The next daily run saves recovered dates and writes version 2 of `events/backfill.json`. Earlier markers are upgraded automatically. This import preserves saved events and manual captures and does not queue historical notifications. Dates without a recorded comparison remain gaps.

If the vendor catalog fails, the operator email, run summary and daily receipt flag `competitor_catalog_unavailable`. Check the dashboard render logs and the input registries. After fixing the problem, use `redash` to refresh the page without resending messages. A warning alone does not require a delivery retry.

The Tests workflow checks both the committed page and fresh synthetic dashboards in Chromium. To reproduce these checks locally with the Python dependencies installed, run the following commands from the project root.

```bash
npm ci --ignore-scripts
./node_modules/.bin/playwright install --only-shell chromium
fixture=$(mktemp -d)
python -m tests.render_browser_fixture "$fixture"
node tests/dashboard_browser.cjs "$fixture/cc_dashboard.html" --fixture
node tests/dashboard_browser.cjs docs/cc_dashboard.html
```

## Recover a run

Use **Run workflow** on `main` and leave **dry_run** unchecked for these operations.

| Symptom | Action |
|---|---|
| A receipt shows failed or missing stages | Choose `resume-daily` with the original UTC date or `resume-weekly` with that week's Monday. Check the updated receipt. Resume skips stages marked `accepted`, `complete` or `skipped`. |
| A send shows `started` or `unconfirmed` | Review the receipt and the provider's records first. The message may already have arrived. Resume leaves these sends on hold to prevent duplicates. Only resend after confirming the message is missing. |
| No run or no receipt | Inspect the original logs and the stored files before replaying. A missing receipt alone does not establish that a message failed. Use `daily` for a missed current collection, or `weekly` for the current digest. A historical preview cannot recreate data that was never collected. |
| The stored data is correct but publication failed | Choose `redash` to rebuild the dashboard and feeds from the latest stored changes. Check the publishing step and the Pages deployment. |
| An individual alert was missed | Preview the exact stored alert using the instructions below. A backfill intentionally resends it. |

A scheduled workflow failure also triggers a separate operator email with job outcomes. If SMTP failed, check Actions directly. A successful snapshot can survive a later delivery error. Avoid deleting it to force a rerun.

`bootstrap` is intended for the first snapshot in an empty store. It creates no diff or alerts. `readme` posts the introductory message to Webex.

## Review a held change

`healthy` means collection passed its checks. `stale` indicates retained data or a lapsed manual capture. `failed` indicates no usable fallback. The daily status reports degradation on the first failure. Persistent issues escalate on failure 3, 7, 14 and every seventh failure thereafter.

Review the source and the held candidate. To approve a specific candidate, enter its token in **approved_sources** on a manual `daily` run. Separate multiple tokens with commas. Start the run on the next UTC day before the scheduled 06:17 UTC collection. CC Pulse keeps one snapshot per day. A token only releases the corresponding previously held candidate when the next observation still matches and passes checks. A changed candidate needs fresh review. Empty or invalid data cannot be approved.

## NATO manual captures

The Friday reminder is scheduled at 12:00 UTC. Paste all pages into the [NATO capture form](https://github.com/kr15tyk/CC-pulse/issues/new?template=nato-cisco-update.yml), with the actual date and the total count displayed by the site. Correct a rejected submission by editing that open issue. Submissions from owners, members and collaborators are processed automatically. For other submissions, a maintainer can review the open, labelled issue and dispatch **NATO Cisco Issue Intake** with its number. The issue form and the resulting records are public. Submit only the public catalogue text.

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

1. Start **Send Filtered Stored Alert** for one UTC date, exact source and title. For a NIAP announcement use `NIAP News ID` as the source and the numeric ID as the title. That path supports Webex only.
2. For multiple days, **Repost Missed Webex Alerts** uses comma-separated dates and the saved keyword matches. The Webex option also includes new NIAP Technical Decisions.
3. Select one destination and keep **dry_run** checked. Review the matching records in Actions. Missing dates and ambiguous exact matches stop the operation before sending.
4. Only for the intended resend, repeat on `main` with **dry_run** unchecked. Messages carry their original date. Inspect each confirmation before retrying a partly successful backfill.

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
