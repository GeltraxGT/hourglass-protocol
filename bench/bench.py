#!/usr/bin/env python3
"""Hourglass Protocol benchmark.

Runs all scenarios x policies x seeds 42..46 against the real simulation
core (hourglass.core) and writes bench/results.json.

If the core is absent this script refuses (exit 2) and writes nothing:
results are never fabricated. Exit codes: 0 ok, 2 refusal/usage, 1 error.
Stdlib only, Python 3.10+.
"""

import argparse
import json
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCENARIOS = ("steady", "bursty", "mixed_sizes", "overload", "deadline_tight")
SEEDS = tuple(range(42, 47))  # 42..46, fixed by CONTRACT.md / SPEC.md s9

METRIC_KEYS = (
    "completed", "total", "deadline_misses", "miss_rate", "mean_latency",
    "p95_latency", "max_latency", "jain_fairness", "peak_flow", "flips",
    "clog_ticks_total", "makespan",
)


def load_core():
    """Return the hourglass.core module, or None if it is absent."""
    try:
        from hourglass import core
    except ImportError:
        return None
    for name in ("Grain", "HourglassConfig", "generate_workload",
                 "simulate", "POLICIES"):
        if not hasattr(core, name):
            return None
    return core


def run_benchmark(core):
    """Run the full matrix; return the results dict (no file I/O)."""
    runs = []
    for scenario in SCENARIOS:
        for seed in SEEDS:
            grains = core.generate_workload(scenario, seed=seed)
            for policy in core.POLICIES:
                metrics = core.simulate(policy, list(grains))
                run = {"scenario": scenario, "seed": seed, "policy": policy}
                for key in METRIC_KEYS:
                    if key in metrics:
                        run[key] = metrics[key]
                runs.append(run)
    summary = {}
    for scenario in SCENARIOS:
        summary[scenario] = {}
        for policy in core.POLICIES:
            rows = [r for r in runs
                    if r["scenario"] == scenario and r["policy"] == policy]
            agg = {"seeds": [r["seed"] for r in rows], "runs": len(rows)}
            for key in METRIC_KEYS:
                vals = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
                if vals:
                    agg[key + "_mean"] = statistics.fmean(vals)
            summary[scenario][policy] = agg
    config = core.HourglassConfig()
    return {
        "simulation": True,
        "note": "In-silico simulation results from hourglass.core; "
                "not measurements of a real system. See SPEC.md.",
        "config": {
            "neck_width": config.neck_width,
            "sand_budget": config.sand_budget,
            "flip_ticks": config.flip_ticks,
            "clog_ticks": config.clog_ticks,
        },
        "scenarios": list(SCENARIOS),
        "policies": list(core.POLICIES),
        "seeds": list(SEEDS),
        "runs": runs,
        "summary": summary,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="bench.py",
        description="Run all scenarios x policies x seeds 42..46 against "
                    "hourglass.core and write results JSON. Refuses "
                    "(exit 2) if the core is absent; never fabricates.")
    parser.add_argument("--out", default=str(ROOT / "bench" / "results.json"),
                        help="output path (default: bench/results.json)")
    args = parser.parse_args(argv)

    core = load_core()
    if core is None:
        print("error: hourglass.core is absent; refusing to benchmark. "
              "No results written (results are never fabricated).",
              file=sys.stderr)
        return 2
    try:
        results = run_benchmark(core)
        out = pathlib.Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    except Exception as exc:  # noqa: BLE001 - CLI boundary, report as exit 1
        print(f"error: benchmark failed: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {args.out}: {len(results['runs'])} runs "
          f"({len(SCENARIOS)} scenarios x {len(results['policies'])} policies "
          f"x {len(SEEDS)} seeds)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
