"""Generate data/seed_diary.json: the 14-day, 3-person demo diary with known patterns.

Run:  python data/build_seed.py
The generated JSON ships in the repo; this script documents how it was laid out.

Buried patterns (spec section 7):
  * Shrimp -> rash (Sam): 3 co-occurrences (lags 3h, 2h, 5h), 1 quiet exposure (Tue 17 lunch).
  * Milk -> bloating (Sam): 4 co-occurrences, 2 quiet exposures, 2 bloating episodes
    with no milk in window but wheat present (Mon 23, Sat 28).
  * Hotpot (Tue 24 dinner, whole family): shrimp paste, beer, chili oil, ... -> Sam rash 5h later.
  * Ibuprofen + chocolate before Sat 21 headache.
  * Household: Jordan eats the hotpot and two other shrimp meals, never sick.
    Lily eats the hotpot (her only shrimp) and gets a rash once.
  * Grapefruit (Wed 18, Wed 25 breakfast) + daily atorvastatin.
  * Confounder-heavy headache Thu 26 10:00: 4h sleep, stress 5/5, weather swing, late night.
  * Shrimp also precedes 2 of Sam's 3 stomach-pain episodes.
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
DAY0 = datetime(2026, 11, 16)  # Monday

S, J, L = "p-sam", "p-jordan", "p-lily"
ADULTS = [S, J]
FAMILY = [S, J, L]

meals, episodes, doses, confounders = [], [], [], []


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return DAY0 + timedelta(days=day - 1, hours=h, minutes=m)


def meal(day, hhmm, mtype, eaters, foods, note="", skip=None, amounts=None):
    """amounts: {food: small|normal|large} -> INCLUDES.amount (v2.1 dose-response)."""
    t = at(day, hhmm)
    mid = f"m-{t:%m%d}-{mtype}" + ("" if eaters != [J] and eaters != [L] else f"-{eaters[0][2:]}")
    meals.append({
        "id": mid, "at": t.isoformat(), "meal_type": mtype, "note": note,
        "eaters": [{"person": p, "portion": "shared" if len(eaters) > 1 else "solo",
                    "skip": (skip or {}).get(p, [])} for p in eaters],
        "items": [{"food": f, "amount": (amounts or {}).get(f, "normal")} for f in foods],
    })
    return mid


def ep(person, day, hhmm, symptom, severity, duration_min=120, note=""):
    t = at(day, hhmm)
    episodes.append({"id": f"e-{t:%m%d-%H%M}-{person[2:]}", "person": person, "symptom": symptom,
                     "started_at": t.isoformat(), "severity": severity,
                     "duration_min": duration_min, "note": note})


def conf(person, day, hhmm, kind, **props):
    t = at(day, hhmm)
    confounders.append({"id": f"c-{t:%m%d-%H%M}-{kind}-{person[2:]}", "person": person,
                        "kind": kind, "at": t.isoformat(), **props})


# ---------------------------------------------------------------- meals
# Day 1 Mon 16
meal(1, "07:30", "breakfast", ADULTS, ["toast", "scrambled eggs", "black coffee"])
meal(1, "12:30", "lunch", [S], ["latte", "grilled pork", "steamed rice"])
meal(1, "19:00", "dinner", FAMILY, ["steamed rice", "grilled pork", "bok choy stir-fry"])
ep(S, 1, "17:30", "bloating", 3)
# Day 2 Tue 17
meal(2, "07:30", "breakfast", ADULTS, ["oatmeal", "banana", "black coffee"])
meal(2, "12:30", "lunch", ADULTS, ["shrimp fried rice", "green tea"], note="noodle bar near office",
     amounts={"shrimp fried rice": "small"})
meal(2, "19:00", "dinner", FAMILY, ["steamed rice", "steamed fish", "stir-fried cabbage", "tomato egg stir-fry"])
# Day 3 Wed 18
meal(3, "07:30", "breakfast", ADULTS, ["grapefruit", "toast", "black coffee"])
meal(3, "12:30", "lunch", [S], ["spicy beef noodle soup", "apple"])
meal(3, "19:00", "dinner", FAMILY, ["steamed rice", "mapo tofu", "broccoli"])
meal(3, "21:30", "snack", [S], ["night market skewer"], note="not in the dictionary")
# Day 4 Thu 19
meal(4, "07:30", "breakfast", ADULTS, ["yogurt", "granola", "black coffee"])
meal(4, "12:30", "lunch", [S], ["cucumber roll", "miso soup"])
meal(4, "19:00", "dinner", [S], ["shrimp dumplings", "cucumber salad"], note="work dinner",
     amounts={"shrimp dumplings": "large"})
ep(S, 4, "22:00", "rash", 3, 240, "itchy welts on arms")
ep(S, 4, "23:00", "stomach pain", 2, 90)
# Day 5 Fri 20
meal(5, "07:30", "breakfast", ADULTS, ["toast", "fried egg", "black coffee"])
meal(5, "12:30", "lunch", [S], ["kung pao chicken", "steamed rice"])
meal(5, "18:30", "dinner", FAMILY, ["cheese pizza"])
ep(S, 5, "23:30", "bloating", 3)
# Day 6 Sat 21
meal(6, "09:00", "breakfast", FAMILY, ["pancakes", "maple syrup", "fruit bowl"])
meal(6, "12:30", "lunch", FAMILY, ["avocado toast", "carrot sticks"])
meal(6, "13:30", "snack", [S], ["dark chocolate"])
meal(6, "19:00", "dinner", FAMILY, ["steamed rice", "beef stir-fry"])
ep(S, 6, "14:00", "bloating", 2)
ep(S, 6, "16:00", "headache", 3, 180)
# Day 7 Sun 22
meal(7, "09:00", "breakfast", ADULTS, ["fruit bowl", "black coffee"])
meal(7, "12:30", "lunch", [S], ["shrimp tempura", "steamed rice"])
meal(7, "19:00", "dinner", FAMILY, ["chicken soup", "steamed rice"])
ep(S, 7, "14:30", "rash", 3, 180)
ep(S, 7, "15:30", "stomach pain", 2, 60)
# Day 8 Mon 23
meal(8, "07:30", "breakfast", ADULTS, ["jam toast", "black coffee"])
meal(8, "12:30", "lunch", [S], ["udon"])
meal(8, "18:00", "dinner", FAMILY, ["spaghetti bolognese"])
ep(S, 8, "23:00", "bloating", 2)
# Day 9 Tue 24 -- the hotpot
meal(9, "07:30", "breakfast", ADULTS, ["oatmeal", "banana", "black coffee"])
meal(9, "12:30", "lunch", [S], ["steamed rice", "tomato egg stir-fry"])
HOTPOT = meal(9, "18:30", "dinner", FAMILY,
              ["shrimp paste", "beef tripe", "lamb slices", "napa cabbage", "tofu",
               "glass noodles", "chili oil", "beer"],
              note="Tuesday hotpot at Golden Pot", skip={L: ["beer", "chili oil"]})
ep(S, 9, "23:30", "rash", 4, 300, "rash by midnight, neck and arms")
ep(L, 10, "00:30", "rash", 2, 120, "red patches on cheeks")
# Day 10 Wed 25
meal(10, "07:30", "breakfast", ADULTS, ["grapefruit", "toast", "black coffee"])
meal(10, "12:30", "lunch", [S], ["latte", "bagel"])
meal(10, "19:00", "dinner", FAMILY, ["steamed rice", "grilled salmon", "spinach salad"])
ep(S, 10, "17:00", "bloating", 3)
# Day 11 Thu 26
meal(11, "07:00", "breakfast", ADULTS, ["oatmeal", "jam toast", "green tea"])
meal(11, "12:30", "lunch", [S], ["tomato egg stir-fry", "steamed rice", "apple"])
meal(11, "19:00", "dinner", FAMILY, ["mac and cheese", "carrot sticks"])
ep(S, 11, "10:00", "headache", 4, 240, "after a terrible night")
# Day 12 Fri 27
meal(12, "07:30", "breakfast", ADULTS, ["toast", "fried egg", "black coffee"])
meal(12, "12:30", "lunch", [S], ["ramen"])
meal(12, "18:00", "dinner", [L], ["fish fingers", "potato wedges"], note="Lily at grandma's")
meal(12, "19:00", "dinner", ADULTS, ["chicken curry", "steamed rice"])
ep(S, 12, "16:00", "stomach pain", 2, 60)
ep(S, 12, "21:30", "reflux", 3, 90)
# Day 13 Sat 28
meal(13, "09:00", "breakfast", ADULTS, ["toast", "scrambled eggs", "black coffee"])
meal(13, "12:00", "lunch", FAMILY, ["chicken sandwich", "apple"])
meal(13, "19:00", "dinner", FAMILY, ["steamed rice", "grilled pork", "stir-fried cabbage"])
ep(S, 13, "16:00", "bloating", 2, 120, "period started")
# Day 14 Sun 29
meal(14, "09:00", "breakfast", ADULTS, ["oatmeal", "apple", "black coffee"])
meal(14, "12:30", "lunch", [S], ["steamed rice", "cucumber salad", "miso soup"])
meal(14, "12:30", "lunch", [J], ["shrimp tempura", "steamed rice"], note="Jordan, lunch out")
meal(14, "19:00", "dinner", FAMILY, ["steamed rice", "steamed fish", "broccoli"])

# ---------------------------------------------------------------- medication
for d in range(1, 15):
    doses.append({"person": S, "medication": "atorvastatin", "at": at(d, "21:00").isoformat(), "dose": "20 mg"})
doses.append({"person": S, "medication": "ibuprofen", "at": at(6, "10:00").isoformat(), "dose": "400 mg"})

# ---------------------------------------------------------------- confounders
for d in range(1, 15):
    hours, quality = (7.5, "good")
    if d == 11:
        hours, quality = (4, "poor")
    elif d in (6, 9):
        hours, quality = (6.5, "ok")
    conf(S, d, "06:30", "sleep", hours=hours, quality=quality)
    level = {10: 5, 5: 3}.get(d, 2)
    conf(S, d, "21:30", "stress", level=level, note="deadline crunch" if level == 5 else "")
    temp, swing = (12, 3)
    if d == 11:
        temp, swing = (4, 9)
    conf(S, d, "08:00", "weather", temp_c=temp, swing_c=swing)
    conf(J, d, "06:30", "sleep", hours=7, quality="good")
conf(S, 3, "18:00", "exercise", intensity="medium", duration_min=30)
conf(S, 8, "18:00", "exercise", intensity="medium", duration_min=40)
conf(S, 9, "18:30", "activity", activity="alcohol")
conf(S, 10, "23:45", "activity", activity="late night")
conf(S, 13, "08:00", "menstrual", cycle_day=1, phase="menstrual")
conf(S, 14, "08:00", "menstrual", cycle_day=2, phase="menstrual")
conf(S, 1, "08:00", "menstrual", cycle_day=17, phase="luteal")

seed = {
    "persons": [
        {"id": S, "name": "Sam", "role": "primary", "track_menstrual": True},
        {"id": J, "name": "Jordan", "role": "partner", "track_menstrual": False},
        {"id": L, "name": "Lily", "role": "child", "track_menstrual": False},
    ],
    "symptoms": ["bloating", "rash", "diarrhea", "reflux", "headache", "stomach pain", "nausea", "fatigue"],
    "medications": [
        {"name": "atorvastatin", "category": "statin", "active_ingredient": "atorvastatin"},
        {"name": "ibuprofen", "category": "NSAID", "active_ingredient": "ibuprofen"},
        {"name": "cetirizine", "category": "antihistamine", "active_ingredient": "cetirizine"},
    ],
    "meals": meals,
    "episodes": episodes,
    "doses": doses,
    "confounders": confounders,
    "plans": [],
}

if __name__ == "__main__":
    out = HERE / "seed_diary.json"
    out.write_text(json.dumps(seed, indent=1), encoding="utf-8")
    print(f"wrote {out}: {len(meals)} meals, {len(episodes)} episodes, "
          f"{len(doses)} doses, {len(confounders)} confounder logs")
