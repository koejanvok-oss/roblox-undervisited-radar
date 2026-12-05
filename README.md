# Undervisited Radar — Roblox Breakout Forecaster

[![make.fun bounty](https://img.shields.io/badge/make.fun-bounty-7c3aed)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Entry for the make.fun bounty
[Undervisited Radar: Rank the Next Roblox Breakout](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4):
an offline program that reads one JSON snapshot of Roblox game records and
writes a ranked shortlist of at most 10 game ids (only games under 25,000
total visits) most likely to pass 100,000 total visits within the following
30 days, likeliest first.

## How it works

A trajectory-shape / sustained-acceleration forecaster, written from the
competition rules only:

- **Sustained elevation, not spikes.** Each game's 14 daily visits are
  split into a prior week and a latest week (over its non-zero days, so a
  game released mid-window is judged on the history it has). A game only
  counts as growing when the latest week's lower quartile and median stay
  elevated above the prior week's baseline. A one-day spike is checked
  against the latest-week median itself, and a spike days ago with the
  last day well below it is treated as already over.
- **Steady growth beats accelerating growth.** A log-linear daily growth
  slope is fitted over the 14 days; sharp recent acceleration is the
  signature of a launch spike that fades, so it is discounted hard.
- **Staying power multiplies the signal.** Favorites share
  (favorites / visits) and average session length, combined as a floored
  geometric mean so two noisy readings of the same quality can't multiply
  into an extreme penalty.
- **Fresh launches get their own track.** A launch is scored on its
  recent level times staying power, gated by quality, with a within-launch
  trend check that discounts flat or falling launches.
- **The week kind is inferred from the platform.** The median growth slope
  of established games tells a no-breakout week (whole platform sinking)
  from a quiet, normal or viral one. A sinking week answers with an empty
  list; otherwise the list length and score bar follow how many strong
  growers the week holds, with a bar that grows with each extra pick so a
  long tail of mediocre picks can't dilute the score.

## Running it

```sh
python3 main.py
```

The program reads the snapshot from `$MAKEFUN_INPUT_DIR/<id>.in`
(`MAKEFUN_INPUT_DIR` defaults to `/input`) and writes
`{"ranked": [...]}` to `$MAKEFUN_OUTPUT_DIR/<id>.out`
(`MAKEFUN_OUTPUT_DIR` defaults to `/output`). It is deterministic and
runs in about 50 ms per snapshot.

## Dev grade

100/100 on the 13 public examples (ex1 plus 12 practice snapshots),
verified with the kit's own checker and `grade-local --driver process`.
