# Post-WC6 campaigns dashboard

A one-page scoreboard for the two GHL email campaigns that ran after WarriorCon 6, Dec 7-13, 2026:

| Campaign | GHL workflow | Enrolled |
|---|---|---|
| WC6 + One Pivot | 1.0 - One Pivot Daily Emails (Dec 7-13) | 315 |
| Savage Syndicate | 2.0 - Savage Syndicate Emails (Dec 7-13) | 23,944 |

7 emails each, one a day at 6:00 AM ET. No texts. Built from the WC6 KPI dashboard (its code and repo were not changed).

## How it updates

- **4 times a day:** a GitHub Action ("Daily refresh") puts fresh numbers on the page by 7am, 1pm, 7pm and 1am Eastern (7am ET = 8pm Manila). Each run starts 45 minutes early (11:15, 17:15, 23:15, 05:15 UTC). If a pull stops, it waits 3 minutes and tries once more.
- **Any time:** on GitHub, Actions tab → Daily refresh → Run workflow.
- **From your Mac:** `./refresh.sh` in this folder.

Each update reads GHL (read-only), runs the privacy scan, and publishes `data.json`, `summary.json` and `report.txt`. If GHL errors, returns nothing, or an email's sends go down, the run stops and the page keeps the last good numbers.

**Garrett's report** is set by the first run of each Pacific day (the 7am ET run) and stays fixed until the next morning. Its "To date" lines count only emails sent up to the end of yesterday (the day the report covers), so this morning's 6:00 AM email isn't in them. The page tables still show every email sent so far. The page shows "✓ Ready to send" when today's 7am update arrived, "Not updated yet" before 7:45am ET, and "Out of date" after that.

## Turning it off

After the **Dec 14 7am ET report** (which covers Dec 13, the last email), disable the Action:

```
gh workflow disable "Daily refresh" -R pj807/<this repo>
```

## How the numbers work

- **Emails are matched by GHL workflow step ID, never by subject.** One Pivot's Dec 7 and Dec 8 emails share a subject, so they'd merge otherwise. Step IDs are in `config.json`. Numbers come from GHL's per-step email statistics (the same as the workflow's Statistics panel).
- **Sent** = GHL's "sent" for the step. An email counts as sent once 10+ sends show up.
- **Rates:** opened, clicked and unsubscribed are out of delivered; bounced (GHL "permanent fail") is out of sent. Same as WC6. Opens include Apple Mail auto-opens.
- **One Pivot emails have no links**, so they show "No links" instead of a click rate. Savage emails link to savagemodernman.com/vid1.
- **Red:** unsubscribes over 0.5% of delivered, bounces over 2% of sent.
- **Yesterday** = midnight to midnight Pacific, as in WC6. Each email belongs to the day it was sent (6:00 AM ET = 3:00 AM Pacific, same day). An email's numbers keep growing after that day.
- **Enrolled** is fixed in `config.json` (read from the GHL workflow list on Dec 10). The workflows have no trigger, so it only changes if someone is added by hand. The 3,009 Savage figure from Dec 7, 3 PM ET was taken while enrollment was still running.
- **Why sends are lower than enrolled:** GHL skips contacts with email DND or an invalid email. Savage: about 1,715 a day ("Invalid email" in the execution logs; 606 of them have DND / invalid / no email on the contact). One Pivot: 3 a day skipped (email DND); GHL's stats show 18-25 fewer again, cause unconfirmed.
- **What's left:** 7 planned emails per campaign minus sent, with the next send at 6:00 AM ET. "Plan may be out of date" shows if a workflow's version or last-updated time is newer than the Dec 8 baseline in `config.json`, if it's no longer published, or if a planned email shows no sends 3 hours after its time.

## Savage applications

- **Form:** GHL survey "Savage Application" (`mmrbW0No77S1T9uw9qNq`), confirmed by PJ on Dec 10. Linked from savagemodernman.com/vid1-4 → "The 50" page (/v4-972459) → Begin Application.
- **Counts:** submissions since Dec 7 (Pacific), yesterday, by day, and how many came from contacts with the Savage campaign tag (`savage-dec-2027-emails`). Totals only.
- **Pending:** the read-only key needs the surveys permission. Until then the page and report say "pending". Once added, the next run fills them in (no code change needed).

## Files

| File | What it is |
|---|---|
| `index.html` | The page |
| `data.json` | Every number the page shows. Totals only. |
| `summary.json` | The morning snapshot (Garrett's numbers) |
| `report.txt` | Garrett's report, the same text as the Copy button |
| `config.json` | Workflows, step IDs, enrolled counts, thresholds, survey |
| `scripts/pull.py` | Reads GHL and builds the data files |
| `scripts/privacy_scan.py` | The privacy check (copied from WC6) |
| `.github/workflows/daily-refresh.yml` | The Action |
| `data/raw/` | Private, never published (`.gitignore`) |

## Keeping it private

- The GHL key lives in the Mac Keychain (`ghl-wuw-kpi`) and as the GitHub secret `GHL_TOKEN`. Never in these files.
- The page has a `noindex` tag and `robots.txt` blocks search engines. Anyone with the link can still open it, so don't share it.
- The privacy scan blocks any push with an email address, phone number, contact ID or key.

## Versions

Page changes bump `PAGE_VERSION` in `index.html` plus `changelog.json` and `CHANGELOG.md`. Data refreshes don't.
