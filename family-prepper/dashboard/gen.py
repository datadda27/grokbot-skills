"""Build the Prepper Page source from dashboard-data.json.
Usage: python3 gen.py DATA.json [TEMPLATE.tsx] [OUT.tsx]
       python3 gen.py --summary DATA.json   (prints score, setup %, tier, top 3 gaps, task gain as JSON; writes no Page)
       python3 gen.py --family DATA.json [TEMPLATE.tsx] [OUT.tsx]   (the basics-only Family plan Page, v1.2.5)
Defaults: dashboard.template.tsx and dashboard.canvas.tsx next to this file (family-plan.template.tsx and family.canvas.tsx
with --family); $DASH_DATA may stand in for DATA.json.
Only the data file changes between households. The template holds no household text.
gen.py computes the readiness score (earned over every applicable point, so answering only raises it;
Basics, household.prepLevel "basics", is scored against 3 days so the Page does not ask for 14),
setup progress, points waiting, tier, top gaps (gains in stated-weight points), the two-week calculator, and days until each
best-by date, the at-a-glance cards and this week's steps (v1.2.3), the Check these list from `checks` and the food split note (v1.3.0, display only;
scoring is v1 and unchanged), drops any item marked private, and refuses private keys (medicine details, firearms, cash amounts).
The medicines category (id meds, whatever its label) still counts in the score. It is omitted from the Page:
the supply row, the stretch line, gaps, and the next-goal list."""
import json, os, sys, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
USAGE = "usage: python3 gen.py [--summary | --family] DATA.json [TEMPLATE.tsx] [OUT.tsx]   (or set DASH_DATA instead of DATA.json; -h for help)"
MARK = "export const DATA: Dashboard = __DATA__;"
FORBIDDEN = {"medication", "medications", "medicine", "medicines", "dose", "dosage", "doses", "prescription", "prescriptions",
             "rx", "firearm", "firearms", "gun", "guns", "ammo", "ammunition", "cash", "cashamount", "safe", "safecode",
             "pin", "password", "ssn", "lat", "lon", "latitude", "longitude", "coordinates", "address", "email"}
KCAL = {"14+": 2000, "9-13": 1700, "4-8": 1400, "1-3": 1000, "0-1": None}  # reference/us.md calculator; infants: use what the family uses now
TIERS = [("start", "Getting started"), ("72h", "72 hours"), ("2w", "2 weeks")]
UNKNOWN_DAYS = "not counted"
STRETCH_DAYS = 30  # optional 30-day stretch: shown only when the owner asked for it ("30d" in targets.optionalTiers); never scored, never a tier
CORE = ["water", "food", "meds", "sanitation"]
# meds stays in the score and in CORE. It is never named on the Page (v1.3.5).
MEDS_ID = "meds"
# v1.3.0 display windows (Check these). They never change the score.
TESTED_EXPIRY_DAYS = {"power": 365, "comms": 90, "firstaid": 182}  # the medical device uses the maker's interval (bot lists it)
STALE_AFTER_DAYS = 182
ARRIVING_DAYS = 14
ATTENTION_MAX = 8  # v1.3.1: Check these shows up to 8 rows, then "+N more"


def fail(msg, code=2):
    print("gen.py: " + msg, file=sys.stderr)
    if code == 2:
        print(USAGE, file=sys.stderr)
    sys.exit(code)


def check_private(o, path="$"):
    if isinstance(o, dict):
        for k, v in o.items():
            if k.lower() in FORBIDDEN:
                fail("refusing private key '%s' at %s. Keep it in private.json, never in dashboard data." % (k, path), 3)
            check_private(v, path + "." + k)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            check_private(v, "%s[%d]" % (path, i))


# The Family plan Page (v1.2.5) gets only these plan fields, copied by allowlist: never supplies, score, cash,
# medicines, firearms, device details, shopping, alerts, or anything computed.
FAMILY_PLAN_KEYS = ["contacts", "outOfAreaContact", "meetingPlaces", "utilities", "evacuation", "petFriendlyPlace",
                    "shelterSpot", "alertSignup", "evacZoneSource", "awayFromHome"]


def hide_medicines_on_page(d):
    """Drop the medicines category from the Page file after the score is computed.
    The score, tier, and points waiting already include it. The label may be Medicines,
    Daily-use items, or anything else. Matching is by id, not by the words."""
    labels = set()
    kept = []
    for c in d.get("categories") or []:
        if c.get("id") == MEDS_ID:
            if c.get("label"):
                labels.add(c["label"])
            continue
        kept.append(c)
    d["categories"] = kept
    d["expiring"] = [e for e in d.get("expiring") or [] if e.get("category") != MEDS_ID]
    comp = d.get("computed") or {}

    def named(text):
        return any(text == lab or (lab and text.startswith(lab + " ")) for lab in labels)

    comp["gaps"] = [g for g in comp.get("gaps") or [] if g.get("id") != MEDS_ID and not named(g.get("label") or "")]
    comp["uncounted"] = [u for u in comp.get("uncounted") or [] if not named(u.get("label") or "")]
    comp["nextTierNeeds"] = [s for s in comp.get("nextTierNeeds") or [] if not named(s)]
    comp["nextTierRows"] = [r for r in comp.get("nextTierRows") or [] if not named(r.get("title") or "")]
    stretch = comp.get("stretch")
    if stretch:
        stretch = [s for s in stretch if not named(s)]
        comp["stretch"] = stretch or None
    return d


def family_data(d):
    pp = d["printPlan"]
    return {
        **({"_example": d["_example"]} if d.get("_example") else {}),
        "version": d["version"], "asOfLabel": d["asOfLabel"],
        "household": {"name": d["household"]["name"], "hasPets": bool(d["household"]["pets"])},
        "plan": {k: pp[k] for k in FAMILY_PLAN_KEYS if k in pp},
        "family": [{"name": f["name"], "role": f["role"]} for f in d["family"]],
    }


def r1(x):
    return round(x + 0.0, 1)


def apply_counting(d):
    """An inventory batch in progress never lowers the score. `days` holds the owner's estimate (or the finished
    count); `countedDays` holds the running count. The scored value is the higher of the two until the owner says
    counting is complete, then the bot moves the count into `days` and drops `countedDays`.
    v1.3.0: a physical count always wins. With `countScope: "full"` (every spot counted) the count replaces the
    estimate even when it is lower; a partial count keeps the estimate for the spots not counted yet."""
    for c in d["categories"]:
        cd = c.get("countedDays")
        if c["kind"] != "days" or cd is None:
            continue
        est = c["days"]
        if c.get("countScope") == "full":
            c["days"] = cd
            c["countNote"] = "counted %g days (full count%s)" % (r1(cd), "" if est is None else ", estimate was ~%g" % est)
        elif est is None:
            c["days"] = cd
            c["countNote"] = "counted so far %g days" % r1(cd)
        elif cd >= est:
            c["days"] = cd
            c["countNote"] = "counted %g days (estimate was ~%g)" % (r1(cd), est)
        else:
            c["countNote"] = "counted so far %g of ~%g days" % (r1(cd), est)


def attention(d, asof):
    """Check these (v1.3.1). One combined list in priority order: expired tests, stale or unverified lines (and lines
    marked count needed), orders past 14 days, tasks skipped twice, then gear never tested. Up to ATTENTION_MAX rows;
    the rest is a count shown as "+N more", so nothing is hidden silently. Display only; never changes the score."""
    ch = d.get("checks") or {}
    tw = dict(TESTED_EXPIRY_DAYS, **(d["targets"].get("testedExpiryDays") or {}))
    stale_days = d["targets"].get("staleAfterDays") or STALE_AFTER_DAYS

    def age(v):
        return (asof - datetime.date.fromisoformat(v)).days if v else None

    expired, stale, arriving, skipped, untested = [], [], [], [], []
    for x in ch.get("untested") or []:
        a, lim = age(x.get("testedOn")), tw.get(x.get("category"))
        if a is None:
            untested.append({"kind": "untested", "title": x["label"], "detail": "Owned, not tested yet."})
        elif lim is None or a > lim:
            expired.append({"kind": "expired", "title": x["label"], "detail": "Last tested %s. Time for a test." % x["testedOn"]})
    for x in ch.get("stale") or []:
        a = age(x.get("verifiedOn"))
        if a is None or a > stale_days:
            stale.append({"kind": "stale", "title": x["label"],
                          "detail": "Not checked since %s. Still there?" % x["verifiedOn"] if x.get("verifiedOn") else "Never checked. Still there?"})
    for x in ch.get("countNeeded") or []:
        stale.append({"kind": "count", "title": x["label"], "detail": x.get("note") or "Count needed before it counts twice."})
    for x in ch.get("arriving") or []:
        a = age(x.get("orderedOn"))
        if a is None or a > ARRIVING_DAYS:
            arriving.append({"kind": "arriving", "title": x["label"], "detail": "Ordered %s. Did it arrive?" % x["orderedOn"] if x.get("orderedOn") else "Did it arrive?"})
    for t in d.get("taskList") or []:
        if (t.get("skips") or 0) >= 2 and not t.get("askedAfterSkips"):
            skipped.append({"kind": "skipped", "title": t["title"], "detail": "Skipped %d times. Keep it, change it, or drop it?" % t["skips"]})
    out = expired + stale + arriving + skipped + untested
    return out[:ATTENTION_MAX], max(len(out) - ATTENTION_MAX, 0)


def food_split_note(c):
    """v1.3.0: no-cook and cook days with the fuel check, shown on the Food card. Not scored until scoring v2."""
    if c.get("noCookDays") is None and c.get("cookDays") is None:
        return ""
    f = c.get("fuel") or {}
    if f.get("source") == "utility":
        fuel = "cooking uses utility gas, usable only while it flows"
    elif f.get("cylinders") is not None and f.get("hoursPerCylinder") and f.get("cookHoursPerDay"):
        fuel = "fuel covers about %g cook days" % r1(f["cylinders"] * f["hoursPerCylinder"] / f["cookHoursPerDay"])
    else:
        fuel = "fuel check not done yet"
    return "No-cook %s days, cook %s days; %s. " % (
        "?" if c.get("noCookDays") is None else "%g" % c["noCookDays"],
        "?" if c.get("cookDays") is None else "%g" % c["cookDays"], fuel)


def compute(d):
    # v1.2.7: Basics is scored and shown against a few days. A missing level keeps targets.days (older files).
    prep = (d.get("household") or {}).get("prepLevel") or ""
    target = 3 if prep == "basics" else d["targets"]["days"]
    rows = []  # (label, group, points, earned or None, applicable, have, need)
    cats = {c["id"]: c for c in d["categories"]}
    for c in d["categories"]:
        w = c["weight"]
        if c["kind"] == "days":
            if c["days"] is None:
                rows.append((c["label"], "supplies", w, None, True, "not counted yet", "%d days" % target, c["id"]))
            else:
                rows.append((c["label"], "supplies", w, w * min(c["days"] / target, 1), True,
                             c.get("countNote") or "%g days" % c["days"], "%d days" % target, c["id"]))
        else:
            if c["itemsDone"] is None or not c["itemsTotal"]:
                rows.append((c["label"], "supplies", w, None, True, "not counted yet", "checklist", c["id"]))
            else:
                rows.append((c["label"], "supplies", w, w * min(c["itemsDone"] / c["itemsTotal"], 1), True,
                             "%d of %d" % (c["itemsDone"], c["itemsTotal"]), "%d of %d" % (c["itemsTotal"], c["itemsTotal"]), c["id"]))
    for group, items in (("life safety", d["lifeSafety"]), ("plan", d["planItems"])):
        for x in items:
            s = x["status"]
            if s == "na":
                rows.append((x["label"], group, x["points"], None, False, "does not apply", "", x["id"]))
            elif s == "unknown":
                rows.append((x["label"], group, x["points"], None, True, "not counted yet", "done", x["id"]))
            elif s == "open" and x.get("doneShare"):
                share = min(max(x["doneShare"], 0), 1)
                rows.append((x["label"], group, x["points"], x["points"] * share, True,
                             "partly done", "done", x["id"]))
            else:
                rows.append((x["label"], group, x["points"], x["points"] if s == "done" else 0, True,
                             "done" if s == "done" else "open", "done", x["id"]))
    # Score only goes up as the owner answers: the denominator is every applicable point (fixed),
    # unknown items earn 0 and show as "points waiting", and n/a items leave the denominator.
    applicable = sum(r[2] for r in rows if r[4])
    counted = sum(r[2] for r in rows if r[4] and r[3] is not None)
    earned = sum(r[3] for r in rows if r[3] is not None)
    score = round(100 * earned / applicable) if applicable else 0
    coverage = counted / applicable if applicable else 0
    provisional = coverage < 0.8

    def pts(raw):
        # Score points for a raw-weight gain. Equals the stated weight when nothing is n/a.
        return round(100 * raw / applicable) if applicable else 0

    gaps, waiting = [], []
    for r in rows:
        if not r[4] or r[7] == MEDS_ID:
            # meds is already in the score above. It is not named in the gap list.
            continue
        if r[3] is None:
            waiting.append({"label": r[0], "group": r[1], "have": r[5], "need": r[6], "gain": pts(r[2]), "id": r[7], "waiting": True})
            continue
        gain = r[2] - r[3]
        if gain > 0.05:
            gaps.append({"label": r[0], "group": r[1], "have": r[5], "need": r[6], "gain": pts(gain), "id": r[7], "waiting": False})
    order = {"life safety": 0, "supplies": 1, "plan": 2}
    gaps.sort(key=lambda g: (-g["gain"], order.get(g["group"], 3)))
    waiting.sort(key=lambda g: (-g["gain"], order.get(g["group"], 3)))
    top = (gaps + waiting)[:3]
    # Points waiting include medicines. The name is left off the list the Page shows.
    uncounted_rows = [r for r in rows if r[4] and r[3] is None]
    points_waiting = sum(pts(r[2]) for r in uncounted_rows)
    uncounted = [{"label": r[0], "points": pts(r[2])} for r in uncounted_rows if r[7] != MEDS_ID]

    ls = {x["id"]: x["status"] for x in d["lifeSafety"]}
    basics_done = all(ls.get(k) in ("done", "na") for k in ("smoke", "co", "alerts"))
    device_ok = ls.get("device") in ("done", "na", None)

    def core_at(n):
        return all(cats.get(k) and cats[k]["days"] is not None and cats[k]["days"] >= n for k in CORE)

    core_uncounted = any(not cats.get(k) or cats[k]["days"] is None for k in CORE)
    others = [c for c in d["categories"] if c["id"] not in CORE]
    others_ok = all(c["itemsDone"] is not None and c["itemsTotal"] and c["itemsDone"] / c["itemsTotal"] >= 0.5
                    if c["kind"] == "checklist" else (c["days"] is not None and c["days"] >= target / 2) for c in others)
    tier = 0
    if core_at(3) and basics_done and device_ok:
        tier = 1
        if core_at(14) and others_ok:
            tier = 2
    needs = []
    if tier == 0:
        needs += ["%s to 3 days" % cats[k]["label"] for k in CORE if k != MEDS_ID and cats.get(k) and (cats[k]["days"] is None or cats[k]["days"] < 3)]
        needs += [x["label"] for x in d["lifeSafety"] if x["id"] in ("smoke", "co", "alerts") and x["status"] not in ("done", "na")]
        if not device_ok:
            needs.append("Power-dependent device backup plan")
    elif tier == 1 and prep != "basics":
        needs += ["%s to 14 days" % cats[k]["label"] for k in CORE if k != MEDS_ID and cats[k]["days"] < 14]
        for c in others:
            if c["kind"] == "checklist":
                if c["itemsDone"] is None or not c["itemsTotal"]:
                    needs.append("Count %s" % c["label"])
                elif c["itemsDone"] / c["itemsTotal"] < 0.5:
                    needs.append("%s to half (%d of %d now)" % (c["label"], c["itemsDone"], c["itemsTotal"]))
            elif c["days"] is None or c["days"] < target / 2:
                needs.append("%s to %g days" % (c["label"], target / 2))
    stretch = None
    if prep in ("serious", "allin") or "30d" in d["targets"].get("optionalTiers", []):
        stretch = ["%s %s of %d days" % (cats[k]["label"], UNKNOWN_DAYS if cats[k]["days"] is None else "%g" % cats[k]["days"], STRETCH_DAYS)
                   for k in CORE if k != MEDS_ID and cats.get(k)]

    byid = {r[7]: r for r in rows}

    def earned_of(i):
        r = byid.get(i)
        return (r[3] or 0) if r else 0

    def plus(g, rest):
        return "+%d point%s %s" % (g, "" if g == 1 else "s", rest)

    def need_row(title, detail, raw):
        return {"title": title, "detail": detail, "gain": max(pts(raw), 0)}

    next_rows = []
    if tier == 0:
        for k in CORE:
            if k == MEDS_ID:
                continue
            c = cats.get(k)
            if c and (c["days"] is None or c["days"] < 3):
                have = "not counted" if c["days"] is None else "%g" % c["days"]
                next_rows.append(need_row(c["label"], "%s to 3 days" % have, c["weight"] * min(3 / target, 1) - earned_of(k)))
        for x in d["lifeSafety"]:
            if x["id"] in ("smoke", "co", "alerts") and x["status"] not in ("done", "na"):
                next_rows.append(need_row(x["label"], "Not done yet", x["points"] - earned_of(x["id"])))
        if not device_ok:
            next_rows.append(need_row("Power-dependent device backup plan", "Not done yet",
                                      sum(x["points"] - earned_of(x["id"]) for x in d["lifeSafety"] if x["id"] == "device")))
    elif tier == 1 and prep != "basics":
        for k in CORE:
            if k == MEDS_ID:
                continue
            c = cats[k]
            if c["days"] < 14:
                next_rows.append(need_row(c["label"], "%g to 14 days" % c["days"], c["weight"] * min(14 / target, 1) - earned_of(k)))
        for c in others:
            if c["kind"] == "checklist":
                if c["itemsDone"] is None or not c["itemsTotal"]:
                    next_rows.append(need_row(c["label"], "Not counted yet. Count it to see where it stands.", c["weight"]))
                elif c["itemsDone"] / c["itemsTotal"] < 0.5:
                    next_rows.append(need_row(c["label"], "%d of %d now, %d needed" % (c["itemsDone"], c["itemsTotal"], -(-c["itemsTotal"] // 2)),
                                              c["weight"] * 0.5 - earned_of(c["id"])))
            elif c["days"] is None or c["days"] < target / 2:
                next_rows.append(need_row(c["label"], "To %g days" % (target / 2), c["weight"] * 0.5 - earned_of(c["id"])))
    if prep == "basics" and tier >= 1:
        next_rows.append(need_row("Your level", "Basics. One small, low-cost step at a time. A few days is the horizon.", 0))
    elif prep == "serious":
        next_rows.append(need_row("A month or more", "Backup power and bigger stores, one step at a time.", 0))
    elif prep == "allin":
        next_rows.append(need_row("Long-term", "Deep pantry, long-term water and power, a refill plan, and skills. One step at a time.", 0))

    # At-a-glance cards (v1.2.3). Gains use the same 100/applicable scaling as the score; nothing here changes the score.
    top_id = top[0]["id"] if top else None

    def gain_of(ids):
        return pts(sum(byid[i][2] - (byid[i][3] or 0) for i in ids if i in byid and byid[i][4]))

    def status_of(ids, ratio, counted_all):
        if top_id in ids:
            return "Biggest gap"
        if counted_all and gain_of(ids) == 0:
            return "On target"
        if not counted_all:
            return "Not counted yet"
        return "Almost there" if ratio >= 0.75 else "Building"

    def note_of(c):
        cn = c.get("countNote")
        return ((cn[0].upper() + cn[1:] + ". ") if cn else "") + food_split_note(c) + (c.get("note") or "")

    cards = []
    for k, title in (("water", "Water"), ("food", "Food")):
        c = cats.get(k)
        if not c or c["kind"] != "days":
            continue
        known = c["days"] is not None
        ratio = min(c["days"] / target, 1) if known else 0
        g = gain_of([k])
        cards.append({"id": k, "title": c["label"] or title, "value": ("%g" % c["days"]) if known else "Not counted",
                      "unit": ("of %d days" % target) if known else "", "ratio": round(ratio, 3), "tick": round(min(3 / target, 1), 3),
                      "status": status_of([k], ratio, known), "note": note_of(c), "gain": g, "scored": True,
                      "gainText": plus(g, "at %d days" % target) if known and g else
                                  plus(g, "waiting on a count") if g else "At goal", "parts": []})
    lp = [cats[k] for k in ("light", "power") if k in cats and cats[k]["kind"] == "checklist"]
    if lp:
        known = all(c["itemsDone"] is not None and c["itemsTotal"] for c in lp)
        done = sum(c["itemsDone"] or 0 for c in lp)
        total = sum(c["itemsTotal"] or 0 for c in lp)
        ratio = done / total if total else 0
        ids = [c["id"] for c in lp]
        g = gain_of(ids)
        worst = max(lp, key=lambda c: c["weight"] - earned_of(c["id"]))
        cards.append({"id": "lightpower", "title": "Light and power", "value": "%d" % done if known else "Not counted",
                      "unit": ("of %d ready" % total) if known else "", "ratio": round(ratio, 3), "tick": None,
                      "status": status_of(ids, ratio, known), "note": worst.get("note") or "", "gain": g, "scored": True,
                      "gainText": plus(g, "when all ready") if g else "At goal",
                      "parts": [{"label": c["label"], "done": c["itemsDone"], "total": c["itemsTotal"],
                                 "ratio": round(c["itemsDone"] / c["itemsTotal"], 3) if c["itemsDone"] is not None and c["itemsTotal"] else 0}
                                for c in lp]})
    c = cats.get("firstaid")
    if c and c["kind"] == "checklist":
        known = c["itemsDone"] is not None and bool(c["itemsTotal"])
        ratio = c["itemsDone"] / c["itemsTotal"] if known else 0
        g = gain_of(["firstaid"])
        cards.append({"id": "firstaid", "title": c["label"], "value": "%d" % c["itemsDone"] if known else "Not counted",
                      "unit": ("of %d items" % c["itemsTotal"]) if known else "", "ratio": round(ratio, 3), "tick": None,
                      "status": status_of(["firstaid"], ratio, known), "note": c.get("note") or "", "gain": g, "scored": True,
                      "gainText": plus(g, "when complete") if g else "At goal", "parts": []})
    gb = d.get("goBags")
    if gb and gb.get("needed"):
        packed = gb.get("packed") or 0
        cards.append({"id": "gobags", "title": "Go-bags", "value": "%d" % packed, "unit": "of %d packed" % gb["needed"],
                      "ratio": round(min(packed / gb["needed"], 1), 3), "tick": None, "status": "Not scored",
                      "note": gb.get("note") or "", "gain": 0, "scored": False,
                      "gainText": "Not part of the score. Packed bags make leaving faster.", "parts": []})
    plan_ids = [x["id"] for x in d["planItems"] if x["status"] != "na"]
    if plan_ids:
        pdone = sum(1 for x in d["planItems"] if x["status"] == "done")
        papp = sum(byid[i][2] for i in plan_ids)
        pearned = sum(earned_of(i) for i in plan_ids)
        ratio = pearned / papp if papp else 0
        g = gain_of(plan_ids)
        nxt = [x["label"] for x in d["planItems"] if x["status"] in ("open", "unknown")][:2]
        cards.append({"id": "plan", "title": "Plan", "value": "%d" % pdone, "unit": "of %d steps" % len(plan_ids),
                      "ratio": round(ratio, 3), "tick": None, "status": status_of(plan_ids, ratio, True),
                      "note": ("Next: " + "; ".join(nxt) + ".") if nxt else "Every plan step is done.", "gain": g, "scored": True,
                      "gainText": plus(g, "when done") if g else "At goal", "parts": []})

    hh = d["household"]
    kcal = 2000 * hh["adults"]
    infants = 0
    for k in hh["kids"]:
        v = KCAL.get(k["ageBand"])
        if v is None:
            infants += 1
        else:
            kcal += v
    people = hh["adults"] + len(hh["kids"])
    water_day = people * (2 if hh["climateHot"] else 1)
    pet_known = [p for p in hh["pets"] if p["waterGalPerDay"] is not None]
    pet_unknown = [p["name"] for p in hh["pets"] if p["waterGalPerDay"] is None]
    pet_water = sum(p["waterGalPerDay"] for p in pet_known)

    task_gain = 0
    t = d["task"]
    ids = t.get("itemIds") or []
    if ids:
        task_gain = pts(sum(byid[i][2] - (byid[i][3] or 0) for i in ids if i in byid and byid[i][4]))
    elif t["category"] in cats and t["addsDays"] and cats[t["category"]]["kind"] == "days":
        c = cats[t["category"]]
        have = c["days"] or 0
        task_gain = pts(c["weight"] * (min((have + t["addsDays"]) / target, 1) - min(have / target, 1)))

    asof = datetime.date.fromisoformat(d["asOf"])
    att, att_more = attention(d, asof)
    exp = []
    for e in d["expiring"]:
        if e.get("private"):
            continue
        dl = (datetime.date.fromisoformat(e["date"]) - asof).days
        exp.append({"item": e["item"], "category": e["category"], "date": e["date"],
                    "label": datetime.date.fromisoformat(e["date"]).strftime("%b %d, %Y").replace(" 0", " "),
                    "daysLeft": dl, "qty": e["qty"], "location": e["location"], "idea": e["idea"] or "",
                    "estimated": bool(e.get("estimated"))})
    exp.sort(key=lambda e: e["daysLeft"])

    # This week (v1.2.3): the task first, then up to two free open life-safety or plan items, highest points first.
    NOT_FREE = {"radio", "smoke", "co"}  # usually cost money; an item's own `free` flag wins
    week = [{"title": t["title"], "minutes": t["minutes"], "gain": task_gain, "detail": " ".join(t.get("steps") or []) or t["why"]}]
    pool = []
    for oi, (group, items) in enumerate((("life safety", d["lifeSafety"]), ("plan", d["planItems"]))):
        for ii, x in enumerate(items):
            if x["status"] not in ("open", "unknown") or x["id"] in ids:
                continue
            if not x.get("free", x["id"] not in NOT_FREE):
                continue
            pool.append((-pts(x["points"] - earned_of(x["id"])), oi, ii, x))
    pool.sort(key=lambda p: p[:3])
    for g, _, _, x in pool[:2]:
        week.append({"title": x["label"], "minutes": x.get("minutes"), "gain": -g, "detail": x["detail"]})

    hist = d.get("history") or []
    history_first = ({"date": hist[0]["date"], "score": hist[0]["score"]}
                     if len(hist) >= 2 and hist[0]["score"] < score else None)

    sh = d["shopping"]
    budget_pct = (min(sh["spent"] / sh["monthlyBudget"], 1) if sh["monthlyBudget"] and sh["spent"] is not None else None)

    return {
        "score": score, "earned": r1(earned), "counted": r1(counted), "applicable": r1(applicable),
        "coverage": round(coverage, 2), "setupPct": round(100 * coverage), "provisional": provisional,
        "pointsWaiting": points_waiting,
        "tierIndex": tier, "tierId": TIERS[tier][0],
        "tierLabel": TIERS[tier][1] + (" (provisional)" if core_uncounted else ""),
        "nextTierLabel": TIERS[tier + 1][1] if tier + 1 < len(TIERS) else "",
        "nextTierNeeds": needs,
        "nextTierRows": next_rows,
        "tierProvisional": core_uncounted,
        "cards": cards, "weekSteps": week, "historyFirst": history_first,
        "stretch": stretch,
        "gaps": top, "uncounted": uncounted,
        "taskGain": task_gain,
        "calc": {"people": people, "infants": infants, "kcalPerDay": kcal, "kcalTarget": kcal * target,
                 "waterPerDay": water_day, "waterTarget": water_day * target,
                 "petWaterPerDay": r1(pet_water), "petsUnknown": pet_unknown, "hot": hh["climateHot"]},
        "expiring": exp,
        "attention": att, "attentionMore": att_more,
        "budgetPct": None if budget_pct is None else round(budget_pct, 2),
        "activeLevel": ("ACT NOW" if any(a["level"] == "ACT NOW" for a in d["alert"]["active"]) else
                        "PREPARE" if any(a["level"] == "PREPARE" for a in d["alert"]["active"]) else "none"),
    }


def main(argv):
    args = argv[1:]
    if any(a in ("-h", "--help") for a in args):
        print(__doc__.strip() + "\n\n" + USAGE)
        sys.exit(0)
    summary = "--summary" in args
    family = "--family" in args
    if summary and family:
        fail("use --summary or --family, not both")
    args = [a for a in args if a not in ("--summary", "--family")]
    if any(a.startswith("-") for a in args):
        fail("unknown option " + [a for a in args if a.startswith("-")][0])
    if len(args) > 3:
        fail("too many arguments")
    data_p = args[0] if args else os.environ.get("DASH_DATA")
    if not data_p:
        fail("missing DATA.json")
    if not os.path.isfile(data_p):
        fail("data file not found: " + data_p)
    tpl_p = args[1] if len(args) > 1 else os.path.join(HERE, "family-plan.template.tsx" if family else "dashboard.template.tsx")
    out_p = args[2] if len(args) > 2 else os.path.join(HERE, "family.canvas.tsx" if family else "dashboard.canvas.tsx")
    if not summary and not os.path.isfile(tpl_p):
        fail("template not found: " + tpl_p)
    try:
        d = json.load(open(data_p, encoding="utf-8"))
    except ValueError as e:
        fail("data is not valid JSON: %s" % e, 3)
    check_private(d)
    try:
        import jsonschema
        sp = os.path.join(HERE, "schema.json")
        if os.path.isfile(sp):
            errs = list(jsonschema.Draft7Validator(json.load(open(sp))).iter_errors(d))
            if errs:
                for e in errs[:10]:
                    print("schema: %s %s" % (e.json_path, e.message), file=sys.stderr)
                fail("%d schema error(s)" % len(errs), 3)
    except ImportError:
        print("gen.py: jsonschema not installed; checking required sections only", file=sys.stderr)
        sp = os.path.join(HERE, "schema.json")
        if os.path.isfile(sp):
            missing = [k for k in json.load(open(sp)).get("required", []) if k not in d]
            if missing:
                fail("missing section(s): " + ", ".join(missing), 3)
    d.pop("_example", None) if os.environ.get("DASH_STRIP_EXAMPLE") else None
    d["expiring"] = [e for e in d["expiring"] if not e.get("private")]
    # Minors are a stable label plus age band on the Page unless the owner opted in to the name; the name never
    # reaches the Page source. The label is stored per person (pageLabel), never numbered by list position.
    for f in d["family"]:
        if f.get("ageBand") and not f.get("showName"):
            f["name"] = "%s, %s" % (f.get("pageLabel") or "Child", f["ageBand"].replace("-", " to "))
    if family:
        t = open(tpl_p, encoding="utf-8").read()
        fmark = "export const DATA: FamilyPlan = __DATA__;"
        if fmark not in t:
            fail("template is missing the line: " + fmark, 3)
        fd = family_data(d)
        check_private(fd)
        open(out_p, "w", encoding="utf-8").write(t.replace(fmark, "export const DATA: FamilyPlan = " + json.dumps(fd, indent=2, ensure_ascii=False) + ";"))
        print("ok", out_p, os.path.getsize(out_p))
        return
    apply_counting(d)
    d["computed"] = compute(d)
    if summary:
        c = d["computed"]
        print(json.dumps({k: c[k] for k in ("score", "setupPct", "pointsWaiting", "tierLabel", "nextTierLabel",
                                             "nextTierNeeds", "stretch", "gaps", "taskGain")}, indent=1))
        return
    hide_medicines_on_page(d)
    t = open(tpl_p, encoding="utf-8").read()
    if MARK not in t:
        fail("template is missing the line: " + MARK, 3)
    block = "export const DATA: Dashboard = " + json.dumps(d, indent=2, ensure_ascii=False) + ";"
    open(out_p, "w", encoding="utf-8").write(t.replace(MARK, block))
    print("ok", out_p, os.path.getsize(out_p))


if __name__ == "__main__":
    main(sys.argv)
