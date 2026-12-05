#!/usr/bin/env python3
"""Undervisited Radar: trajectory-shape / sustained-acceleration forecaster.

Reads one JSON snapshot of Roblox game records and writes a ranked shortlist
of at most 10 eligible game ids (under 25,000 total visits) most likely to
pass 100,000 total visits within the following 30 days, likeliest first.

Approach (written from the competition RULES.txt only):
- Split each game's 14 daily visits into a prior week and a latest week.
  A game only counts as growing when the latest week's lower quartile and
  median stay elevated above the prior week's baseline -- a single spike
  day is not enough, and the post-spike days must hold up.
- Fit a log-linear daily growth slope over the 14 days. Growth that is
  sharply accelerating in the last week (a launch spike that fades) is
  discounted hard; steady, sustained growth is what persists.
- Staying power multiplies the growth signal: favorites share
  (favorites / visits) and average session length, both noisy proxies for
  whether players stick around.
- New launches (few non-zero days) are scored on their own track: the
  level of their last few days times the same staying-power multiplier.
- The week kind is inferred from the platform itself: the median growth
  slope of established games. In a week where the whole platform is
  sinking (median slope well below zero) nothing is expected to break out,
  so the answer is an empty list. Otherwise the list length follows how
  many strong growers the week holds (quiet / normal / viral).
- Ranking is by a conservative projection: the cleaned lower-quartile
  daily rate, grown at the fitted slope, times staying power -- never the
  raw mean and never the spike day.
"""

import json
import math
import os
import sys


def median(xs):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return 0.0
    m = n // 2
    if n % 2:
        return float(s[m])
    return (s[m - 1] + s[m]) / 2.0


def quartile(xs, q):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return 0.0
    i = (n - 1) * q
    lo = int(i)
    hi = min(lo + 1, n - 1)
    f = i - lo
    return s[lo] * (1.0 - f) + s[hi] * f


def logslope(dv):
    """Log-linear daily growth slope over the non-zero days."""
    pts = [(i, math.log(x)) for i, x in enumerate(dv) if x > 0]
    if len(pts) < 3:
        return 0.0
    n = len(pts)
    sx = sum(p[0] for p in pts)
    sy = sum(p[1] for p in pts)
    sxx = sum(p[0] * p[0] for p in pts)
    sxy = sum(p[0] * p[1] for p in pts)
    den = n * sxx - sx * sx
    if den == 0:
        return 0.0
    return (n * sxy - sx * sy) / den


def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def quality(g):
    """Staying-power multiplier from favorites share and session length."""
    visits = g.get("visits") or 0
    fav = (g.get("favorites") or 0) / visits if visits else 0.0
    sess = g.get("avg_session_min") or 0.0
    if fav < 0.03:
        ff = 0.35
    elif fav < 0.05:
        ff = 0.60
    elif fav < 0.07:
        ff = 0.90
    elif fav < 0.09:
        ff = 1.15
    elif fav < 0.11:
        ff = 1.30
    else:
        ff = 1.20
    if sess < 8:
        sf = 0.45
    elif sess < 13:
        sf = 0.75
    elif sess < 18:
        sf = 1.10
    elif sess < 25:
        sf = 1.15
    else:
        sf = 0.65
    # Geometric mean, floored: favorites share and session length are two
    # noisy readings of the same staying power, so they must not multiply
    # into a 10x penalty when both are low.
    return max(0.45, math.sqrt(ff * sf))


def score_established(g, dv):
    """Score for a game with a full two-week history.

    The prior/latest split is taken over the game's non-zero days, so a
    game released part-way through the window (zeros before its release)
    is judged on the history it actually has.
    """
    n = len(dv)
    half = n // 2
    nzvals = [x for x in dv if x > 0]
    h2 = len(nzvals) // 2
    prior = nzvals[:h2]
    late = nzvals[h2:]
    med_p = median(prior)
    med_l = median(late)
    q1_l = quartile(late, 0.25)
    if med_p <= 0 or med_l <= 0:
        return 0.0
    med_r = med_l / med_p
    q1_r = q1_l / med_p
    slope = logslope(dv)
    if slope < 0.05:
        # Flat at the snapshot: a late riser is possible but rare, so this
        # game is only filler material for a viral week's long list.
        return med_l * quality(g) * 0.12
    # Sustained-elevation gate: the latest week must stay up on its lower
    # quartile, not just on one spike day.
    if med_r < 1.3 and q1_r < 1.25:
        return 0.0
    # Spike check on the latest week itself: max day vs latest-week median.
    # A steady grower's last day sits near its latest-week median; a
    # one-day spike towers over it. Candidates at spike2 >= 3 never broke
    # out in the practice weeks, while 2.0-2.5 was the richest band.
    spike2 = max(dv) / med_l
    if spike2 < 1.5:
        shape = 0.80
    elif spike2 < 2.0:
        shape = 0.90
    elif spike2 < 2.5:
        shape = 1.30
    elif spike2 < 3.0:
        shape = 0.50
    else:
        shape = 0.02
    # Fading-spike check: a spike days ago with the last day well below
    # it means the spike is already over. Practice weeks: 0.4% of such
    # games broke out, against 7.9% when the max is recent and the last
    # day holds up. (A single last day dipping below a recent noisy max
    # is normal for a healthy grower and is NOT penalised.)
    mx = max(dv)
    last = dv[-1]
    if mx > 0 and last < 0.8 * mx:
        days_since_max = dv[::-1].index(mx)
        if days_since_max >= 2:
            shape *= 0.15
    # Sharp recent acceleration is a spike that fades, not a trend -- but
    # only when both weeks carry real data (a first week of zeros makes
    # the split meaningless, and short example series are too noisy).
    nz_first = sum(1 for x in dv[:half] if x > 0)
    nz_last = sum(1 for x in dv[half:] if x > 0)
    if n >= 14 and nz_first >= 3 and nz_last >= 3:
        slope_first = logslope(dv[:half])
        slope_last = logslope(dv[half:])
        accel = slope_last - slope_first
        if accel > 0.15:
            shape *= 0.05
        elif accel > 0.05:
            shape *= 1.20
        elif accel < -0.05:
            shape *= 0.85
    age = g.get("days_since_release") or 0
    if age < 20:
        age_f = 1.15
    elif age < 40:
        age_f = 1.00
    elif age < 80:
        age_f = 0.90
    else:
        age_f = 0.80
    # Conservative projection: latest-week median rate, grown at the fitted
    # slope, times staying power. Never the mean, never the spike.
    growth = math.exp(6.0 * clamp(slope, 0.0, 0.30))
    return med_l * growth * quality(g) * shape * age_f


def score_new(g, dv):
    """Score for a fresh launch with only a few days of history."""
    nz = [x for x in dv if x > 0]
    if not nz:
        return 0.0
    last3 = sum(dv[-3:])
    if last3 <= 0:
        return 0.0
    ratio = (nz[-1] / nz[0]) if len(nz) >= 2 and nz[0] > 0 else 1.0
    grow_f = 0.7 + 0.3 * clamp(ratio, 0.0, 2.0)
    # Within-launch trend: a launch whose last days are flat or falling
    # is fading, not breaking out -- its early level was the launch
    # itself. Compare the last two days against the first two.
    if len(nz) >= 3:
        first2 = (nz[0] + nz[1]) / 2.0
        last2 = (nz[-2] + nz[-1]) / 2.0
        trend = last2 / first2 if first2 > 0 else 1.0
        if trend >= 1.2:
            trend_f = 1.0
        elif trend >= 1.0:
            trend_f = 0.7
        elif trend >= 0.8:
            trend_f = 0.35
        else:
            trend_f = 0.12
    else:
        trend_f = 1.0
    # Launches are a lottery even at their best: most fade within days.
    # Only a launch with real staying power (high favorites share and
    # long sessions) earns a score that can rival an established grower.
    # Practice weeks: below q=20 almost no launch broke out (about 2%),
    # at q>=20 about 7-8%, at q>=30 about 17%.
    visits = g.get("visits") or 0
    fav = (g.get("favorites") or 0) / visits if visits else 0.0
    sess = g.get("avg_session_min") or 0.0
    q = fav * 100.0 + sess
    if q >= 30:
        gate = 1.0
    elif q >= 20:
        gate = 0.6
    elif q >= 15:
        gate = 0.3
    else:
        gate = 0.1
    # The 3-day launch sum runs about 3x a daily rate; 0.35 puts launches
    # on the same scale as an established grower's daily rate.
    return min(last3 * quality(g) * grow_f * trend_f * gate * 0.35, 3000.0)


# Score floors per inferred week kind (quiet / normal / viral).
BAR_QUIET = 700.0
BAR_NORMAL = 500.0
BAR_VIRAL = 300.0
# Median-slope cutoff below which the week is read as no-breakout.
EMPTY_SLOPE = -0.012


def forecast(snapshot):
    games = snapshot.get("games") or []
    eligible = [g for g in games if (g.get("visits") or 0) < 25000]

    # Week-kind inference from the established games' growth.
    slopes = []
    strong = 0
    for g in eligible:
        dv = g.get("daily_visits") or []
        if len(dv) < 6:
            continue
        nz = sum(1 for x in dv if x > 0)
        if nz < 6:
            continue
        med_p = median(dv[: len(dv) // 2])
        if med_p <= 0:
            continue
        s = logslope(dv)
        slopes.append(s)
        if s > 0.10 and median(dv[len(dv) // 2:]) > 150:
            strong += 1
    med_slope = median(slopes) if slopes else 0.0
    if med_slope < EMPTY_SLOPE:
        # Whole platform sinking: a week where nothing breaks out.
        return []
    if strong >= 24:
        cap, bar = 10, BAR_VIRAL
    elif strong >= 12:
        cap, bar = 7, BAR_NORMAL
    else:
        cap, bar = 4, BAR_QUIET

    scored = []
    for g in eligible:
        dv = g.get("daily_visits") or []
        if not dv:
            continue
        nz = sum(1 for x in dv if x > 0)
        if nz <= 5:
            # Fresh launch with only a few days of history.
            score = score_new(g, dv)
        else:
            # Full history: judged on its non-zero days.
            score = score_established(g, dv)
        if score > 0:
            scored.append((score, g["id"]))
    scored.sort(key=lambda t: -t[0])
    # The k-th pick must clear a bar that grows with k: each extra pick
    # dilutes the score (it adds to the denominator), so a later pick
    # needs a stronger score to be worth listing. In a viral week the
    # denominator is already capped at 10 ranks, so the bar grows slowly
    # there and the list is filled to 10.
    picks = []
    for k, (score, gid) in enumerate(scored):
        if len(picks) >= cap:
            break
        if score < bar * (1.0 + 0.10 * k):
            break
        picks.append(gid)
    # In a viral week the denominator is already capped at 10 ranks, so
    # filling the list costs nothing; use the best remaining candidates.
    if cap == 10 and len(picks) < 10:
        extra = [gid for score, gid in scored if score > 0 and gid not in picks]
        picks.extend(extra[: 10 - len(picks)])
    return picks


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR") or "/input"
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    if len(sys.argv) >= 3:
        in_path, out_path = sys.argv[1], sys.argv[2]
    else:
        ins = sorted(f for f in os.listdir(in_dir) if f.endswith(".in"))
        if not ins:
            sys.exit("no .in file in input dir")
        case = ins[0][:-3]
        in_path = os.path.join(in_dir, ins[0])
        out_path = os.path.join(out_dir, case + ".out")
    with open(in_path, "r", encoding="utf-8") as fh:
        snapshot = json.load(fh)
    picks = forecast(snapshot)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"ranked": picks}, fh)
        fh.write("\n")


if __name__ == "__main__":
    main()
