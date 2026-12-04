// Undervisited Radar — rank the Roblox games under 25,000 visits most likely
// to pass 100,000 visits within 30 days.
//
// Method: a logistic breakout model fitted (ridge logistic regression) on the
// kit's 12 public practice snapshots. For each eligible game it scores the
// chance its next-30-days visits reach 100,000 - visits, from:
//   - level: log of the mean daily visits over the last 3 days
//   - sustained growth: log-linear slope of the last up-to-7 nonzero daily
//     counts (spike-adjusted: the biggest day is replaced by the median),
//     discounted when the slope rests on only a few nonzero days (a new
//     launch's 2-day slope is noisy), clipped to [-0.05, 0.25]; slopes above
//     0.25/day are a burst that fades, so they are penalised hard
//   - staying power: favorites/visits share and average session length
//   - age: old games (90+ days) essentially never break out
//   - the week's platform drift (total and established-games daily visits):
//     viral weeks drift up, no-breakout weeks drift down
// The shortlist length is chosen by maximising the expected checker score:
// in a viral week the list runs to 10, in a quiet week it stays short, and
// when the week looks like a no-breakout week (platform drifting down) the
// answer is the empty list, which is the only way to score on such a week.
import { readdirSync, readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { join, basename } from 'node:path';

// [const, log(last3), slope, log(last3)*slope, launch, launch*slope,
//  slope>0.25, favorites share, session/20, log(age), age>=90,
//  nonzero/14, total drift*10, established drift*10]
const W = [
  -5.641186, 0.406589, 0.200872, 2.390664, -0.387097, 0.122253, -3.979165,
  0.906535, 0.920407, -0.624418, -1.749811, 0.111676, 1.279817, 1.396204,
];

function median(xs: number[]): number {
  const s = [...xs].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

// Least-squares slope of log(v+1) against 0..n-1.
function logSlope(vs: number[]): number {
  const n = vs.length;
  if (n < 2) return 0;
  let sx = 0, sy = 0, sxx = 0, sxy = 0;
  for (let i = 0; i < n; i++) {
    const y = Math.log(vs[i] + 1);
    sx += i; sy += y; sxx += i * i; sxy += i * y;
  }
  const den = n * sxx - sx * sx;
  return den === 0 ? 0 : (n * sxy - sx * sy) / den;
}

// Slope of the trailing nonzero days, with the single biggest day replaced
// by the median so a one-day spike cannot fake sustained growth.
function sustainedSlope(daily: number[]): number {
  const nz = daily.filter((v) => v > 0);
  const tail = nz.slice(-7);
  if (tail.length < 2) return 0;
  const adj = [...tail];
  let mi = 0;
  for (let i = 1; i < adj.length; i++) if (adj[i] > adj[mi]) mi = i;
  adj[mi] = median(tail);
  return logSlope(adj);
}

// Relative least-squares drift of a per-day totals series (slope / mean).
function drift(totals: number[]): number {
  const n = totals.length;
  if (n < 2) return 0;
  const mean = totals.reduce((a, b) => a + b, 0) / n;
  const mx = (n - 1) / 2;
  let num = 0, den = 0;
  for (let i = 0; i < n; i++) {
    num += (i - mx) * (totals[i] - mean);
    den += (i - mx) * (i - mx);
  }
  return den === 0 ? 0 : num / den / (mean || 1);
}

function sigmoid(z: number): number {
  return 1 / (1 + Math.exp(-Math.max(-30, Math.min(30, z))));
}

interface Game {
  id: string;
  visits: number;
  favorites: number;
  avg_session_min: number;
  days_since_release: number;
  daily_visits: number[];
}

function rank(snapshot: { games: Game[] }): string[] {
  const games = snapshot.games ?? [];
  if (games.length === 0) return [];
  const n = Math.min(...games.map((g) => g.daily_visits.length));
  const tot = new Array<number>(n).fill(0);
  const est = new Array<number>(n).fill(0);
  for (const g of games) {
    for (let i = 0; i < n; i++) {
      tot[i] += g.daily_visits[i];
      if (g.visits >= 25000) est[i] += g.daily_visits[i];
    }
  }
  const td = drift(tot);
  const ed = drift(est);

  // A week where nothing breaks out shows as the whole platform drifting
  // down; in that case no pick can score, so answer empty.
  if (ed < -0.005 && td < 0.01) return [];

  const scored: { p: number; id: string }[] = [];
  for (const g of games) {
    if (!(g.visits < 25000)) continue;
    const d = g.daily_visits;
    const nz = d.filter((v) => v > 0).length;
    const tail3 = d.slice(-3);
    const last3 = tail3.reduce((a, b) => a + b, 0) / tail3.length;
    const l3 = Math.log(last3 + 1);
    const s2 = sustainedSlope(d);
    const se = s2 * Math.min(1, nz / 7);
    const s2c = Math.min(0.25, Math.max(-0.05, se));
    const launch = nz <= 4 ? 1 : 0;
    const need = 100000 - g.visits;
    const x = [
      1, l3, s2c, l3 * s2c, launch, launch * s2c, s2 > 0.25 ? 1 : 0,
      g.favorites / Math.max(1, g.visits), g.avg_session_min / 20,
      Math.log(Math.max(1, g.days_since_release)),
      g.days_since_release >= 90 ? 1 : 0, nz / 14, td * 10, ed * 10,
    ];
    let z = 0;
    for (let i = 0; i < W.length; i++) z += W[i] * x[i];
    scored.push({ p: sigmoid(z), id: String(g.id) });
  }
  scored.sort((a, b) => b.p - a.p || (a.id < b.id ? -1 : 1));

  // Choose the list length that maximises the expected checker score:
  // w[i] = 1/log2(i+2); the denominator runs over max(k, expected breakouts).
  const w = Array.from({ length: 10 }, (_, i) => 1 / Math.log2(i + 2));
  const m = Math.min(scored.reduce((a, s) => a + s.p, 0), 10);
  let pNone = 1;
  for (const s of scored) pNone *= 1 - s.p;
  let bestK = 0, bestEv = pNone;
  const denLen = Math.round(m);
  const maxK = Math.min(10, scored.length);
  for (let k = 1; k <= maxK; k++) {
    let num = 0, den = 0;
    for (let i = 0; i < k; i++) num += w[i] * scored[i].p;
    for (let i = 0; i < Math.max(k, denLen); i++) den += w[i];
    const ev = den > 0 ? num / den : 0;
    if (ev > bestEv) { bestEv = ev; bestK = k; }
  }
  return scored.slice(0, bestK).map((s) => s.id);
}

function main(): void {
  const arg = process.argv[2];
  let inPath: string;
  let outPath: string;
  if (arg && existsSync(arg) && arg.endsWith('.in')) {
    inPath = arg;
    outPath = process.argv[3] ?? join(process.env.OUTPUT_DIR ?? '/output', basename(arg).replace(/\.in$/, '.out'));
  } else {
    const inDir = process.env.MAKEFUN_INPUT_DIR ?? process.env.INPUT_DIR ?? '/input';
    const id = arg && !arg.startsWith('-') ? arg : null;
    const files = existsSync(inDir) ? readdirSync(inDir).sort() : [];
    const name = id ? `${id}.in` : files.find((f) => f.endsWith('.in')) ?? files[0];
    if (!name) throw new Error(`no input file in ${inDir}`);
    inPath = join(inDir, name);
    const outDir = process.env.MAKEFUN_OUTPUT_DIR ?? process.env.OUTPUT_DIR ?? '/output';
    outPath = join(outDir, basename(name).replace(/\.in$/, '.out'));
  }
  const snapshot = JSON.parse(readFileSync(inPath, 'utf8'));
  const ranked = rank(snapshot);
  const dir = outPath.slice(0, outPath.lastIndexOf('/'));
  if (dir) mkdirSync(dir, { recursive: true });
  writeFileSync(outPath, JSON.stringify({ ranked }) + '\n');
}

main();
