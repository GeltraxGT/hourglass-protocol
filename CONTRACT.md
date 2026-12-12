# Hourglass Protocol — binding contract

Time budgets as sand. Tasks are grains; the neck width is concurrency/flow;
flipping resets the sand budget at a cost; oversize grains clog the neck;
small grains are prioritised because they fit. Simulation only, labelled as such.

## Model (Slice A implements exactly this)
Discrete ticks. A `Grain` has: `id:int, tenant:str, size:int (1..6 work units),
arrival:int, deadline:int`.
`HourglassConfig`: `neck_width=3` (max work units flowing per tick),
`sand_budget=60` (work units per epoch before a flip is required),
`flip_ticks=4` (ticks with no flow while flipping), `clog_ticks=2`.
Hourglass policy: while sand remains, each tick select waiting grains
smallest-first (ties: earliest deadline, then id), total selected size <=
neck_width, except a single grain larger than the neck may pass alone and
causes `clog_ticks` of no flow afterwards. Selected grains complete that tick
(one tick transit), consuming sand equal to their size. When sand < smallest
waiting grain (or sand == 0) and work remains, flip: `flip_ticks` idle, sand
refills to budget, flip counted. Aging: a grain waiting > 40 ticks is promoted
ahead of small grains (starvation bound) — document and test it.
Baselines on identical workload: `token_bucket` (FIFO, rate = neck_width *
sand_budget/(sand_budget+flip_ticks*neck_width) units/tick, burst = neck_width),
`edf` (earliest-deadline-first, neck_width units/tick, no budget/flip),
`fifo` (neck_width units/tick, no budget/flip).
Metrics dict from `simulate(policy, grains, config=None) -> dict`:
policy, completed, total, deadline_misses, miss_rate, mean_latency,
p95_latency, max_latency, jain_fairness (per-tenant mean latency, 1/(1+lat)),
peak_flow (max units completing in one tick), flips, clog_ticks_total,
makespan. Latency = completion_tick - arrival. Miss = completion > deadline.
`generate_workload(scenario, seed=42) -> list[Grain]`, scenarios:
steady, bursty, mixed_sizes, overload, deadline_tight. Deterministic per seed,
4 tenants, deadlines = arrival + slack depending on scenario.
`POLICIES = ("hourglass", "token_bucket", "edf", "fifo")`.
Files: `hourglass/__init__.py`, `hourglass/core.py`, `tests/test_core.py`
(unittest, stdlib only, Python 3.10+).

## Slice B — SPEC + bench + CLI
`SPEC.md` RFC-style (explicitly not IETF): sand/neck/flip/clog model, aging,
fairness, abuse (grain splitting to look small, tenant flooding, flip forcing),
measurement rules, honest limits. `bench/bench.py` runs all scenarios x policies
x seeds 42..46 against the real core, writes `bench/results.json`; if core is
absent it must refuse (exit 2), never fabricate. `bin/hourglass` CLI:
`demo|bench|sim [--scenario X] [--policy Y]`, exit 0 ok / 2 usage-or-refusal /
1 error. Tests `tests/test_bench_cli.py` must pass without core present
(skip/refusal paths) and with it.

## Slice C — demo
`web/index.html` + `web/hourglass.js` (+ inline CSS ok), root `index.html`
redirect to `web/`. Self-contained, zero external resources. Animated hourglass:
sand falling, grains queueing, flip when empty, clog on oversize grain, policy
toggle (hourglass vs EDF vs token bucket counters), status in words, honest
"in-browser simulation" label, loading state, keyboard + reduced-motion support.
Tests `tests/test_demo.py`: files exist, no external URLs, label present.

## Integration (coordinator)
Merge PRs only after green CI (3.10 + 3.12). Run real benchmark, commit
results.json, screenshots/GIF via headless Chromium + ffmpeg, full README with
honest losses, exec-bit fix if API push drops it, fresh-clone verification,
Pages 200. No backdating, no credentials, Geltrax69 untouched.
