# Hourglass Protocol

Time budgets as sand. Tasks are grains, the neck width is how much work can
flow per tick, flipping resets the sand budget at a cost, oversize grains clog
the neck, and small grains go first because they fit.

Crazy slate 7. Spec, working simulation, honest benchmark — losses included.
This is a simulation with chosen constants, not a production scheduler.

**Live demo:** https://geltraxgt.github.io/hourglass-protocol/
**Spec:** [SPEC.md](SPEC.md)

![Demo](docs/screenshots/demo.png)
![Sand falling, grains queueing](docs/screenshots/flip.gif)

## The model

Discrete ticks. A grain has a tenant, a size (1–6 work units), an arrival and
a deadline. The hourglass: neck width 3 units/tick, sand budget 60 units per
epoch, flipping costs 4 idle ticks, an oversize grain (size > neck) passes
alone and clogs the neck for 2 ticks. Selection is smallest-first; a grain
waiting over 40 ticks is promoted ahead of small grains (aging), so starvation
is bounded. Baselines on identical workloads: a rate-matched token bucket
(FIFO, 2.5 units/tick average — the hourglass's own long-run rate), plus EDF
and FIFO at full neck rate with no budget or flip cost (not rate-matched, and
flagged as such).

## Benchmark (real run, `bench/results.json`, seeds 42–46, means)

Deadline miss rate / mean latency (ticks):

| scenario | hourglass | token bucket | EDF | FIFO |
|---|---:|---:|---:|---:|
| steady | 0.016 / 3.00 | **0.000 / 0.21** | 0.000 / 0.00 | 0.000 / 0.00 |
| bursty | 0.031 / 9.17 | 0.000 / 7.18 | **0.000 / 5.51** | 0.000 / 5.54 |
| mixed sizes | 0.136 / 14.40 | 0.000 / 1.76 | **0.000 / 0.00** | 0.000 / 0.00 |
| overload | 0.722 / 79.67 | 0.574 / 48.18 | 0.232 / 25.14 | **0.211 / 24.71** |
| deadline tight | 0.190 / 6.13 | 0.000 / 0.78 | **0.000 / 0.25** | 0.000 / 0.29 |

**Honest reading: the hourglass loses everywhere.** Even the rate-matched
token bucket — same average throughput, no flip, no clog, no size priority —
beats it on misses and latency in every scenario. The costs stack: flip idle
time, clog ticks (44–73 per run where oversize grains exist), and
smallest-first packing waste (a size-3 grain waits while size-1 grains flow,
until aging rescues it at 40 ticks — visible as p95 latency 20–46 in
scenarios where baselines sit at 0–17). Peak flow is no better than the
baselines either; the neck already caps everyone. Jain fairness saturates
near 1.0 for all policies, so it discriminates nothing here.

What the hourglass actually buys is legibility: a budget everyone can see
draining, a flip everyone can see coming, and a hard epoch boundary. If you
need pacing, a token bucket does it cheaper. If you need deadlines, EDF.
The sand is a communication device, not an optimisation.

## Run it

```sh
./bin/hourglass demo            # all policies, one scenario
./bin/hourglass sim --scenario overload --policy hourglass
./bin/hourglass bench           # full matrix -> bench/results.json
python3 -m unittest discover -s tests -v
```

Python 3.10+, standard library only.

## Honest limits

Simulation only: tick-quantised, synthetic workloads, hand-picked constants
(neck 3, sand 60, flip 4, clog 2, aging 40) — crossovers are
parameter-sensitive. Grain size is trusted as declared; splitting one task
into many small grains games the priority (discussed in SPEC.md, not solved).
Tenants are labels, not identities. The demo mirrors the rules in miniature
in the browser; benchmark numbers above are authoritative.

## Layout

- `hourglass/core.py` — simulation core and baselines
- `SPEC.md` — RFC-style specification (explicitly not IETF)
- `bench/bench.py` — benchmark harness, `bench/results.json` — real results
- `bin/hourglass` — CLI (`demo|bench|sim`, exit 0/2/1)
- `web/` — self-contained demo, zero external resources
- `CONTRACT.md` — the binding build contract

MIT licensed.
