#!/usr/bin/env python3
"""
Koi pond contribution graph.

Fetches a GitHub user's contribution calendar and renders it as a pond:
contribution cells are lily tiles, and koi swim looping paths through your
most active days, leaving ripples on the cells they pass.

No third-party dependencies (stdlib only), so it runs as-is in GitHub Actions.

Usage:
  GITHUB_TOKEN=... python generate_koi.py --user <login> --out dist
  python generate_koi.py --demo --out dist        # fake data, no token needed
"""
import argparse
import datetime as dt
import json
import math
import os
import random
import urllib.request

# ---------------------------------------------------------------- layout
CELL = 11          # cell size (px)
GAP = 3            # gap between cells
STEP = CELL + GAP
MARGIN = 18

LEVELS = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2,
          "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}

THEMES = {
    "light": {
        "water_top": "#e8f4f8", "water_bottom": "#cfe6ee",
        "cells": ["#c3dde6", "#a6dcb5", "#6cc28a", "#3a9d5d", "#1f6e3c"],
        "ripple": "#ffffff", "shadow": "#2b5566", "text": "#4a7383",
    },
    "dark": {
        "water_top": "#0d2430", "water_bottom": "#081820",
        "cells": ["#143341", "#1d5a3f", "#2a8050", "#3fae66", "#6be38f"],
        "ripple": "#bfe9ff", "shadow": "#000000", "text": "#7fa8b8",
    },
}

# Koi varieties: (base body colour, patch colours, fin colour)
VARIETIES = [
    ("#fbf7f0", ["#e2401c", "#e2401c", "#f05a28"], "#fdfaf5"),   # kohaku
    ("#f5f1ea", ["#d93a1a", "#1d1d1f", "#1d1d1f"], "#f0ebe3"),   # showa / sanke
    ("#f2b632", ["#f7cc5a", "#e89f1c"], "#f8d77a"),              # ogon (gold)
    ("#8fa9b8", ["#e0663a", "#6f8ea1"], "#d98a5c"),              # asagi
    ("#f07a28", ["#ffffff", "#f59a50"], "#f9a868"),              # orange butterfly
]

QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { contributionCount contributionLevel date weekday } }
      }
    }
  }
}
"""


# ---------------------------------------------------------------- data
def fetch_calendar(login, token):
    body = json.dumps({"query": QUERY, "variables": {"login": login}}).encode()
    req = urllib.request.Request(
        "https://api.github.com/graphql", data=body,
        headers={"Authorization": f"bearer {token}",
                 "Content-Type": "application/json",
                 "User-Agent": "koi-pond-generator"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    if "errors" in data:
        raise SystemExit(f"GitHub API error: {data['errors']}")
    cal = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    cells = []
    for w, week in enumerate(cal["weeks"]):
        for day in week["contributionDays"]:
            cells.append({"w": w, "d": day["weekday"],
                          "count": day["contributionCount"],
                          "level": LEVELS.get(day["contributionLevel"], 0)})
    return cells, cal["totalContributions"]


def demo_calendar(seed=7):
    rnd = random.Random(seed)
    cells, total = [], 0
    for w in range(53):
        busy = 0.5 + 0.5 * math.sin(w / 6)
        for d in range(7):
            c = max(0, int(rnd.gauss(busy * 6, 3))) if rnd.random() < 0.75 else 0
            total += c
            lvl = 0 if c == 0 else min(4, 1 + c // 3)
            cells.append({"w": w, "d": d, "count": c, "level": lvl})
    return cells, total


def cell_center(c):
    return (MARGIN + c["w"] * STEP + CELL / 2, MARGIN + c["d"] * STEP + CELL / 2)


# ---------------------------------------------------------------- geometry
def catmull_rom_closed(pts):
    """Closed Catmull-Rom spline through pts -> list of cubic Bezier segments."""
    n = len(pts)
    segs = []
    for i in range(n):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        segs.append((p1, c1, c2, p2))
    return segs


def bezier_len(seg, steps=24):
    p0, c1, c2, p3 = seg
    length, prev = 0.0, p0
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        x = mt**3*p0[0] + 3*mt*mt*t*c1[0] + 3*mt*t*t*c2[0] + t**3*p3[0]
        y = mt**3*p0[1] + 3*mt*mt*t*c1[1] + 3*mt*t*t*c2[1] + t**3*p3[1]
        length += math.hypot(x - prev[0], y - prev[1])
        prev = (x, y)
    return length


def segs_to_path(segs):
    f = lambda p: f"{p[0]:.1f},{p[1]:.1f}"
    d = [f"M{f(segs[0][0])}"]
    d += [f"C{f(c1)} {f(c2)} {f(p)}" for _, c1, c2, p in segs]
    return " ".join(d) + "Z"


def pick_route(cells, rnd, n_points):
    """Weighted pick of active cells, arranged into a left->right->left loop."""
    active = [c for c in cells if c["count"] > 0]
    pool = active if len(active) >= n_points else cells
    weights = [1 + c["count"] for c in pool]
    chosen = []
    while len(chosen) < n_points:
        c = rnd.choices(pool, weights=weights)[0]
        if c not in chosen:
            chosen.append(c)
    chosen.sort(key=lambda c: (c["w"], c["d"]))
    forward, back = chosen[0::2], chosen[1::2][::-1]
    return forward + back


# ---------------------------------------------------------------- koi art
def koi_defs(i, variety, rnd):
    base, patches, fin = variety
    body = ("M11,0 C11,-3.8 6.5,-5.4 0.5,-5 C-4.5,-4.6 -7.5,-2.2 -9,0 "
            "C-7.5,2.2 -4.5,4.6 0.5,5 C6.5,5.4 11,3.8 11,0Z")
    spots = []
    for _ in range(rnd.randint(2, 4)):
        spots.append(
            f'<ellipse cx="{rnd.uniform(-6, 8):.1f}" cy="{rnd.uniform(-3, 3):.1f}" '
            f'rx="{rnd.uniform(2.2, 4.5):.1f}" ry="{rnd.uniform(1.8, 3.5):.1f}" '
            f'fill="{rnd.choice(patches)}"/>')
    return f'''
    <clipPath id="koiclip{i}"><path d="{body}"/></clipPath>
    <g id="koi{i}">
      <g>
        <path d="M-8,0 C-11,-1.5 -14,-5 -17,-5.5 C-15.5,-2 -15.5,2 -17,5.5 C-14,5 -11,1.5 -8,0Z"
              fill="{fin}" opacity="0.9"/>
        <animateTransform attributeName="transform" type="rotate"
              values="-18 -8 0;18 -8 0;-18 -8 0" dur="{rnd.uniform(0.7, 1.1):.2f}s"
              repeatCount="indefinite"/>
      </g>
      <ellipse cx="3" cy="-5.6" rx="3" ry="1.4" fill="{fin}" opacity="0.85" transform="rotate(-30 3 -5.6)"/>
      <ellipse cx="3" cy="5.6" rx="3" ry="1.4" fill="{fin}" opacity="0.85" transform="rotate(30 3 5.6)"/>
      <path d="{body}" fill="{base}"/>
      <g clip-path="url(#koiclip{i})">{"".join(spots)}</g>
      <circle cx="8.3" cy="-2.3" r="0.8" fill="#1a1a1a"/>
      <circle cx="8.3" cy="2.3" r="0.8" fill="#1a1a1a"/>
    </g>'''


# ---------------------------------------------------------------- render
def render(cells, total, theme_name, seed):
    t = THEMES[theme_name]
    rnd = random.Random(seed)
    weeks = max(c["w"] for c in cells) + 1
    width = MARGIN * 2 + weeks * STEP - GAP
    height = MARGIN * 2 + 7 * STEP - GAP + 14

    n_koi = min(5, 2 + total // 400)
    variety_order = rnd.sample(VARIETIES, len(VARIETIES))

    defs, koi_layer, ripples = [], [], []
    for i in range(n_koi):
        route = pick_route(cells, rnd, rnd.randint(7, 10))
        pts = []
        for c in route:
            x, y = cell_center(c)
            pts.append((x + rnd.uniform(-3, 3), y + rnd.uniform(-3, 3)))
        segs = catmull_rom_closed(pts)
        lengths = [bezier_len(s) for s in segs]
        total_len = sum(lengths)
        dur = total_len / rnd.uniform(22, 34)          # px per second
        path_d = segs_to_path(segs)

        defs.append(koi_defs(i, variety_order[i % len(variety_order)], rnd))
        defs.append(f'<path id="route{i}" d="{path_d}"/>')

        begin = f'-{rnd.uniform(0, dur):.2f}s'   # spread koi around their loops
        motion = (f'<animateMotion dur="{dur:.2f}s" begin="{begin}" repeatCount="indefinite" '
                  f'rotate="auto"><mpath href="#route{i}"/></animateMotion>')
        # shadow under the fish, then the fish
        koi_layer.append(
            f'<g opacity="0.22" filter="url(#blur)"><g transform="translate(2.5,3)">'
            f'<use href="#koi{i}" transform="scale(1.3)"/></g>{motion}</g>')
        koi_layer.append(f'<g><use href="#koi{i}" transform="scale(1.3)"/>{motion}</g>')

        # ripples timed to when this koi passes each waypoint
        acc = 0.0
        for (x, y), seg_len in zip(pts, lengths):
            frac = min(max(acc / total_len, 0.003), 0.88)
            k = f"0;{frac - 0.002:.4f};{frac:.4f};{frac + 0.1:.4f};1"
            ripples.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2" fill="none" '
                f'stroke="{t["ripple"]}" stroke-width="1">'
                f'<animate attributeName="r" values="2;2;2;11;11" keyTimes="{k}" '
                f'dur="{dur:.2f}s" begin="{begin}" repeatCount="indefinite"/>'
                f'<animate attributeName="opacity" values="0;0;0.8;0;0" keyTimes="{k}" '
                f'dur="{dur:.2f}s" begin="{begin}" repeatCount="indefinite"/></circle>')
            acc += seg_len

    tiles = []
    for c in cells:
        x = MARGIN + c["w"] * STEP
        y = MARGIN + c["d"] * STEP
        tiles.append(f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" '
                     f'rx="3" fill="{t["cells"][c["level"]]}"/>')

    caption = f"{total} contributions in the last year · {n_koi} koi in the pond"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">
  <defs>
    <linearGradient id="water" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{t["water_top"]}"/>
      <stop offset="1" stop-color="{t["water_bottom"]}"/>
    </linearGradient>
    <filter id="blur" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="1.6"/>
    </filter>
    {"".join(defs)}
  </defs>
  <rect width="{width}" height="{height}" rx="10" fill="url(#water)"/>
  <g>{"".join(tiles)}</g>
  <g>{"".join(ripples)}</g>
  <g>{"".join(koi_layer)}</g>
  <text x="{MARGIN}" y="{height - 8}" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif"
        font-size="10" fill="{t["text"]}">{caption}</text>
</svg>
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("GITHUB_REPOSITORY_OWNER"))
    ap.add_argument("--out", default="dist")
    ap.add_argument("--demo", action="store_true", help="use fake data")
    args = ap.parse_args()

    if args.demo:
        cells, total = demo_calendar()
    else:
        token = os.environ.get("GITHUB_TOKEN")
        if not token or not args.user:
            raise SystemExit("Need GITHUB_TOKEN and --user (or use --demo)")
        cells, total = fetch_calendar(args.user, token)

    # New koi routes every day, stable within a day
    seed = int(dt.date.today().strftime("%Y%m%d"))
    os.makedirs(args.out, exist_ok=True)
    for name, suffix in (("light", ""), ("dark", "-dark")):
        path = os.path.join(args.out, f"koi-pond{suffix}.svg")
        with open(path, "w", encoding="utf-8") as f:
            f.write(render(cells, total, name, seed))
        print("wrote", path)


if __name__ == "__main__":
    main()
