#!/usr/bin/env python3
"""Prepper v1.3.0 check: scoring stays v1. The sample data must give the same score as v1.2.8, and the
v1.3.0 display fields (checks, changeLog, food split, emergency mode fields) must never move the score.
v1.3.5: the medicines category still moves the score, and the built Page does not show that row or its stretch line.
Run: python3 test_scoring_v1.py   (exit 0 pass, 1 fail)"""
import copy, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "sample-data.json")
EXPECTED = {"score": 60, "setupPct": 93, "pointsWaiting": 7, "tierLabel": "72 hours", "taskGain": 2}  # v1.2.8 on sample-data.json


def summary(d):
    p = os.path.join(tempfile.mkdtemp(), "d.json")
    json.dump(d, open(p, "w"))
    r = subprocess.run([sys.executable, os.path.join(HERE, "gen.py"), "--summary", p], capture_output=True, text=True)
    if r.returncode:
        print("gen.py failed:", r.stderr.strip()); sys.exit(1)
    return json.loads(r.stdout)


def page_data(d):
    folder = tempfile.mkdtemp()
    src = os.path.join(folder, "d.json")
    out = os.path.join(folder, "page.tsx")
    json.dump(d, open(src, "w"))
    r = subprocess.run([sys.executable, os.path.join(HERE, "gen.py"), src,
                        os.path.join(HERE, "dashboard.template.tsx"), out], capture_output=True, text=True)
    if r.returncode:
        print("gen.py page failed:", r.stderr.strip()); sys.exit(1)
    text = open(out, encoding="utf-8").read()
    m = re.search(r"export const DATA: Dashboard = (\{.*?\n\});", text, re.S)
    if not m:
        print("could not read Page data"); sys.exit(1)
    return json.loads(m.group(1))


problems = []
base = json.load(open(SAMPLE, encoding="utf-8"))
s = summary(base)
for k, v in EXPECTED.items():
    if s[k] != v:
        problems.append("%s is %r, expected %r (v1 scoring changed)" % (k, s[k], v))

# Display-only fields must not change the score.
bare = copy.deepcopy(base)
bare.pop("checks", None); bare.pop("changeLog", None)
if summary(bare) != s:
    problems.append("checks or changeLog changed the summary")
split = copy.deepcopy(base)
food = next(c for c in split["categories"] if c["id"] == "food")
food.update({"noCookDays": 1, "cookDays": 2, "fuel": {"source": "cylinders", "cylinders": 1, "hoursPerCylinder": 1, "cookHoursPerDay": 1}})
if summary(split)["score"] != s["score"]:
    problems.append("the food split changed the score (it is display only until scoring v2)")

# A physical count always wins: a full count lower than the estimate lowers the score; a partial count does not.
part = copy.deepcopy(base)
food = next(c for c in part["categories"] if c["id"] == "food")
food["days"], food["countedDays"] = 9, 2
if summary(part)["score"] != summary(dict(part, categories=[dict(c, countedDays=None) if c["id"] == "food" else c for c in part["categories"]]))["score"]:
    problems.append("a partial count lowered the score")
full = copy.deepcopy(part)
next(c for c in full["categories"] if c["id"] == "food")["countScope"] = "full"
if not summary(full)["score"] < summary(part)["score"]:
    problems.append("a full count lower than the estimate did not win")

# Medicines still score. A shorter supply lowers the score. The Page does not name the category.
low = copy.deepcopy(base)
next(c for c in low["categories"] if c["id"] == "meds")["days"] = 0
low_s = summary(low)
if not low_s["score"] < s["score"]:
    problems.append("a lower medicines supply did not lower the score")
hidden = copy.deepcopy(base)
meds = next(c for c in hidden["categories"] if c["id"] == "meds")
meds["label"] = "Daily-use items"
meds["days"] = 4
hidden["household"]["prepLevel"] = "serious"
hidden["targets"]["optionalTiers"] = ["30d"]
hidden_s = summary(hidden)
page = page_data(hidden)
if page["computed"]["score"] != hidden_s["score"]:
    problems.append("hiding medicines on the Page changed the score")
if any(c.get("id") == "meds" for c in page["categories"]):
    problems.append("the medicines category is still in the Page data")
blob = json.dumps(page)
for word in ("Daily-use items", "Medicines"):
    if word in blob:
        problems.append("the Page data still contains %r" % word)
stretch = page["computed"].get("stretch") or []
if any("Daily-use" in line or "Medicines" in line or "meds" in line.lower() for line in stretch):
    problems.append("the stretch line still names medicines: %r" % stretch)
if any(g.get("id") == "meds" for g in page["computed"].get("gaps") or []):
    problems.append("a gap on the Page still uses the medicines id")
# Water, food, and sanitation stay on the stretch line, so the line itself is still there.
if not any(line.startswith("Water ") for line in stretch):
    problems.append("the stretch line dropped a category that should still show")

if problems:
    print("FAIL:\n- " + "\n- ".join(problems)); sys.exit(1)
print("PASS: v1 scoring unchanged on sample data (score %d, %s); display fields do not move it; a full count wins; medicines still score and stay off the Page." % (s["score"], s["tierLabel"]))
