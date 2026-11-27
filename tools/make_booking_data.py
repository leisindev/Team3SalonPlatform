"""Generates the synthetic booking data: data/services.json, data/stylists.json, data/availability.json.

Deterministic (fixed seed), so rerunning gives the same files. All names, shops, and times are
invented. The Chapter 4 stylist search can grow stylists.json to 30+ profiles (with near-duplicates);
keep the same fields so the booking agent's search tool keeps working.
Run: python tools/make_booking_data.py
"""
import json
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
random.seed(552)

SERVICES = {  # base_price: invented synthetic prices, used by the negotiation feature
    "haircut": {"name": "Haircut", "minutes": 45, "price_band": "$$", "base_price": 55},
    "fade": {"name": "Fade", "minutes": 45, "price_band": "$", "base_price": 35},
    "beard trim": {"name": "Beard trim", "minutes": 30, "price_band": "$", "base_price": 20},
    "kids cut": {"name": "Kids' haircut", "minutes": 30, "price_band": "$", "base_price": 25},
    "blowout": {"name": "Blowout", "minutes": 45, "price_band": "$$", "base_price": 45},
    "color": {"name": "All-over color", "minutes": 120, "price_band": "$$$", "base_price": 140},
    "highlights": {"name": "Full highlights", "minutes": 150, "price_band": "$$$", "base_price": 180},
    "balayage": {"name": "Balayage", "minutes": 180, "price_band": "$$$", "base_price": 220},
    "silk press": {"name": "Silk press", "minutes": 90, "price_band": "$$", "base_price": 85},
    "braids": {"name": "Braids", "minutes": 180, "price_band": "$$$", "base_price": 200},
    "extensions": {"name": "Extensions", "minutes": 240, "price_band": "$$$", "base_price": 350},
}

S = [  # id, name, shop, role, services, specialties, bio, hours
    ("ST01", "Andre", "Northside Barber Co.", "barber", ["fade", "beard trim", "haircut", "kids cut"],
     ["skin fades", "beard shaping", "hot towel shaves"], "Barber for 9 years; known for sharp skin fades and beard line-ups.", (8, 16)),
    ("ST02", "Mara", "Copper & Comb Salon", "stylist", ["balayage", "highlights", "color", "haircut"],
     ["lived-in blonde", "balayage", "color correction"], "Colorist who specializes in soft, lived-in balayage and blonde.", (10, 18)),
    ("ST03", "Jun", "Copper & Comb Salon", "stylist", ["haircut", "blowout", "color"],
     ["precision bobs", "short cuts"], "Precision cutter; bobs, pixies, and clean short shapes.", (9, 17)),
    ("ST04", "Tasha", "Bloom Hair Studio", "stylist", ["silk press", "braids", "haircut", "color"],
     ["curly and coily hair", "silk press", "natural hair care"], "Works with curly and coily hair; silk presses and natural styles.", (11, 19)),
    ("ST05", "Leah", "Bloom Hair Studio", "stylist", ["balayage", "highlights", "color", "haircut"],
     ["balayage on curly hair", "curly and coily hair", "dimensional color"], "Colorist; balayage and dimensional color on curly and wavy hair.", (12, 20)),
    ("ST06", "Marco", "Northside Barber Co.", "barber", ["fade", "beard trim", "haircut"],
     ["tapers", "textured crops"], "Barber; tapers, textured crops, and classic scissor cuts.", (10, 18)),
    ("ST07", "Priya", "Copper & Comb Salon", "stylist", ["extensions", "blowout", "haircut"],
     ["tape-in extensions", "volume blowouts"], "Extensions specialist; tape-ins and long blowouts.", (9, 17)),
    ("ST08", "Kofi", "Bloom Hair Studio", "stylist", ["braids", "kids cut", "haircut"],
     ["knotless braids", "kids' styles"], "Braider; knotless braids and kids' styles, patient with first-timers.", (9, 17)),
    ("ST09", "Elena", "Copper & Comb Salon", "stylist", ["color", "highlights", "haircut", "blowout"],
     ["gray coverage", "glossing"], "Colorist; gray coverage, glosses, and natural-looking highlights.", (8, 16)),
    ("ST10", "Sam", "Northside Barber Co.", "barber", ["fade", "kids cut", "haircut", "beard trim"],
     ["kids' cuts", "fades"], "Barber; easygoing with kids, quick clean fades.", (12, 20)),
    ("ST11", "Noor", "Bloom Hair Studio", "stylist", ["haircut", "silk press", "blowout"],
     ["curly cuts", "dry cutting"], "Curly-cut specialist; cuts curls dry, one curl at a time.", (10, 18)),
    ("ST12", "Ben", "Copper & Comb Salon", "stylist", ["haircut", "fade", "color"],
     ["men's cuts", "short color"], "Stylist; men's scissor cuts and subtle color.", (11, 19)),
    # ---- ST13 to ST32: added Nov 27 for the Chapter 4 search corpus (near-duplicates and ambiguous cases) ----
    ("ST13", "Leah", "Copper & Comb Salon", "stylist", ["balayage", "highlights", "color", "haircut"],
     ["balayage on curly hair", "dimensional color"], "Colorist; balayage and dimensional color on curly and wavy hair. Also books at Bloom Hair Studio.", (10, 14)),  # same person as ST05, second shop: duplicate listing
    ("ST14", "Sofia", "Southside Studio", "stylist", ["balayage", "highlights", "color"],
     ["lived-in blonde", "balayage"], "Colorist who specializes in soft, lived-in balayage and blondes.", (9, 17)),  # near-duplicate of ST02's text, different person
    ("ST15", "Grace", "Southside Studio", "stylist", ["haircut", "color", "blowout"],
     ["layered cuts", "glossing"], "Used to do extensions; now focuses on layered cuts and glossy color.", (10, 18)),  # ambiguous: mentions extensions but doesn't offer them
    ("ST16", "Diego", "Northside Barber Co.", "barber", ["fade", "beard trim", "haircut", "kids cut"],
     ["fades", "hair designs", "Spanish-speaking"], "Barber; fades and freehand hair designs. Speaks Spanish and English.", (11, 19)),
    ("ST17", "Hana", "Copper & Comb Salon", "stylist", ["color", "highlights", "haircut"],
     ["vivid fashion color", "pastels", "copper tones"], "Color artist for vivid shades: pink, blue, pastel, and bright copper.", (12, 20)),  # ambiguous: "color" as vivid shades
    ("ST18", "Ruth", "Southside Studio", "stylist", ["color", "haircut", "blowout"],
     ["gray blending", "low-maintenance color"], "Gray blending and low-maintenance color for silver and graying hair.", (8, 16)),  # ambiguous: "color" as gray coverage
    ("ST19", "Omar", "Northside Barber Co.", "barber", ["beard trim", "fade", "haircut"],
     ["beard sculpting", "line-ups", "hot towel shaves"], "Barber focused on beard sculpting, sharp line-ups, and hot towel shaves.", (9, 17)),  # near-duplicate topic of ST01
    ("ST20", "Ivy", "Bloom Hair Studio", "stylist", ["blowout", "haircut", "extensions"],
     ["wedding updos", "event styling"], "Event stylist: wedding updos, formal styling, and long-lasting blowouts.", (9, 17)),
    ("ST21", "Lena", "Copper & Comb Salon", "stylist", ["haircut", "blowout"],
     ["wavy hair", "curtain bangs"], "Cuts that work with natural waves; curtain bangs and soft layers.", (10, 18)),
    ("ST22", "Marcus", "Southside Studio", "barber", ["kids cut", "haircut", "fade"],
     ["sensory-friendly cuts", "kids' cuts"], "Barber offering quiet, sensory-friendly appointments for kids and adults.", (9, 15)),
    ("ST23", "Bea", "Bloom Hair Studio", "stylist", ["braids", "haircut"],
     ["locs maintenance", "retwists", "protective styles"], "Loctician; locs maintenance, retwists, and protective braided styles.", (10, 18)),
    ("ST24", "Theo", "Copper & Comb Salon", "stylist", ["haircut", "blowout"],
     ["men's long hair", "grow-out shaping"], "Helps men grow their hair out; long-hair shaping without losing length.", (11, 19)),
    ("ST25", "Yara", "Southside Studio", "stylist", ["blowout", "silk press", "haircut"],
     ["frizz control", "smoothing blowouts"], "Smoothing blowouts and frizz control for thick, humid-weather hair.", (10, 18)),  # ambiguous: "smoothing" is not a service on the menu
    ("ST26", "Cal", "Copper & Comb Salon", "stylist", ["color", "highlights", "balayage"],
     ["platinum blonde", "bleach and tone"], "Bleach-and-tone specialist for platinum and icy blonde.", (12, 20)),
    ("ST27", "Nina", "Bloom Hair Studio", "stylist", ["kids cut", "haircut"],
     ["kids' first haircuts", "patient with first-timers"], "Kids' first haircuts; patient, quick, and calm with first-timers.", (9, 15)),  # near-duplicate topic of ST08/ST10
    ("ST28", "June", "Bloom Hair Studio", "stylist", ["haircut", "silk press"],
     ["short natural cuts", "tapered natural hair"], "Short natural cuts and tapers for coily hair.", (10, 18)),
    ("ST29", "Ari", "Southside Studio", "stylist", ["balayage", "color", "highlights"],
     ["balayage on dark hair", "caramel tones"], "Balayage for dark brown and black hair; warm caramel and honey tones.", (11, 19)),
    ("ST30", "Kai", "Southside Studio", "stylist", ["silk press", "haircut"],
     ["silk press", "natural hair trims"], "Silk presses and trims for natural hair; heat-protective technique.", (10, 18)),  # near-duplicate topic of ST04
    ("ST31", "Rosa", "Bloom Hair Studio", "stylist", ["color", "haircut", "highlights"],
     ["curly hair", "Spanish-speaking"], "Color and cuts for curly hair. Bilingual, Spanish and English.", (9, 17)),
    ("ST32", "Felix", "Copper & Comb Salon", "stylist", ["haircut", "blowout"],
     ["trainee", "supervised cuts"], "Trainee stylist; haircuts at a lower price under a senior stylist's supervision.", (10, 16)),  # ambiguous: cheaper, less experienced
]

SAT = 5  # weekday() of Saturday
START, END = date(2026, 11, 2), date(2026, 11, 14)  # two-week calendar, Mon to Sat, closed Sundays


def hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def free_blocks(open_h, close_h):
    """Working day minus 1 to 3 existing bookings, as free [start, end] blocks."""
    day_start, day_end = open_h * 60, close_h * 60
    booked = []
    for _ in range(random.randint(1, 3)):
        length = min(random.choice([45, 60, 90, 120, 180]), day_end - day_start - 60)
        start = random.randrange(day_start, day_end - length, 30)
        booked.append((start, start + length))
    booked.sort()
    blocks, cursor = [], day_start
    for b0, b1 in booked:
        if b0 - cursor >= 30:
            blocks.append([hhmm(cursor), hhmm(b0)])
        cursor = max(cursor, b1)
    if day_end - cursor >= 30:
        blocks.append([hhmm(cursor), hhmm(day_end)])
    return blocks


stylists, availability = [], {}
for sid, name, shop, role, services, specs, bio, (o, c) in S:
    stylists.append({"stylist_id": sid, "name": name, "shop": shop, "role": role,
                     "services": services, "specialties": specs, "bio": bio,
                     "hours": {"weekday": [f"{o:02d}:00", f"{c:02d}:00"],
                               "saturday": [f"{max(o, 9):02d}:00", f"{min(c, 15):02d}:00"]}})
    availability[sid] = {}
    d = START
    while d <= END:
        if d.weekday() != 6:
            if d.weekday() == SAT:
                oo, cc = max(o, 9), min(c, 15)  # shorter Saturdays
            else:
                oo, cc = o, c
            availability[sid][d.isoformat()] = free_blocks(oo, cc)
        d += timedelta(days=1)

# Make the demo requests possible (and one impossible) on purpose:
availability["ST01"]["2026-11-07"] = [["09:00", "10:30"], ["12:00", "15:00"]]   # Andre, Saturday morning
availability["ST05"]["2026-11-10"] = [["12:00", "13:00"], ["16:30", "20:00"]]   # Leah, weekday evening balayage
availability["ST05"]["2026-11-12"] = [["17:00", "20:00"]]
availability["ST04"]["2026-11-10"] = [["11:00", "12:30"], ["16:00", "19:00"]]   # Tasha (no balayage service)
for day in availability["ST02"]:                                                # Mara: no evenings
    availability["ST02"][day] = [b for b in availability["ST02"][day] if b[1] <= "17:00"] or [["10:00", "11:00"]]

(ROOT / "data").mkdir(exist_ok=True)
for fname, obj in [("services.json", SERVICES), ("stylists.json", stylists), ("availability.json", availability)]:
    with open(ROOT / "data" / fname, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
print(f"{len(stylists)} stylists, {len(SERVICES)} services, calendar {START} to {END}")
