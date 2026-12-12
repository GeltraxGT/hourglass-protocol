"""Hourglass Protocol core simulation.

This is a *simulation only*: a discrete-tick model of time budgets as sand.
Tasks are grains, the neck width is how many work units may flow per tick,
flipping refills the sand budget at the cost of idle ticks, and a grain larger
than the neck clogs it.  Nothing here moves real work; it exists so the
policies can be compared honestly on identical workloads.

Model (binding contract, CONTRACT.md)
---------------------------------------
* A :class:`Grain` is ``id, tenant, size (1..6 work units), arrival,
  deadline``; times are integer ticks.
* :class:`HourglassConfig` defaults: ``neck_width=3`` (max work units flowing
  per tick), ``sand_budget=60`` (work units per epoch before a flip is
  required), ``flip_ticks=4`` (ticks with no flow while flipping),
  ``clog_ticks=2``.
* Hourglass policy: while sand remains, each tick selects waiting grains
  smallest-first (ties: earliest deadline, then id) whose total size is at
  most ``neck_width`` (and at most the sand remaining).  Selected grains
  complete that tick (one tick transit), consuming sand equal to their size.
  A single grain larger than the neck may pass alone and causes
  ``clog_ticks`` of no flow afterwards.  When the sand remaining is less than
  the smallest waiting grain (or zero) and work remains, the glass flips:
  ``flip_ticks`` idle, sand refills to the budget, the flip is counted.
  Aging: a grain waiting more than :data:`AGING_THRESHOLD_TICKS` (40) ticks
  is promoted ahead of small grains (starvation bound); among aged grains the
  longest-waiting goes first.
* Baselines on the identical workload: ``token_bucket`` (FIFO order, rate =
  ``neck_width * sand_budget / (sand_budget + flip_ticks * neck_width)``
  units/tick -- the hourglass's long-run rate -- burst = ``neck_width``),
  ``edf`` (earliest-deadline-first, ``neck_width`` units/tick, no
  budget/flip), ``fifo`` (arrival order, ``neck_width`` units/tick, no
  budget/flip).

Interpretation choices where the contract leaves a corner open (all tested):

* Packing is priority-ordered *skip-to-fit*: grains are considered in policy
  priority order and a grain that does not fit the tick's remaining capacity
  is deferred, but a smaller later grain may still fill the tick.  The one
  exception is an oversize grain (``size > neck_width``): it only ever passes
  alone in its tick.
* Smallest-first packing can waste the neck: waiting grains of size 3 and 1
  under a neck of 3 flow only the size-1 grain that tick (the size-3 grain
  no longer fits the remaining capacity), so neck-sized grains can starve
  behind a stream of small arrivals until aging promotes them.  This is a
  real cost of the policy, visible in the benchmark, not smoothed away.
* An aged grain that cannot pass this tick because the remaining sand is
  smaller than it (but some smaller grain fits the sand) is deferred for that
  tick rather than forcing an early flip; the literal flip rule (sand <
  smallest waiting grain) still governs, and the aged grain is first in line
  as soon as a flip refills the sand.  The starvation bound therefore holds
  up to at most one flip.
* A grain larger than a *full* sand budget (only possible with a custom
  config whose budget is below the grain size) passes alone once the glass is
  full, driving the sand negative; the next waiting work then triggers a
  flip.  This keeps every workload terminating instead of flipping forever.
  The same full-bucket exception lets an oversize grain pass a token bucket
  whose burst is smaller than the grain, charged in full (tokens go
  negative and are repaid by later accrual).
* ``clog_ticks_total`` counts clog ticks *incurred* by oversize passes
  (``clog_ticks`` per oversize grain), even if the oversize grain is the last
  one; clog and flip idle periods never overlap (clog is served first).
  Baselines never clog and never flip.
* The token bucket starts full (``burst`` tokens) and accrues fractionally
  (exact rational arithmetic, no float drift), capped at the burst; idle
  ticks waiting for arrivals still accrue up to the cap.
* Latency is ``completion_tick - arrival`` (a grain served in its arrival
  tick has latency 0).  A deadline miss is ``completion_tick > deadline``.
  ``makespan`` is ``last_completion_tick - first_arrival_tick`` (0 for an
  empty or single-instant workload).  ``p95_latency`` is the nearest-rank
  95th percentile.  ``jain_fairness`` applies Jain's index to per-tenant
  values ``1 / (1 + mean_latency)`` over the tenants present (1.0 when there
  is nothing to compare).

Stdlib only, Python 3.10+.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from fractions import Fraction

__all__ = [
    "AGING_THRESHOLD_TICKS",
    "POLICIES",
    "SCENARIOS",
    "Grain",
    "HourglassConfig",
    "generate_workload",
    "simulate",
]

#: A grain waiting strictly more than this many ticks is promoted ahead of
#: small grains under the hourglass policy (starvation bound).
AGING_THRESHOLD_TICKS = 40

POLICIES = ("hourglass", "token_bucket", "edf", "fifo")

SCENARIOS = ("steady", "bursty", "mixed_sizes", "overload", "deadline_tight")

_TENANTS = ("tenant-0", "tenant-1", "tenant-2", "tenant-3")


@dataclass(frozen=True)
class Grain:
    """One task: ``size`` work units arriving at ``arrival`` tick."""

    id: int
    tenant: str
    size: int
    arrival: int
    deadline: int

    def __post_init__(self) -> None:
        if not isinstance(self.id, int) or isinstance(self.id, bool):
            raise ValueError(f"grain id must be an int, got {self.id!r}")
        if not isinstance(self.tenant, str) or not self.tenant:
            raise ValueError(f"grain tenant must be a non-empty str, got {self.tenant!r}")
        if not isinstance(self.size, int) or isinstance(self.size, bool) or self.size < 1:
            raise ValueError(f"grain size must be a positive int, got {self.size!r}")
        for name in ("arrival", "deadline"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"grain {name} must be an int tick, got {value!r}")


@dataclass(frozen=True)
class HourglassConfig:
    """Neck, sand budget, and the costs of flipping and clogging."""

    neck_width: int = 3
    sand_budget: int = 60
    flip_ticks: int = 4
    clog_ticks: int = 2

    def __post_init__(self) -> None:
        for name in ("neck_width", "sand_budget", "flip_ticks", "clog_ticks"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"config {name} must be an int, got {value!r}")
        if self.neck_width < 1:
            raise ValueError("neck_width must be >= 1")
        if self.sand_budget < 1:
            raise ValueError("sand_budget must be >= 1")
        if self.flip_ticks < 0:
            raise ValueError("flip_ticks must be >= 0")
        if self.clog_ticks < 0:
            raise ValueError("clog_ticks must be >= 0")


def generate_workload(scenario: str, seed: int = 42) -> list[Grain]:
    """Deterministic workload for ``scenario`` (same seed -> same grains).

    Four tenants, sizes in 1..6, ``deadline = arrival + slack`` with slack
    per scenario.  Tenants are assigned round-robin within each size class,
    so every tenant offers a comparable size mix and the fairness metric
    reflects the policy rather than sampling luck:

    =============== ====== ============================ ============ ==========
    scenario        grains arrivals                     sizes        slack
    =============== ====== ============================ ============ ==========
    steady          160    one per tick                 1..3         25..40
    bursty          160    bursts of 20 every 25 ticks  1..4         30..45
    mixed_sizes     150    one per tick                 1..6*        35..50
    overload        240    two per tick                 1..4         30..50
    deadline_tight  160    four per three ticks         1..3         4..10
    =============== ====== ============================ ============ ==========

    *mixed_sizes is weighted toward small grains with a tail of oversize
    (4..6) grains that clog the default neck; bursty/overload sizes are
    weighted so size 4 is the minority.  Offered load: steady sits below the
    hourglass's long-run rate (2.5 units/tick at defaults) yet still exposes
    flip and smallest-first starvation costs, bursty queues hard inside each
    burst, mixed_sizes isolates the clog, deadline_tight stresses EDF's home
    ground, and overload offers well over the service rate, so queues -- and
    the aging rule -- actually engage.
    """
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; expected one of {SCENARIOS}")
    rng = random.Random(f"hourglass:{scenario}:{seed}")

    # (arrival, size, slack) specs; tenant/id assigned after sorting by arrival.
    specs: list[tuple[int, int, int]] = []
    if scenario == "steady":
        for i in range(160):
            specs.append((i, rng.choice((1, 1, 2, 2, 3)), rng.randint(25, 40)))
    elif scenario == "bursty":
        for burst in range(8):
            for _ in range(20):
                arrival = burst * 25 + rng.randint(0, 2)
                specs.append(
                    (arrival, rng.choice((1, 1, 2, 2, 3, 3, 4)), rng.randint(30, 45))
                )
    elif scenario == "mixed_sizes":
        sizes = (1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 4, 5, 6)
        for i in range(150):
            specs.append((i, rng.choice(sizes), rng.randint(35, 50)))
    elif scenario == "overload":
        for i in range(240):
            specs.append(
                (i // 2, rng.choice((1, 1, 2, 2, 3, 3, 4)), rng.randint(30, 50))
            )
    else:  # deadline_tight
        for i in range(160):
            specs.append(
                ((i * 3) // 4, rng.choice((1, 1, 1, 2, 2, 3)), rng.randint(4, 10))
            )

    specs.sort(key=lambda spec: spec[0])
    per_size_count: dict[int, int] = {}
    grains = []
    for i, (arrival, size, slack) in enumerate(specs):
        seen = per_size_count.get(size, 0)
        per_size_count[size] = seen + 1
        grains.append(
            Grain(
                id=i,
                tenant=_TENANTS[(seen + size) % len(_TENANTS)],
                size=size,
                arrival=arrival,
                deadline=arrival + slack,
            )
        )
    return grains


def _priority(policy: str, waiting: list[Grain], tick: int) -> list[Grain]:
    """Waiting grains in the policy's service-priority order."""
    if policy == "hourglass":
        def key(grain: Grain) -> tuple:
            if tick - grain.arrival > AGING_THRESHOLD_TICKS:
                # Aged: ahead of every small grain, longest-waiting first.
                return (0, grain.arrival, grain.deadline, grain.id)
            return (1, grain.size, grain.deadline, grain.id)

        return sorted(waiting, key=key)
    if policy == "edf":
        return sorted(waiting, key=lambda g: (g.deadline, g.arrival, g.id))
    # fifo and token_bucket share arrival order.
    return sorted(waiting, key=lambda g: (g.arrival, g.id))


def _select_hourglass(
    ordered: list[Grain], config: HourglassConfig, sand: int
) -> list[Grain]:
    """Greedy skip-to-fit packing under neck and remaining sand."""
    capacity = min(config.neck_width, sand)
    selected: list[Grain] = []
    remaining = capacity
    for grain in ordered:
        if selected:
            if grain.size <= remaining:
                selected.append(grain)
                remaining -= grain.size
            continue
        if grain.size <= capacity:
            selected.append(grain)
            remaining -= grain.size
        elif grain.size > config.neck_width and grain.size <= sand:
            return [grain]  # oversize: passes alone, clogs afterwards
        elif sand >= config.sand_budget and grain.size > sand:
            # Larger than a full budget: pass alone rather than flip forever.
            return [grain]
        # Otherwise deferred this tick (e.g. aged grain larger than the
        # remaining sand while a smaller grain still fits it).
    return selected


def _select_capacity(
    ordered: list[Grain], capacity: int, *, allow_oversize_head: bool = False
) -> list[Grain]:
    """Greedy skip-to-fit packing under a plain per-tick capacity.

    Used by edf/fifo (capacity = neck_width) and token_bucket (capacity =
    whole tokens available).  With ``allow_oversize_head`` (edf/fifo), a head
    grain bigger than the capacity passes alone so no workload can deadlock
    on it; later oversize grains wait for a tick of their own.  The token
    bucket never allows it here -- its oversize exception requires a full
    bucket and is handled by the caller.
    """
    selected: list[Grain] = []
    remaining = capacity
    for index, grain in enumerate(ordered):
        if selected:
            if grain.size <= remaining:
                selected.append(grain)
                remaining -= grain.size
            continue
        if grain.size <= capacity:
            selected.append(grain)
            remaining -= grain.size
        elif allow_oversize_head and index == 0:
            return [grain]
    return selected


def simulate(
    policy: str, grains: list[Grain], config: HourglassConfig | None = None
) -> dict:
    """Run ``policy`` over ``grains`` and return the metrics dict.

    Keys: ``policy, completed, total, deadline_misses, miss_rate,
    mean_latency, p95_latency, max_latency, jain_fairness, peak_flow, flips,
    clog_ticks_total, makespan``.  The input list and grains are not mutated.
    Every grain completes under every policy (oversize exceptions above), so
    ``completed == total`` for any valid input, including overload.
    """
    if policy not in POLICIES:
        raise ValueError(f"unknown policy {policy!r}; expected one of {POLICIES}")
    if config is None:
        config = HourglassConfig()
    grains = list(grains)
    ids = [grain.id for grain in grains]
    if len(set(ids)) != len(ids):
        raise ValueError("grain ids must be unique")

    total = len(grains)
    if total == 0:
        return {
            "policy": policy,
            "completed": 0,
            "total": 0,
            "deadline_misses": 0,
            "miss_rate": 0.0,
            "mean_latency": 0.0,
            "p95_latency": 0.0,
            "max_latency": 0,
            "jain_fairness": 1.0,
            "peak_flow": 0,
            "flips": 0,
            "clog_ticks_total": 0,
            "makespan": 0,
        }

    pending = sorted(grains, key=lambda g: (g.arrival, g.id))
    first_arrival = pending[0].arrival
    tick = first_arrival
    ready_tick = tick  # earliest tick flow may resume (clog/flip)
    sand = config.sand_budget
    # Token bucket: exact rational rate equal to the hourglass long-run rate.
    rate = Fraction(
        config.neck_width * config.sand_budget,
        config.sand_budget + config.flip_ticks * config.neck_width,
    )
    burst = config.neck_width
    tokens = Fraction(burst)  # starts full

    completion: dict[int, int] = {}
    flips = 0
    clog_ticks_total = 0
    peak_flow = 0

    def advance_to(target: int) -> None:
        """Move time forward, accruing token-bucket tokens (capped)."""
        nonlocal tick, tokens
        if target > tick:
            if policy == "token_bucket":
                tokens = min(Fraction(burst), tokens + rate * (target - tick))
            tick = target

    while len(completion) < total:
        waiting = [
            grain
            for grain in pending
            if grain.id not in completion and grain.arrival <= tick
        ]
        if not waiting:
            next_arrival = min(
                grain.arrival for grain in pending if grain.id not in completion
            )
            advance_to(max(next_arrival, ready_tick))
            continue
        if tick < ready_tick:
            advance_to(ready_tick)
            continue

        ordered = _priority(policy, waiting, tick)

        if policy == "hourglass":
            smallest = min(grain.size for grain in waiting)
            if sand < smallest and sand < config.sand_budget:
                # Flip: idle flip_ticks, refill, count it.  (If the glass is
                # already full and still smaller than the grain, flipping
                # again would loop forever; _select_hourglass passes that
                # grain alone instead.)
                flips += 1
                advance_to(tick + config.flip_ticks)
                sand = config.sand_budget
                continue
            batch = _select_hourglass(ordered, config, sand)
        elif policy == "token_bucket":
            capacity = int(tokens) if tokens >= 1 else 0
            head = ordered[0]
            if head.size > burst and tokens >= burst:
                batch = [head]  # full-bucket oversize exception, charged in full
            elif head.size > burst:
                # Oversize head must wait for a full bucket; smaller grains
                # behind it may still fill this tick (skip-to-fit).
                batch = _select_capacity(ordered[1:], capacity)
            else:
                batch = _select_capacity(ordered, capacity)
            if not batch:
                advance_to(tick + 1)  # accrue for a tick and retry
                continue
        else:  # edf / fifo
            batch = _select_capacity(
                ordered, config.neck_width, allow_oversize_head=True
            )

        if not batch:  # pragma: no cover - guarded by the rules above
            raise RuntimeError(f"policy {policy} selected no grain at tick {tick}")

        flow = sum(grain.size for grain in batch)
        peak_flow = max(peak_flow, flow)
        for grain in batch:
            completion[grain.id] = tick

        if policy == "hourglass":
            sand -= flow
            if any(grain.size > config.neck_width for grain in batch):
                clog_ticks_total += config.clog_ticks
                ready_tick = tick + 1 + config.clog_ticks
        elif policy == "token_bucket":
            tokens -= flow  # may go negative only via the oversize exception

        advance_to(tick + 1)

    latencies = [completion[grain.id] - grain.arrival for grain in grains]
    deadline_misses = sum(
        1 for grain in grains if completion[grain.id] > grain.deadline
    )
    ordered_latencies = sorted(latencies)
    p95_rank = math.ceil(0.95 * total)  # nearest-rank, 1-based
    p95_latency = float(ordered_latencies[p95_rank - 1])

    per_tenant: dict[str, list[int]] = {}
    for grain, latency in zip(grains, latencies):
        per_tenant.setdefault(grain.tenant, []).append(latency)
    # Sorted tenants + math.fsum: the result must be bit-identical whatever
    # order the grains were passed in and on every Python version (plain
    # sum() changed float rounding in 3.12, which broke exact comparisons
    # between 3.10 and 3.12 runs).
    fairness_values = [
        1.0 / (1.0 + sum(per_tenant[tenant]) / len(per_tenant[tenant]))
        for tenant in sorted(per_tenant)
    ]
    jain_fairness = (math.fsum(fairness_values) ** 2) / (
        len(fairness_values) * math.fsum(value * value for value in fairness_values)
    )

    return {
        "policy": policy,
        "completed": len(completion),
        "total": total,
        "deadline_misses": deadline_misses,
        "miss_rate": deadline_misses / total,
        "mean_latency": sum(latencies) / total,
        "p95_latency": p95_latency,
        "max_latency": max(latencies),
        "jain_fairness": jain_fairness,
        "peak_flow": peak_flow,
        "flips": flips,
        "clog_ticks_total": clog_ticks_total,
        "makespan": max(completion.values()) - first_arrival,
    }
