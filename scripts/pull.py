"""Post-WC6 campaigns dashboard: reads GHL (read-only) and writes data.json, summary.json and report.txt.
Totals only: no names, emails, phone numbers or contact IDs are ever written.

Emails are matched by workflow step ID (GHL email stats per step), never by subject.
If GHL errors, returns nothing, or an email's sends go down, the run stops and the last good numbers stay live.
"""
import hashlib, json, os, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import date as Date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, "config.json")))
TZ = ZoneInfo(CFG["timezone"])            # "yesterday" = midnight to midnight Pacific (same as WC6)
ET = ZoneInfo(CFG["display_timezone"])    # every time on the page is Eastern
LOC = CFG["location_id"]
BASE = "https://services.leadconnectorhq.com"
REPORT_FORMAT = 3   # v3: adds Trial Recapture + Card Failure. Numbers already frozen that morning are kept; only missing campaigns are added.
KEEP = "Nothing published; the page keeps the last good numbers."
FLAGS = []


def log(*a):
    print(*a, flush=True)


def token():
    if os.environ.get("GHL_TOKEN"):
        return os.environ["GHL_TOKEN"].strip()
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", "ghl-wuw-kpi", "-w"], capture_output=True, text=True)
        return r.stdout.strip() or None
    except FileNotFoundError:
        return None


class Refused(Exception):
    pass


class API:
    def __init__(self, tok):
        self.tok = tok

    def get(self, path, params=None, version="2021-07-28", soft=False):
        url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
        for i in range(6):
            r = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.tok, "Version": version,
                                                     "Accept": "application/json", "User-Agent": "post-wc6-kpi/1.0"})
            try:
                with urllib.request.urlopen(r, timeout=120) as resp:
                    return json.loads(resp.read() or b"{}")
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(3 * (i + 1)); continue
                if soft and e.code in (401, 403, 404, 422):
                    raise Refused(e.code)
                where = path.split("?")[0].replace(LOC, "{location}")
                if e.code in (401, 403):
                    raise SystemExit(f"Stopped: GoHighLevel refused the key (HTTP {e.code}) on {where}. The GHL_TOKEN secret may be expired. {KEEP}")
                raise SystemExit(f"Stopped: GoHighLevel returned HTTP {e.code} on {where}. {KEEP}")
            except urllib.error.URLError:
                time.sleep(3 * (i + 1))
        raise SystemExit(f"Stopped: no answer from GoHighLevel after 6 tries. {KEEP}")

    def workflows(self):
        return self.get("/workflows/", {"locationId": LOC}).get("workflows", [])

    def step_stats(self, wf, step):
        for attempt in range(3):   # GHL sometimes returns a one-off 404 here
            try:
                s = self.get(f"/emails/locations/{LOC}/campaigns/stats/workflow-campaigns/{wf}", {"subSourceId": step},
                             version="v3", soft=True).get("stats", {})
                return {k: int(s.get(k) or 0) for k in ("sent", "delivered", "opened", "clicked", "unsubscribed", "complained", "permanentFail")}
            except Refused as e:
                log(f"  retrying email stats (HTTP {e})")
                time.sleep(5 * (attempt + 1))
        return None

    def survey_submissions(self, survey_id, since_utc):
        """Returns [(createdAt, contactId)] since since_utc, or raises Refused (no surveys permission on the key)."""
        out, page = [], 1
        while page < 50:
            d = self.get("/surveys/submissions", {"locationId": LOC, "surveyId": survey_id, "page": page, "limit": 100,
                                                  "startAt": since_utc[:10]}, soft=True)
            subs = d.get("submissions", [])
            out += [(s.get("createdAt"), s.get("contactId")) for s in subs if s.get("surveyId", survey_id) == survey_id]
            if len(subs) < 100:
                break
            page += 1
        return [x for x in out if x[0] and x[0] >= since_utc]

    def contacts_with_tag(self, tag):
        """IDs of every contact with this tag (contact search: a lookup, it changes nothing). None if GHL refuses or returns short data."""
        ids, after, total = [], None, None
        for _ in range(50):
            body = {"locationId": LOC, "pageLimit": 100, "filters": [{"field": "tags", "operator": "contains", "value": tag}]}
            if after:
                body["searchAfter"] = after
            d = None
            for i in range(4):
                r = urllib.request.Request(BASE + "/contacts/search", data=json.dumps(body).encode(), method="POST", headers={
                    "Authorization": "Bearer " + self.tok, "Version": "2021-07-28", "Accept": "application/json",
                    "Content-Type": "application/json", "User-Agent": "post-wc6-kpi/1.0"})
                try:
                    with urllib.request.urlopen(r, timeout=120) as resp:
                        d = json.loads(resp.read() or b"{}")
                    break
                except (urllib.error.HTTPError, urllib.error.URLError) as e:
                    if getattr(e, "code", 500) not in (429,) and getattr(e, "code", 500) < 500:
                        return None
                    time.sleep(3 * (i + 1))
            if d is None:
                return None
            rows = d.get("contacts", [])
            total = d.get("total", total)
            ids += [c["id"] for c in rows if tag in (c.get("tags") or [])]   # exact tag only
            if len(rows) < 100:
                break
            after = rows[-1].get("searchAfter")
            if not after:
                return None
        return set(ids) if ids and total is not None and len(ids) >= 0.9 * total else None

    def contact_tags(self, cid):
        try:
            return (self.get(f"/contacts/{cid}", soft=True).get("contact") or {}).get("tags") or []
        except Refused:
            return None


# ---------------------------------------------------------------- helpers
def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def pt_midnight_utc(day):
    d = Date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, tzinfo=TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def send_at(day, hm=None):   # the send moment for a campaign day (6:00 AM ET unless the step has its own time)
    d = Date.fromisoformat(day)
    h, m = map(int, (hm or CFG["send_time_et"]).split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=ET)


def day_label(day, weekday=True):
    d = Date.fromisoformat(day)
    return (d.strftime("%a ") if weekday else "") + f"{d.strftime('%b')} {d.day}"


def clock(hm=None):   # "12:00" -> "12:00 PM ET"
    h, m = map(int, (hm or CFG["send_time_et"]).split(":"))
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'} ET"


def anon(cid):   # one-way hash of a contact ID, so no ID is ever written to the repo
    return hashlib.sha256(cid.encode()).hexdigest()[:16]


def et_stamp(t):   # "Dec 11, 7:04am ET"
    t = t.astimezone(ET)
    return f"{t.strftime('%b')} {t.day}, {t.strftime('%-I:%M%p').lower()} ET"


def pct(a, b, nd=1):
    return f"{(100 * a / b if b else 0.0):.{nd}f}"


def unsubs(n):
    return f"{int(n):,} unsub" + ("" if n == 1 else "s")


def fmt(n):
    return f"{int(n):,}"


# ---------------------------------------------------------------- safety
def safety_check(prev, emails):
    if not prev:
        return None
    old = {e["step_id"]: e for e in prev.get("emails", [])}
    s = CFG["safety"]
    for e in emails:
        o = old.get(e["step_id"])
        if not o:
            continue
        drop = o["sent"] - e["sent"]
        if drop > max(s["sent_drop_ok_count"], o["sent"] * s["sent_drop_ok_pct"] / 100):
            return (f"Stopped: sends for {e['camp_short']} {day_label(e['date'], False)} went down from {fmt(o['sent'])} to "
                    f"{fmt(e['sent'])}. GHL may have returned partial data. {KEEP}")
    return None


# ---------------------------------------------------------------- main
def main():
    tok = token()
    if not tok:
        raise SystemExit(f"Stopped: no GoHighLevel key found (the GHL_TOKEN secret is missing or empty). {KEEP}")
    api = API(tok)
    now = datetime.now(timezone.utc)
    today = now.astimezone(TZ).date()
    yday = (today - timedelta(days=1)).isoformat()
    today_et = now.astimezone(ET).date()
    data_path = os.path.join(ROOT, "data.json")
    prev = json.load(open(data_path)) if os.path.exists(data_path) else None
    log(f"Run at {et_stamp(now)} · Pacific today {today} · yesterday {yday}")

    # ---- workflows (official API): status + plan check
    wfs = {w["id"]: w for w in api.workflows()}
    if not wfs:
        raise SystemExit(f"Stopped: GoHighLevel returned no workflows at all. {KEEP}")
    plan_items = []

    # ---- per-step email stats
    emails, camps = [], {}
    for c in CFG["campaigns"]:
        w = wfs.get(c["workflow_id"])
        if not w:
            plan_items.append(f"{c['workflow_name']} is no longer in GoHighLevel (deleted or moved).")
        else:
            b = c["baseline"]
            newer_v = isinstance(w.get("version"), int) and w["version"] > b["version"]
            newer_u = bool(w.get("updatedAt")) and ts(w["updatedAt"]) > ts(b["updated_at"])
            if newer_v or newer_u:
                plan_items.append(f"{w.get('name') or c['workflow_name']} was edited on {et_stamp(ts(w['updatedAt']))} "
                                  f"(steps may have been added, removed or renamed). Re-read the steps before trusting What's left.")
            if w.get("status") != "published":
                plan_items.append(f"{w.get('name') or c['workflow_name']} is now '{w.get('status')}', not published.")
        log(f"{c['short']}: reading {len(c['steps'])} email steps…")
        rows = []
        for st in c["steps"]:
            v = api.step_stats(c["workflow_id"], st["id"])
            if v is None:
                raise SystemExit(f"Stopped: GHL wouldn't return stats for {st['name']}. {KEEP}")
            sent = v["sent"] >= c.get("sent_min", CFG["sent_min"])
            due = send_at(st["date"], st.get("time")) if not st.get("on_enroll") else None
            if not sent and due and now > due + timedelta(hours=3):
                plan_items.append(f"{st['name']} was due {day_label(st['date'])}, {clock(st.get('time'))}, but GHL shows {v['sent']} sends.")
            e = {"camp": c["key"], "camp_short": c["short"], "step_id": st["id"], "date": st["date"], "step": st["name"],
                 "subject": st["subject"], "status": "sent" if sent else "scheduled", "time": clock(st.get("time")),
                 "sent": v["sent"], "delivered": v["delivered"], "opened": v["opened"], "clicked": v["clicked"],
                 "unsub": v["unsubscribed"], "bounced": v["permanentFail"], "complaints": v["complained"]}
            rows.append(e)
            log(f"  {st['date']} sent {fmt(e['sent'])} · delivered {fmt(e['delivered'])} · opened {fmt(e['opened'])} · "
                f"clicked {fmt(e['clicked'])} · unsub {e['unsub']} · bounced {e['bounced']}")
        emails += rows
        sent_rows = [r for r in rows if r["status"] == "sent"]
        nxt = next((r for r in rows if r["status"] != "sent"), None)
        camps[c["key"]] = {
            "key": c["key"], "name": c["name"], "short": c["short"], "audience": c["audience"], "color": c["color"],
            "enrolled": c["enrolled"], "new_until": c.get("new_until"), "no_links": c["no_links"], "link": c.get("link"),
            "workflow_status": (w or {}).get("status"), "planned": len(rows), "sent": len(sent_rows),
            "left": len(rows) - len(sent_rows), "last": rows[-1]["date"],
            "next": {"date": nxt["date"], "subject": nxt["subject"], "label": f"{day_label(nxt['date'])}, {nxt['time']}"} if nxt else None,
        }

    stop = safety_check(prev, emails)
    if stop:
        raise SystemExit(stop)

    # ---- Savage applications (survey). Needs the surveys permission on the key; until then "pending".
    A = CFG["applications"]
    since_utc = pt_midnight_utc(A["since"])
    apps = {"survey_name": A["survey_name"], "since": A["since"], "status": "pending"}
    try:
        subs = api.survey_submissions(A["survey_id"], since_utc)
        by_day = {}
        for t, _ in subs:
            d = ts(t).astimezone(TZ).date().isoformat()
            by_day[d] = by_day.get(d, 0) + 1
        tag = next(c["campaign_tag"] for c in CFG["campaigns"] if c.get("campaign_tag"))
        uniq = {cid for _, cid in subs if cid}
        tagged_ids, unknown = set(), 0
        for cid in uniq:
            tags = api.contact_tags(cid)
            if tags is None:
                unknown += 1
            elif tag in tags:
                tagged_ids.add(cid)
        tagged = len(tagged_ids)
        # Garrett's report counts through the end of yesterday (Pacific), like its email "To date" lines; the page stays live.
        upto = [cid for t, cid in subs if ts(t).astimezone(TZ).date().isoformat() <= yday]
        apps.update(status="ok", to_date=len(subs), yesterday=by_day.get(yday, 0), today=by_day.get(today.isoformat(), 0),
                    people=len(uniq), from_campaign=tagged, by_day=dict(sorted(by_day.items())),
                    to_yday=len(upto), from_campaign_yday=len({c for c in upto if c in tagged_ids}))
        if unknown:
            FLAGS.append(f"{unknown} applicant contact(s) couldn't be read for the campaign tag.")
        log(f"Applications: {len(subs)} since {A['since']} · {apps['yesterday']} yesterday · {tagged} from campaign contacts")
    except Refused as e:
        apps["why"] = f"The GHL key can't read surveys yet (HTTP {e})."
        log(f"Applications: pending — the key has no surveys permission yet (HTTP {e}).")
        if prev and (prev.get("applications") or {}).get("status") == "ok":   # keep last good numbers, never go back to pending silently
            apps = prev["applications"]
            FLAGS.append("Survey read refused this run; showing the last good application numbers.")

    # ---- campaign results (Trial Recapture -> Reactivated, Card Failure -> Card fixed)
    for c in CFG["campaigns"]:
        if c.get("result"):
            old = ((prev or {}).get("campaigns", {}).get(c["key"]) or {}).get("result") or {}
            camps[c["key"]]["result"] = campaign_result(api, c, old, prev, today, yday)

    # ---- totals
    def tot(rows):
        t = {k: sum(r[k] for r in rows) for k in ("sent", "delivered", "opened", "clicked", "unsub", "bounced", "complaints")}
        t["emails"] = len(rows)
        return t

    for k, c in camps.items():
        rows = [e for e in emails if e["camp"] == k and e["status"] == "sent"]
        c["to_date"] = tot(rows)                                    # page: every email sent so far
        c["to_yday"] = tot([r for r in rows if r["date"] <= yday])  # Garrett's report: through the end of yesterday
        y = [e for e in rows if e["date"] == yday]
        c["yesterday"] = {**tot(y), "subject": y[0]["subject"] if y else None, "date": yday}

    # ---- frozen morning snapshot: the first run of each Pacific day (the 7am ET run) sets Garrett's report
    def freeze(c):
        res = c.get("result")
        return {"yesterday": c["yesterday"], "to_date": c["to_yday"], "left": c["left"], "next": c["next"],
                **({"result": {k: res.get(k) for k in ("label", "status", "yesterday", "to_yday")}} if res else {})}

    APP_KEYS = ("status", "to_date", "yesterday", "from_campaign", "to_yday", "from_campaign_yday")
    frozen = (prev or {}).get("frozen") or {}
    if frozen.get("yesterday") != yday:
        frozen = {"format": REPORT_FORMAT, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "as_of": et_stamp(now), "yesterday": yday,
                  "camps": {k: freeze(c) for k, c in camps.items()}, "applications": {k: apps.get(k) for k in APP_KEYS}}
        log("Morning snapshot set: today's report is fixed until tomorrow's 7am run.")
    else:
        missing = [k for k in camps if k not in frozen["camps"]]
        if missing:   # a campaign was added after this morning's report: add it, leave the other numbers as they were
            frozen["camps"].update({k: freeze(camps[k]) for k in missing})
            frozen["as_of"] += f"; {' + '.join(camps[k]['short'] for k in missing)} {et_stamp(now).split(', ')[1]}"
            log("Added to today's report: " + ", ".join(missing))
        for k, c in camps.items():   # a result source was confirmed later in the day: fill it in
            if (c.get("result") or {}).get("status") == "ok" and (frozen["camps"][k].get("result") or {}).get("status") != "ok":
                frozen["camps"][k]["result"] = freeze(c)["result"]
        if (frozen.get("applications") or {}).get("status") == "pending" and apps.get("status") == "ok":
            frozen["applications"] = {k: apps.get(k) for k in APP_KEYS}
        frozen["format"] = REPORT_FORMAT
    frozen["report"] = render_report(yday, frozen["as_of"], frozen["camps"], frozen["applications"])

    start = Date.fromisoformat(CFG["campaign_start"])
    days = (Date.fromisoformat(CFG["campaign_end"]) - start).days + 1
    day_n = min(days, max(0, (today_et - start).days + 1))
    data = {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "as_of": et_stamp(now),
        "today": today.isoformat(), "yesterday": yday, "day": day_n, "days": days,
        "campaign_start": CFG["campaign_start"], "campaign_end": CFG["campaign_end"],
        "update_times_et": CFG["update_times_et"], "thresholds": CFG["thresholds"],
        "campaigns": camps, "emails": [{k: v for k, v in e.items() if k != "camp_short"} for e in emails],
        "applications": apps,
        "plan_check": {"stale": bool(plan_items), "items": plan_items},
        "flags": FLAGS, "frozen": frozen,
    }
    for f in plan_items + FLAGS:
        log("! " + f)
    json.dump(data, open(data_path, "w"), indent=1)
    open(os.path.join(ROOT, "report.txt"), "w").write(frozen["report"] + "\n")
    summary = {"as_of": frozen["as_of"], "yesterday": frozen["yesterday"], "camps": frozen["camps"], "applications": frozen["applications"]}
    json.dump(summary, open(os.path.join(ROOT, "summary.json"), "w"), indent=1)
    log("Wrote data.json, summary.json, report.txt")


def campaign_result(api, c, old, prev, today, yday):
    """Totals only. type "tag": people on the watch list who have the tag now, each counted once, on the day it was first seen."""
    R = c["result"]
    if R["type"] != "tag":
        log(f"{c['short']}: {R['label'].lower()} pending (source not confirmed yet).")
        return {"label": R["label"], "status": "pending"}
    ids = api.contacts_with_tag(R["tag"])
    if ids is None:
        FLAGS.append(f"GHL didn't return the {R['tag']} tag list this run; showing the last good {R['label'].lower()} number.")
        if old.get("status") == "ok":   # last good people, day counts redone for today
            seen = dict(old["seen"])
        else:
            return {"label": R["label"], "status": "pending"}
    else:
        seen = {**R.get("seed", {}), **(old.get("seen") or {})}
        # GHL gives no tag date. A tag first seen by the first run of a Pacific day came in since the last run the day before, so it counts for yesterday.
        day = yday if prev and prev.get("today") == yday else today.isoformat()
        watch = set(R["watch"])
        for h in sorted({anon(i) for i in ids} & watch):
            seen.setdefault(h, day)
    by_day = {}
    for d in seen.values():
        by_day[d] = by_day.get(d, 0) + 1
    out = {"label": R["label"], "status": "ok", "to_date": len(seen), "yesterday": by_day.get(yday, 0),
           "to_yday": sum(n for d, n in by_day.items() if d <= yday), "by_day": dict(sorted(by_day.items())), "seen": seen}
    log(f"{c['short']}: {R['label'].lower()} {out['to_date']} to date · {out['yesterday']} yesterday")
    return out


def render_report(yday, stamp, C, apps):
    def nxt(c):
        return f"next: {c['next']['label']}" if c["next"] else "all sent"

    def yline(c, clicks):
        y = c["yesterday"]
        if not y["emails"]:
            return "Yesterday: no email sent"
        parts = [f"{fmt(y['sent'])} sent", f"{pct(y['opened'], y['delivered'])}% opened"]
        if clicks:
            parts.append(f"{pct(y['clicked'], y['delivered'], 2)}% clicked")
        parts.append(unsubs(y["unsub"]))
        return f"Yesterday: {y['subject']} — " + " · ".join(parts)

    enrolled = {c["key"]: c["enrolled"] for c in CFG["campaigns"]}

    def small(key, title):   # Trial Recapture + Card Failure
        c, t, r = C[key], C[key]["to_date"], C[key]["result"]
        res = fmt(r["to_yday"]) if r["status"] == "ok" else "pending"
        return ["", f"{title} ({fmt(enrolled[key])} {next(x['audience'] for x in CFG['campaigns'] if x['key'] == key)})", yline(c, True),
                f"To date: {em(t['emails'])} · {fmt(t['sent'])} sent · {pct(t['opened'], t['delivered'])}% opened · "
                f"{pct(t['clicked'], t['delivered'], 2)}% clicked · {r['label']}: {res}"]

    op, sv = C["op"], C["sv"]
    t1, t2 = op["to_date"], sv["to_date"]
    d = Date.fromisoformat(yday)
    if apps.get("status") == "ok":
        aline = (f"Applications: {apps['yesterday']} yesterday · {apps.get('to_yday', apps['to_date'])} to date "
                 f"({apps.get('from_campaign_yday', apps['from_campaign'])} from campaign contacts)")
    else:
        aline = "Applications: pending (survey access being added)"
    em = lambda n: f"{n} email" + ("" if n == 1 else "s")
    lines = [
        f"After WarriorCon 6 — campaigns report for {d.strftime('%a')} {d.strftime('%b')} {d.day} (updated {stamp})",
        "",
        f"LEFT TO SEND (until {day_label(CFG['campaign_end'], False)})",
        f"One Pivot: {em(op['left'])} — {nxt(op)}",
        f"Savage: {em(sv['left'])} — {nxt(sv)}",
        f"Trial Recapture: {em(C['tr']['left'])} — {nxt(C['tr'])}",
        f"Card Failure: {em(C['cf']['left'])} — {nxt(C['cf'])}",
        "",
        f"WC6 + ONE PIVOT ({fmt(enrolled['op'])} graduates with the app)",
        yline(op, False),
        f"To date: {em(t1['emails'])} · {fmt(t1['sent'])} sent · {pct(t1['opened'], t1['delivered'])}% opened · "
        f"{unsubs(t1['unsub'])} · {pct(t1['bounced'], t1['sent'])}% bounced",
        "",
        f"SAVAGE SYNDICATE ({fmt(enrolled['sv'])} men)",
        yline(sv, True),
        f"To date: {em(t2['emails'])} · {fmt(t2['sent'])} sent · {pct(t2['opened'], t2['delivered'])}% opened · "
        f"{pct(t2['clicked'], t2['delivered'], 2)}% clicked · {unsubs(t2['unsub'])}",
        aline,
        *small("tr", "TRIAL RECAPTURE"),
        *small("cf", "CARD FAILURE"),
        "",
        "(One Pivot emails have no links, so no click rate. Opens include Apple Mail auto-opens.)",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
