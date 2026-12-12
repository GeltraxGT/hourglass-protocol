# Hourglass Protocol

```
Hourglass Protocol Working Note                 Category: Experimental
                                               (simulation study)

        Time Budgets as Sand: Grain Scheduling Through a Neck
```

## Status of This Document

This is an RFC-style working note written for a simulation study. It is
**explicitly not an IETF document**: it has no RFC number, was not reviewed
by any IETF working group, and defines no Internet standard, wire format, or
interoperability requirement. The RFC-like layout (numbered sections,
requirement keywords, Security Considerations, IANA Considerations) is used
only because it forces the model, its abuse cases, and its limits to be
stated plainly. Nothing here should be cited as an IETF specification.

The key words "MUST", "MUST NOT", "SHOULD", and "MAY" in this document are
to be interpreted as requirements on *this simulation and its measurement*
for the results to mean what they claim — not as requirements on any real
system.

## Abstract

The Hourglass Protocol models a time budget as sand in an hourglass. Tasks
are grains; the neck width is the maximum work that may flow per tick; the
sand budget is the work allowed per epoch; flipping the hourglass refills
the budget at the cost of idle ticks; a grain too large for the neck may
pass alone but clogs the neck afterwards; small grains are prioritised
because they fit. An aging rule bounds starvation of large grains.

This document specifies the model exactly as simulated, defines the
baseline policies it is compared against, names the abuse cases the model
invites (grain splitting, tenant flooding, flip forcing), fixes measurement
rules so comparisons are not cherry-picked, and states honest limits. It is
a simulation only, labelled as such wherever results are shown.

## 1. Introduction

Rate limiters and schedulers usually describe budgets in abstract units:
tokens, credits, quotas. The hourglass metaphor makes three costs physical
and therefore hard to forget:

1. Flow is bounded by the neck, not by goodwill.
2. Refilling a budget is not free: flipping takes ticks with no flow.
3. Oversize work does not merely cost more; it clogs the passage for
   everyone behind it.

The question the simulation asks is narrow: on identical workloads, does a
smallest-first policy with an epoch budget, flip cost, clog cost, and aging
beat or lose to a token bucket, earliest-deadline-first (EDF), and FIFO —
on deadline misses, latency, fairness across tenants, and peak flow? The
answer is expected to be mixed, and losses MUST be reported alongside wins
(Section 9).

## 2. Terminology

- **Grain**: one unit of scheduled work (a task). A grain has `id`,
  `tenant`, `size` (1..6 work units), `arrival` tick, and `deadline` tick.
- **Neck**: the constriction grains pass through. **Neck width** is the
  maximum total size of grains completing in one tick.
- **Sand**: the epoch budget, counted in work units. Completing a grain
  consumes sand equal to its size.
- **Epoch**: the interval between flips, during which at most `sand_budget`
  work units may complete.
- **Flip**: turning the hourglass over. A flip refills sand to the full
  budget and costs `flip_ticks` ticks with no flow.
- **Clog**: the no-flow interval after an oversize grain (size greater than
  neck width) passes alone. A clog costs `clog_ticks` ticks.
- **Tenant**: the owner of a grain. Fairness is measured per tenant
  (Section 7). Tenants are labels in the simulation, not authenticated
  identities — see Section 8.
- **Tick**: one discrete time step. Grains selected in a tick complete in
  that tick (one tick transit); there is no partial progress.
- **Latency**: `completion_tick - arrival`. A **deadline miss** is
  `completion_tick > deadline`.

## 3. Model Parameters

Default configuration (`HourglassConfig`):

| Parameter     | Default | Meaning                                            |
|---------------|---------|----------------------------------------------------|
| `neck_width`  | 3       | Max work units completing per tick                 |
| `sand_budget` | 60      | Work units per epoch before a flip is required     |
| `flip_ticks`  | 4       | Ticks with no flow while flipping                  |
| `clog_ticks`  | 2       | Ticks with no flow after an oversize grain passes  |

Grain sizes range 1..6, so sizes 4..6 are oversize relative to the default
neck width of 3 and always clog. A benchmark run MUST state the
configuration it used; results from different configurations MUST NOT be
mixed in one comparison.

Derived quantity: the hourglass's long-run maximum throughput is
`sand_budget / (sand_budget / neck_width + flip_ticks)` work units per tick
— with defaults, 60 / (20 + 4) = 2.5 units/tick, i.e. the flip tax is
about 17% of peak flow. Any baseline claiming to be "rate-matched" MUST be
matched to this derived rate, not to the neck width (Section 6).

## 4. Scheduling Algorithm (Hourglass Policy)

Time advances in discrete ticks. At each tick, in order:

1. Grains whose `arrival` equals the current tick join the waiting set.
2. If the hourglass is flipping or clogged, no grains are selected; the
   remaining flip/clog ticks decrement.
3. Otherwise, if work is waiting but remaining sand is less than the
   smallest waiting grain (or sand is zero), a flip begins: `flip_ticks`
   idle ticks, sand refills to `sand_budget`, the flip is counted. A flip
   MUST NOT be charged when no work remains.
4. Otherwise, select waiting grains smallest-first; ties break by earliest
   deadline, then by smallest `id`. Selection is greedy: grains are added
   in that order while the total selected size stays `<= neck_width` and
   `<=` remaining sand. Exception: a single grain larger than the neck MAY
   pass alone; doing so triggers `clog_ticks` of no flow afterwards.
5. Selected grains complete that tick, consuming sand equal to their size.

### 4.1 Aging (Starvation Bound)

Pure smallest-first starves large grains under a steady stream of small
ones. Therefore: a grain that has waited more than 40 ticks is **promoted**
ahead of small grains. Promoted grains are selected before non-promoted
grains (among themselves, presumably longest-waiting or earliest-deadline
first — the implementation MUST document its tie-break and test it).

Aging is a bound, not a guarantee of meeting deadlines: under overload, a
promoted grain can still miss its deadline, and promotion of many grains at
once re-creates FIFO-like behaviour for that tick. The 40-tick threshold is
a modelling choice, not a derived constant; sensitivity to it is a limit of
this study (Section 10).

### 4.2 What the Policy Optimises, and What It Does Not

Smallest-first tends to complete many grains early (good mean latency, good
completion count) at the expense of large grains (bad tail latency for size
4..6, mitigated only by aging) and at the expense of deadline order (a
small grain with a loose deadline can pass a large grain with a tight one).
The flip tax caps sustained throughput below neck width. The clog rule
makes oversize grains expensive to everyone, which is intentional: it is a
price signal against submitting work that does not fit the neck.

## 5. Workloads

`generate_workload(scenario, seed=42)` MUST be deterministic per seed: the
same scenario and seed always produce the same grains, so every policy sees
a bit-identical workload. There are 4 tenants. Deadlines are
`arrival + slack`, with slack depending on the scenario. Scenarios:

| Scenario         | Intent                                                        |
|------------------|---------------------------------------------------------------|
| `steady`         | Even arrivals; the control case                               |
| `bursty`         | Arrival spikes; tests queue absorption and peak flow          |
| `mixed_sizes`    | Wide size spread; tests smallest-first and clog behaviour     |
| `overload`       | Offered load above sustainable rate; everyone should degrade  |
| `deadline_tight` | Small slack; tests miss rate under pressure                   |

A scenario name MUST NOT be reused for a different workload shape without
renaming; benchmark results are only comparable across runs that share
scenario definitions.

## 6. Baseline Policies

All baselines run on the identical workload (same grains, same seed):

- **`token_bucket`**: FIFO order, rate-matched to the hourglass's derived
  long-run rate, `neck_width * sand_budget / (sand_budget + flip_ticks *
  neck_width)` units/tick (2.5 with defaults), burst capacity `neck_width`.
  This is the fair fight: same average budget, no smallest-first, no clog.
- **`edf`**: earliest-deadline-first, `neck_width` units/tick, no budget
  and no flip. EDF is *not* rate-matched — it may use the full neck every
  tick — so it is an upper-bound reference for deadline performance, not a
  peer. Reports MUST say so when EDF wins.
- **`fifo`**: arrival order, `neck_width` units/tick, no budget and no
  flip. The naive reference; also not rate-matched.

Comparing the hourglass only against rate-unmatched baselines, or only
against the token bucket, would each tell half the story. All three MUST be
reported.

## 7. Metrics and Fairness

`simulate(policy, grains, config=None)` returns a metrics dict:

| Metric             | Definition                                              |
|--------------------|---------------------------------------------------------|
| `policy`           | Policy name                                             |
| `completed`        | Grains completed                                        |
| `total`            | Grains in workload                                      |
| `deadline_misses`  | Completions with `completion_tick > deadline`           |
| `miss_rate`        | `deadline_misses / total`                               |
| `mean_latency`     | Mean of `completion_tick - arrival`                     |
| `p95_latency`      | 95th-percentile latency                                 |
| `max_latency`      | Maximum latency (starvation witness)                    |
| `jain_fairness`    | Jain index over per-tenant mean latency, `1 / (1 + lat)` per tenant (see below) |
| `peak_flow`        | Max work units completing in one tick                   |
| `flips`            | Number of flips (hourglass only; 0 for baselines)       |
| `clog_ticks_total` | Total clog ticks incurred                               |
| `makespan`         | Tick at which the last grain completes                  |

**Fairness.** Jain's fairness index is computed over per-tenant values
`x_t = 1 / (1 + mean_latency_t)`, so lower latency maps to a higher value
and the index lies in (0, 1], with 1 meaning all tenants experienced equal
mean latency. Caveats that MUST accompany any fairness claim: (a) equal
mean latency is not equal service — a tenant submitting only tiny grains
will look "favoured" under smallest-first even with no tenant-aware logic;
(b) the index says nothing about within-tenant tail latency; (c) with 4
tenants the index is coarse. Fairness here is a diagnostic, not a proof of
equitable treatment.

## 8. Abuse Cases

The model creates incentives. A specification that does not name them is
advertising, not engineering.

### 8.1 Grain Splitting (Looking Small)

Smallest-first rewards small grains, so a tenant can split one size-6 job
into six size-1 grains and jump the queue — also dodging the clog that the
honest size-6 grain would have caused. Total sand consumed is unchanged,
but ordering advantage is real and the clog price signal is evaded.

Mitigations a real system would need (none are in this simulation, and
results MUST NOT be read as if they were): per-grain fixed overhead charged
in sand, so splitting costs extra; minimum grain accounting per tenant per
epoch; or size attestation by the executor rather than the submitter. If
splitting is free and unobserved, smallest-first degenerates into
whoever-splits-most-first.

### 8.2 Tenant Flooding

Nothing in the policy reserves capacity per tenant. A tenant flooding the
queue with size-1 grains can occupy the neck tick after tick; other
tenants' grains wait, and only aging (>40 ticks) eventually promotes them.
Jain fairness will show the damage after the fact; it does not prevent it.

Mitigations a real system would need: per-tenant sand sub-budgets (each
tenant gets its own small hourglass), per-tenant neck share, or admission
control. Note the tension: per-tenant budgets reintroduce the question of
what a "tenant" is, and invite Sybil tenants (one actor, many labels)
unless identity is authenticated and costly.

### 8.3 Flip Forcing

Flips are triggered by sand exhaustion while work waits. A tenant who can
time submissions can force flips at moments that hurt others: e.g. drain
the last sand with small grains just before a victim's burst arrives, so
the victim's grains eat the 4-tick flip; or keep a trickle of work waiting
so the hourglass flips repeatedly instead of idling with sand remaining.
Conversely, a tenant could *delay* a needed flip by withholding work.

The flip tax is the model's core cost, so flip timing is an attack surface.
Mitigations: charge flip cost to the tenants whose grains consumed the
epoch's sand (accounting, not scheduling); flip only on a schedule rather
than on demand; or make flip cost proportional to sand actually consumed.
This simulation implements none of these; measured flip counts assume
non-adversarial arrivals.

### 8.4 Other Dishonest Inputs

- **Deadline lying**: EDF and the hourglass tie-break trust deadlines. A
  tenant claiming `deadline = arrival` gains priority under EDF. Real
  systems must derive or cap deadlines.
- **Size lying**: if size is self-reported and under-reported, neck and
  sand accounting are fiction. Size MUST be measured by the executor in any
  real deployment.
- **Arrival gaming**: submitting early to start the aging clock, then
  "arriving" in effect later, turns the starvation bound into a priority
  coupon.

## 9. Measurement Rules

To keep the benchmark honest:

1. **Identical workloads.** Every policy in a comparison MUST run on the
   same generated grains (same scenario, same seed). Regenerating per
   policy is forbidden.
2. **Fixed seed set.** The benchmark runs seeds 42..46 for every scenario
   and policy. Seeds MUST NOT be added or dropped after seeing results;
   changing the seed set requires re-running everything and saying so.
3. **Full matrix.** All scenarios × all policies × all seeds are run and
   written to `bench/results.json`. Publishing a subset (e.g. only
   scenarios where the hourglass wins) is cherry-picking.
4. **No fabricated results.** If the simulation core is absent, the
   benchmark MUST refuse (exit 2) and MUST NOT write results. A results
   file that did not come from running the real core is worse than none.
5. **Report losses.** Where the hourglass loses — expected candidates:
   deadline misses vs EDF, throughput vs rate-unmatched baselines, tail
   latency for large grains — the report MUST state the loss with numbers,
   not omit the metric.
6. **State the configuration.** Neck width, sand budget, flip and clog
   ticks, and the aging threshold accompany every published number.
7. **Determinism.** Given the same code and seeds, re-running the benchmark
   MUST reproduce the same results file (modulo timestamps, which SHOULD
   be omitted or clearly separated from measured values).
8. **Simulation label.** Every chart, table, and demo derived from this
   model MUST be labelled as a simulation. No number here is a measurement
   of a real system.

## 10. Honest Limits

- **Discrete ticks, one-tick transit.** Real work has durations, partial
  progress, preemption, and failure. Here a grain either completes in the
  tick it is selected or waits whole. Latency numbers are in ticks of an
  invented clock.
- **No service-time variance.** Size is the only cost; two size-3 grains are
  identical. Real tasks of equal nominal size vary widely.
- **Arrival processes are invented.** The five scenarios are plausible
  shapes, not traces from a real system. Conclusions are conditional on
  those shapes.
- **Aging threshold is arbitrary.** 40 ticks was chosen, not derived.
  Different thresholds move tail latency and mean latency in opposite
  directions; this study does not sweep it.
- **Baselines are simple.** The token bucket is FIFO-only (a
  smallest-first token bucket would erase much of the hourglass's edge and
  is a fairer ablation than any baseline here). EDF and FIFO are not
  rate-matched, by design, and must be read as references.
- **No adversary in the benchmark.** Section 8's abuses are analysed, not
  simulated. Under splitting or flooding, hourglass results would degrade
  in ways these numbers do not show.
- **Fairness metric is narrow.** See Section 7 caveats.
- **Small scale.** 4 tenants, grain sizes 1..6, neck width 3. Nothing here
  licenses claims about large-scale scheduling.
- **The metaphor is not evidence.** That sand, necks, and flips are
  intuitive says nothing about whether the policy is good. Only the
  measured matrix speaks, and only about this model.

## 11. Security Considerations

This document defines a simulation, not a protocol on a wire; there is no
parser, no network surface, and no credential handling to attack. The
security-relevant content is Section 8: if this scheduling model were ever
adapted to a real multi-tenant system, grain splitting, tenant flooding,
flip forcing, deadline lying, and size lying MUST be addressed first, with
authenticated tenant identity and executor-measured sizes as prerequisites.
Deploying smallest-first scheduling with self-reported sizes and free
splitting would be an invitation to game it.

## 12. IANA Considerations

None. This document requests no registry, code point, port, or media type,
consistent with it not being an IETF document (see Status).

## 13. References

- Jain, R., Chiu, D., Hawe, W., "A Quantitative Measure of Fairness and
  Discrimination for Resource Allocation in Shared Computer Systems",
  DEC-TR-301, 1984. (Fairness index, Section 7.)
- Liu, C. L., Layland, J. W., "Scheduling Algorithms for Multiprogramming
  in a Hard-Real-Time Environment", JACM 20(1), 1973. (EDF baseline.)
- Turner, J. S., "New Directions in Communications", IEEE Communications
  Magazine 24(10), 1986. (Token bucket / leaky bucket lineage.)
- `CONTRACT.md` in this repository: the binding implementation contract
  this note describes. Where this note and the contract disagree, the
  contract wins and this note is wrong.
