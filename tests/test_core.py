"""Core simulation tests: hand-computed cases plus workload sanity.

Every exact number below is derived by hand from CONTRACT.md (tick model,
flip/clog costs, aging threshold), not copied from the implementation's
output, so a regression in the model breaks a test rather than moving it.
"""

import unittest

from hourglass import (
    AGING_THRESHOLD_TICKS,
    POLICIES,
    SCENARIOS,
    Grain,
    HourglassConfig,
    generate_workload,
    simulate,
)

METRIC_KEYS = {
    "policy",
    "completed",
    "total",
    "deadline_misses",
    "miss_rate",
    "mean_latency",
    "p95_latency",
    "max_latency",
    "jain_fairness",
    "peak_flow",
    "flips",
    "clog_ticks_total",
    "makespan",
}


def grain(id, size, arrival=0, deadline=1000, tenant="tenant-0"):
    return Grain(id=id, tenant=tenant, size=size, arrival=arrival, deadline=deadline)


class ContractSurfaceTest(unittest.TestCase):
    def test_policies_exact(self):
        self.assertEqual(POLICIES, ("hourglass", "token_bucket", "edf", "fifo"))

    def test_config_defaults(self):
        config = HourglassConfig()
        self.assertEqual(
            (config.neck_width, config.sand_budget, config.flip_ticks, config.clog_ticks),
            (3, 60, 4, 2),
        )

    def test_aging_threshold_is_40(self):
        self.assertEqual(AGING_THRESHOLD_TICKS, 40)

    def test_metrics_keys_exact(self):
        metrics = simulate("hourglass", [grain(0, 1)])
        self.assertEqual(set(metrics), METRIC_KEYS)
        self.assertEqual(metrics["policy"], "hourglass")

    def test_unknown_policy_and_scenario_raise(self):
        with self.assertRaises(ValueError):
            simulate("round_robin", [grain(0, 1)])
        with self.assertRaises(ValueError):
            generate_workload("spiky")

    def test_invalid_grain_and_config_raise(self):
        with self.assertRaises(ValueError):
            grain(0, 0)
        with self.assertRaises(ValueError):
            HourglassConfig(neck_width=0)
        with self.assertRaises(ValueError):
            HourglassConfig(sand_budget=0)
        with self.assertRaises(ValueError):
            HourglassConfig(flip_ticks=-1)
        with self.assertRaises(ValueError):
            HourglassConfig(clog_ticks=-1)

    def test_duplicate_grain_ids_raise(self):
        with self.assertRaises(ValueError):
            simulate("fifo", [grain(0, 1), grain(0, 1)])


class WorkloadTest(unittest.TestCase):
    def test_scenario_counts(self):
        expected = {
            "steady": 160,
            "bursty": 160,
            "mixed_sizes": 150,
            "overload": 240,
            "deadline_tight": 160,
        }
        self.assertEqual(set(SCENARIOS), set(expected))
        for scenario, count in expected.items():
            with self.subTest(scenario=scenario):
                self.assertEqual(len(generate_workload(scenario)), count)

    def test_deterministic_per_seed(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                self.assertEqual(
                    generate_workload(scenario, seed=42),
                    generate_workload(scenario, seed=42),
                )
                self.assertEqual(
                    generate_workload(scenario), generate_workload(scenario, seed=42)
                )
                self.assertNotEqual(
                    generate_workload(scenario, seed=42),
                    generate_workload(scenario, seed=43),
                )

    def test_workload_shape(self):
        for scenario in SCENARIOS:
            grains = generate_workload(scenario)
            with self.subTest(scenario=scenario):
                self.assertEqual([g.id for g in grains], list(range(len(grains))))
                self.assertEqual(
                    [g.arrival for g in grains],
                    sorted(g.arrival for g in grains),
                )
                self.assertEqual(
                    {g.tenant for g in grains},
                    {"tenant-0", "tenant-1", "tenant-2", "tenant-3"},
                )
                for g in grains:
                    self.assertTrue(1 <= g.size <= 6)
                    self.assertGreater(g.deadline, g.arrival)
                # Tenants offer comparable mixes (stratified assignment).
                counts = {
                    tenant: sum(1 for g in grains if g.tenant == tenant)
                    for tenant in {g.tenant for g in grains}
                }
                self.assertLessEqual(max(counts.values()) - min(counts.values()), 8)

    def test_scenario_character(self):
        steady = generate_workload("steady")
        self.assertTrue(all(g.size <= 3 for g in steady))
        self.assertTrue(all(25 <= g.deadline - g.arrival <= 40 for g in steady))

        mixed = generate_workload("mixed_sizes")
        self.assertTrue(any(g.size > 3 for g in mixed))  # oversize tail clogs
        self.assertEqual(max(g.size for g in mixed), 6)

        overload = generate_workload("overload")
        self.assertEqual(max(g.arrival for g in overload), 119)  # two per tick

        tight = generate_workload("deadline_tight")
        self.assertTrue(all(4 <= g.deadline - g.arrival <= 10 for g in tight))


class HourglassPolicyTest(unittest.TestCase):
    def test_smallest_first_beats_fifo_order(self):
        grains = [grain(0, 3), grain(1, 1), grain(2, 1), grain(3, 1)]
        # Hourglass: three size-1 grains flow at tick 0, size-3 at tick 1.
        metrics = simulate("hourglass", grains)
        self.assertEqual(metrics["mean_latency"], 0.25)
        self.assertEqual(metrics["peak_flow"], 3)
        self.assertEqual(metrics["makespan"], 1)
        # FIFO: size-3 first, the small grains wait a tick.
        self.assertEqual(simulate("fifo", grains)["mean_latency"], 0.75)

    def test_deadline_breaks_size_ties(self):
        grains = [grain(0, 3, deadline=100), grain(1, 3, deadline=0)]
        # Same size: earliest deadline first, so no miss under hourglass...
        self.assertEqual(simulate("hourglass", grains)["deadline_misses"], 0)
        # ...but FIFO serves id 0 first and the urgent grain misses.
        self.assertEqual(simulate("fifo", grains)["deadline_misses"], 1)

    def test_smallest_first_can_waste_the_neck(self):
        # Documented cost: size-3 + size-1 under a neck of 3 flows only the
        # size-1 grain first; the neck-sized grain waits and misses.
        grains = [grain(0, 3, deadline=0), grain(1, 1, deadline=100)]
        metrics = simulate("hourglass", grains)
        self.assertEqual(metrics["deadline_misses"], 1)
        self.assertEqual(metrics["makespan"], 1)
        self.assertEqual(simulate("fifo", grains)["deadline_misses"], 0)


class FlipAccountingTest(unittest.TestCase):
    def test_flip_after_epoch_exhausted(self):
        config = HourglassConfig(neck_width=3, sand_budget=6, flip_ticks=4, clog_ticks=2)
        grains = [grain(i, 3) for i in range(3)]
        # Tick 0 and 1 drain the 6 sand; flip occupies ticks 2..5; third
        # grain flows at tick 6.
        metrics = simulate("hourglass", grains, config)
        self.assertEqual(metrics["flips"], 1)
        self.assertEqual(metrics["makespan"], 6)
        self.assertEqual(metrics["max_latency"], 6)
        self.assertAlmostEqual(metrics["mean_latency"], 7 / 3)

    def test_no_flip_when_work_ends_with_the_sand(self):
        config = HourglassConfig(neck_width=3, sand_budget=6, flip_ticks=4, clog_ticks=2)
        metrics = simulate("hourglass", [grain(0, 3), grain(1, 3)], config)
        self.assertEqual(metrics["flips"], 0)
        self.assertEqual(metrics["makespan"], 1)

    def test_flip_when_sand_below_smallest_waiting_grain(self):
        config = HourglassConfig(neck_width=3, sand_budget=5, flip_ticks=4, clog_ticks=2)
        grains = [grain(i, 2) for i in range(3)]
        # One size-2 per tick (neck 3): sand 5 -> 3 -> 1, then 1 < 2 flips
        # for ticks 2..5 and the last grain flows at tick 6.
        metrics = simulate("hourglass", grains, config)
        self.assertEqual(metrics["flips"], 1)
        self.assertEqual(metrics["makespan"], 6)

    def test_multiple_flips_counted(self):
        config = HourglassConfig(neck_width=3, sand_budget=3, flip_ticks=2, clog_ticks=2)
        grains = [grain(i, 3) for i in range(4)]
        # Completions at ticks 0, 3, 6, 9 with a 2-tick flip before each
        # grain after the first.
        metrics = simulate("hourglass", grains, config)
        self.assertEqual(metrics["flips"], 3)
        self.assertEqual(metrics["makespan"], 9)
        self.assertEqual(metrics["mean_latency"], 4.5)

    def test_zero_flip_ticks_still_counts_and_refills(self):
        config = HourglassConfig(neck_width=3, sand_budget=3, flip_ticks=0, clog_ticks=2)
        metrics = simulate("hourglass", [grain(0, 3), grain(1, 3)], config)
        self.assertEqual(metrics["flips"], 1)
        self.assertEqual(metrics["makespan"], 1)

    def test_flip_waits_for_waiting_work(self):
        config = HourglassConfig(neck_width=3, sand_budget=3, flip_ticks=4, clog_ticks=2)
        grains = [grain(0, 3, arrival=0), grain(1, 3, arrival=10)]
        # Sand is empty from tick 0 but nothing waits until tick 10; the
        # flip occupies ticks 10..13 and the grain flows at tick 14.
        metrics = simulate("hourglass", grains, config)
        self.assertEqual(metrics["flips"], 1)
        self.assertEqual(metrics["makespan"], 14)
        self.assertEqual(metrics["mean_latency"], 2.0)

    def test_grain_larger_than_full_budget_still_completes(self):
        # Budget 4 < grain 6: flip once, then the grain passes alone rather
        # than flipping forever.
        config = HourglassConfig(neck_width=3, sand_budget=4, flip_ticks=2, clog_ticks=2)
        grains = [grain(0, 6), grain(1, 1)]
        # Tick 0: size-1 flows (sand 3). Tick 1: 3 < 6, flip ticks 1..2.
        # Tick 3: full budget 4 < 6, oversize passes alone and clogs.
        metrics = simulate("hourglass", grains, config)
        self.assertEqual(metrics["completed"], 2)
        self.assertEqual(metrics["flips"], 1)
        self.assertEqual(metrics["clog_ticks_total"], 2)
        self.assertEqual(metrics["makespan"], 3)

    def test_budget_below_neck_sized_grain(self):
        config = HourglassConfig(neck_width=3, sand_budget=1, flip_ticks=2, clog_ticks=2)
        single = simulate("hourglass", [grain(0, 2)], config)
        self.assertEqual(single["flips"], 0)  # already full; passes alone
        self.assertEqual(single["clog_ticks_total"], 0)  # 2 <= neck, no clog
        self.assertEqual(single["peak_flow"], 2)
        pair = simulate("hourglass", [grain(0, 2), grain(1, 2)], config)
        self.assertEqual(pair["flips"], 1)
        self.assertEqual(pair["makespan"], 3)


class ClogTest(unittest.TestCase):
    def test_oversize_clogs_the_neck(self):
        grains = [grain(0, 6, deadline=10), grain(1, 1, arrival=1, deadline=11)]
        # Tick 0: oversize passes alone. Clog ticks 1..2, small grain that
        # arrived at tick 1 flows at tick 3 (latency 2).
        metrics = simulate("hourglass", grains)
        self.assertEqual(metrics["clog_ticks_total"], 2)
        self.assertEqual(metrics["peak_flow"], 6)
        self.assertEqual(metrics["makespan"], 3)
        self.assertEqual(metrics["mean_latency"], 1.0)
        # Baselines neither clog nor flip on the same workload.
        for policy in ("edf", "fifo"):
            base = simulate(policy, grains)
            self.assertEqual(base["clog_ticks_total"], 0)
            self.assertEqual(base["flips"], 0)
            self.assertEqual(base["makespan"], 1)
            self.assertEqual(base["mean_latency"], 0.0)

    def test_small_grains_flow_before_oversize(self):
        grains = [grain(0, 1), grain(1, 6)]
        metrics = simulate("hourglass", grains)
        self.assertEqual(metrics["makespan"], 1)  # small tick 0, oversize tick 1
        self.assertEqual(metrics["clog_ticks_total"], 2)
        self.assertEqual(metrics["mean_latency"], 0.5)

    def test_clog_counted_even_when_oversize_is_last(self):
        metrics = simulate("hourglass", [grain(0, 6)])
        self.assertEqual(metrics["clog_ticks_total"], 2)
        self.assertEqual(metrics["makespan"], 0)

    def test_each_oversize_grain_clogs(self):
        metrics = simulate("hourglass", [grain(0, 6), grain(1, 6)])
        # Tick 0 first, clog ticks 1..2, tick 3 second.
        self.assertEqual(metrics["clog_ticks_total"], 4)
        self.assertEqual(metrics["makespan"], 3)
        self.assertEqual(metrics["mean_latency"], 1.5)

    def test_neck_sized_grain_does_not_clog(self):
        metrics = simulate("hourglass", [grain(0, 3), grain(1, 3)])
        self.assertEqual(metrics["clog_ticks_total"], 0)

    def test_wider_neck_admits_big_grain_without_clog(self):
        config = HourglassConfig(neck_width=6)
        metrics = simulate("hourglass", [grain(0, 6), grain(1, 1)], config)
        self.assertEqual(metrics["clog_ticks_total"], 0)
        self.assertEqual(metrics["peak_flow"], 6)

    def test_clog_and_flip_do_not_overlap(self):
        config = HourglassConfig(neck_width=3, sand_budget=6, flip_ticks=3, clog_ticks=2)
        grains = [grain(0, 6, arrival=0), grain(1, 3, arrival=1)]
        # Tick 0 oversize drains the sand and clogs ticks 1..2; only then
        # does the flip run (ticks 3..5); size-3 flows at tick 6.
        metrics = simulate("hourglass", grains, config)
        self.assertEqual(metrics["clog_ticks_total"], 2)
        self.assertEqual(metrics["flips"], 1)
        self.assertEqual(metrics["makespan"], 6)
        self.assertEqual(metrics["mean_latency"], 2.5)


class AgingTest(unittest.TestCase):
    def _starvation_workload(self, big_deadline):
        # A neck-sized grain at tick 0 plus three size-1 grains every tick:
        # smallest-first fills the neck with small grains every tick, so the
        # big grain can only flow once aging promotes it.
        grains = [grain(0, 3, arrival=0, deadline=big_deadline)]
        next_id = 1
        for tick in range(42):
            for _ in range(3):
                grains.append(grain(next_id, 1, arrival=tick, deadline=1000))
                next_id += 1
        return grains

    def test_aging_promotes_after_40_ticks(self):
        config = HourglassConfig(sand_budget=10000)  # isolate aging from flips
        # Waiting 40 ticks is not > 40, so promotion happens at tick 41:
        # the big grain completes exactly at 41, the tick-41 small grains
        # slip to tick 42.
        metrics = simulate("hourglass", self._starvation_workload(41), config)
        self.assertEqual(metrics["completed"], 127)
        self.assertEqual(metrics["max_latency"], 41)
        self.assertEqual(metrics["deadline_misses"], 0)
        self.assertEqual(metrics["flips"], 0)
        self.assertAlmostEqual(metrics["mean_latency"], 44 / 127)
        # One tick earlier as deadline and it is a miss: promotion is at 41,
        # not 40.
        earlier = simulate("hourglass", self._starvation_workload(40), config)
        self.assertEqual(earlier["deadline_misses"], 1)
        self.assertEqual(earlier["max_latency"], 41)

    def test_aged_oversize_grain_promoted_and_clogs(self):
        grains = [grain(0, 6, arrival=0, deadline=1000)]
        next_id = 1
        for tick in range(42):
            for _ in range(3):
                grains.append(grain(next_id, 1, arrival=tick, deadline=1000))
                next_id += 1
        config = HourglassConfig(sand_budget=10000)
        metrics = simulate("hourglass", grains, config)
        self.assertEqual(metrics["max_latency"], 41)  # oversize flows at 41
        self.assertEqual(metrics["clog_ticks_total"], 2)
        self.assertEqual(metrics["makespan"], 44)  # last smalls after the clog

    def test_aged_grain_deferred_when_sand_too_small_but_small_fits(self):
        # Budget 125: small grains drain 123 sand by tick 41, leaving 2 --
        # too little for the aged size-3 grain, enough for size-1 grains.
        # The literal flip rule (sand < smallest waiting) governs: small
        # grains flow, then a flip, then the aged grain goes first.
        config = HourglassConfig(
            neck_width=3, sand_budget=125, flip_ticks=4, clog_ticks=2
        )
        metrics = simulate("hourglass", self._starvation_workload(1000), config)
        self.assertEqual(metrics["completed"], 127)
        self.assertEqual(metrics["flips"], 1)
        self.assertEqual(metrics["max_latency"], 46)  # big grain at tick 46
        self.assertEqual(metrics["makespan"], 47)


class BaselineTest(unittest.TestCase):
    def test_token_bucket_rate_and_burst(self):
        grains = [grain(i, 3) for i in range(3)]
        # Burst 3 serves one at tick 0; rate 2.5/tick refills to a full
        # bucket by tick 2, then tick 4.  FIFO (3/tick) finishes at tick 2.
        metrics = simulate("token_bucket", grains)
        self.assertEqual(metrics["makespan"], 4)
        self.assertEqual(metrics["mean_latency"], 2.0)
        self.assertEqual(metrics["peak_flow"], 3)
        self.assertEqual(simulate("fifo", grains)["makespan"], 2)

    def test_token_bucket_fractional_accrual(self):
        grains = [grain(i, 1) for i in range(8)]
        # Tick 0: 3 flow (bucket empty). Tick 1: 2.5 tokens, 2 flow.
        # Tick 2: bucket back to 3, last 3 flow.
        metrics = simulate("token_bucket", grains)
        self.assertEqual(metrics["makespan"], 2)
        self.assertEqual(metrics["mean_latency"], 1.0)

    def test_token_bucket_rate_formula_with_custom_config(self):
        # neck 2, budget 10, flip 5: rate = 2*10/(10+5*2) = 1/tick, burst 2.
        config = HourglassConfig(neck_width=2, sand_budget=10, flip_ticks=5)
        grains = [grain(i, 2) for i in range(3)]
        metrics = simulate("token_bucket", grains, config)
        self.assertEqual(metrics["makespan"], 4)  # ticks 0, 2, 4
        self.assertEqual(metrics["mean_latency"], 2.0)

    def test_token_bucket_idle_accrual_capped_at_burst(self):
        grains = [
            grain(0, 3, arrival=0),
            grain(1, 3, arrival=10),
            grain(2, 3, arrival=10),
        ]
        # Ten idle ticks cannot bank more than the burst of 3: one grain at
        # tick 10, the other waits for refill until tick 12.
        metrics = simulate("token_bucket", grains)
        self.assertEqual(metrics["makespan"], 12)
        self.assertAlmostEqual(metrics["mean_latency"], 2 / 3)

    def test_token_bucket_oversize_charged_in_full(self):
        grains = [grain(0, 6), grain(1, 3)]
        # Full bucket (3) lets the size-6 grain pass at tick 0, charged in
        # full: tokens -3, repaid at 2.5/tick, size-3 flows at tick 3.
        metrics = simulate("token_bucket", grains)
        self.assertEqual(metrics["completed"], 2)
        self.assertEqual(metrics["makespan"], 3)
        self.assertEqual(metrics["mean_latency"], 1.5)
        self.assertEqual(metrics["peak_flow"], 6)
        self.assertEqual(metrics["clog_ticks_total"], 0)

    def test_token_bucket_oversize_waits_for_full_bucket(self):
        grains = [grain(0, 3), grain(1, 6), grain(2, 1)]
        # Tick 0: size-3 drains the bucket. Tick 1: 2.5 tokens, oversize
        # head waits for a full bucket while the size-1 grain flows.
        # Tick 2: bucket full again, oversize passes.
        metrics = simulate("token_bucket", grains)
        self.assertEqual(metrics["makespan"], 2)
        self.assertEqual(metrics["mean_latency"], 1.0)

    def test_edf_avoids_miss_fifo_makes(self):
        grains = [grain(0, 3, deadline=100), grain(1, 3, deadline=0)]
        self.assertEqual(simulate("edf", grains)["deadline_misses"], 0)
        self.assertEqual(simulate("fifo", grains)["deadline_misses"], 1)

    def test_fifo_skip_to_fit_packing(self):
        grains = [grain(0, 2), grain(1, 6), grain(2, 1)]
        # Tick 0: 2 + 1 fill the neck around the oversize grain, which
        # passes alone at tick 1 (no clog for baselines).
        metrics = simulate("fifo", grains)
        self.assertEqual(metrics["makespan"], 1)
        self.assertEqual(metrics["peak_flow"], 6)
        self.assertAlmostEqual(metrics["mean_latency"], 1 / 3)


class MetricsTest(unittest.TestCase):
    def test_empty_workload(self):
        for policy in POLICIES:
            metrics = simulate(policy, [])
            self.assertEqual(metrics["completed"], 0)
            self.assertEqual(metrics["total"], 0)
            self.assertEqual(metrics["miss_rate"], 0.0)
            self.assertEqual(metrics["mean_latency"], 0.0)
            self.assertEqual(metrics["jain_fairness"], 1.0)
            self.assertEqual(metrics["makespan"], 0)
            self.assertEqual(metrics["flips"], 0)

    def test_single_grain_latency_and_makespan(self):
        metrics = simulate("fifo", [grain(0, 2, arrival=10, deadline=10)])
        self.assertEqual(metrics["mean_latency"], 0.0)
        self.assertEqual(metrics["max_latency"], 0)
        self.assertEqual(metrics["deadline_misses"], 0)  # completion == deadline
        self.assertEqual(metrics["makespan"], 0)
        self.assertEqual(metrics["peak_flow"], 2)

    def test_jain_fairness_hand_computed(self):
        grains = [
            grain(0, 3, deadline=0, tenant="tenant-a"),
            grain(1, 3, deadline=0, tenant="tenant-b"),
        ]
        # FIFO: latencies 0 and 1; per-tenant values 1 and 1/2;
        # Jain = 1.5^2 / (2 * (1 + 0.25)) = 0.9.  Second grain misses.
        metrics = simulate("fifo", grains)
        self.assertAlmostEqual(metrics["jain_fairness"], 0.9)
        self.assertEqual(metrics["deadline_misses"], 1)
        self.assertEqual(metrics["miss_rate"], 0.5)
        self.assertEqual(metrics["mean_latency"], 0.5)
        self.assertEqual(metrics["p95_latency"], 1.0)
        self.assertEqual(metrics["max_latency"], 1)
        self.assertEqual(metrics["makespan"], 1)

    def test_jain_is_one_for_equal_latency(self):
        grains = [
            grain(0, 1, tenant="tenant-a"),
            grain(1, 1, tenant="tenant-b"),
            grain(2, 1, tenant="tenant-c"),
        ]
        self.assertEqual(simulate("fifo", grains)["jain_fairness"], 1.0)

    def test_p95_nearest_rank(self):
        grains = [grain(i, 3) for i in range(20)]
        # FIFO latencies are 0..19; nearest-rank p95 is the 19th smallest.
        metrics = simulate("fifo", grains)
        self.assertEqual(metrics["mean_latency"], 9.5)
        self.assertEqual(metrics["p95_latency"], 18.0)
        self.assertEqual(metrics["max_latency"], 19)
        self.assertEqual(metrics["makespan"], 19)


class AllPoliciesAllScenariosTest(unittest.TestCase):
    def test_every_policy_completes_every_grain(self):
        for scenario in SCENARIOS:
            for seed in range(42, 47):
                grains = generate_workload(scenario, seed=seed)
                for policy in POLICIES:
                    with self.subTest(scenario=scenario, seed=seed, policy=policy):
                        metrics = simulate(policy, grains)
                        self.assertEqual(metrics["completed"], metrics["total"])
                        self.assertEqual(metrics["total"], len(grains))
                        self.assertTrue(0.0 <= metrics["miss_rate"] <= 1.0)
                        self.assertAlmostEqual(
                            metrics["miss_rate"],
                            metrics["deadline_misses"] / metrics["total"],
                        )
                        self.assertTrue(0.0 < metrics["jain_fairness"] <= 1.0)
                        self.assertLessEqual(
                            metrics["mean_latency"], metrics["max_latency"]
                        )
                        self.assertLessEqual(
                            metrics["p95_latency"], metrics["max_latency"]
                        )
                        self.assertLessEqual(metrics["peak_flow"], 6)
                        self.assertGreaterEqual(metrics["makespan"], 0)
                        if policy != "hourglass":
                            self.assertEqual(metrics["flips"], 0)
                            self.assertEqual(metrics["clog_ticks_total"], 0)

    def test_overload_terminates(self):
        grains = generate_workload("overload", seed=42)
        for policy in POLICIES:
            with self.subTest(policy=policy):
                metrics = simulate(policy, grains)
                self.assertEqual(metrics["completed"], 240)
                self.assertLess(metrics["makespan"], 1000)
        hourglass = simulate("hourglass", grains)
        self.assertGreater(hourglass["flips"], 0)
        self.assertGreater(hourglass["clog_ticks_total"], 0)

    def test_simulate_deterministic_and_does_not_mutate_input(self):
        grains = generate_workload("bursty", seed=7)
        shuffled = list(reversed(grains))
        snapshot = list(shuffled)
        first = simulate("hourglass", shuffled)
        second = simulate("hourglass", shuffled)
        self.assertEqual(first, second)
        self.assertEqual(shuffled, snapshot)
        # Input order does not change the result.
        self.assertEqual(first, simulate("hourglass", grains))

    def test_metrics_bit_identical_under_input_reordering(self):
        # Regression: Jain fairness float summation once depended on tenant
        # first-appearance order, so reversed input differed by 1 ulp on
        # Python 3.10 (naive sum) while passing on 3.12.  Exact equality,
        # every scenario and policy.
        for scenario in SCENARIOS:
            grains = generate_workload(scenario, seed=42)
            for policy in POLICIES:
                with self.subTest(scenario=scenario, policy=policy):
                    self.assertEqual(
                        simulate(policy, grains),
                        simulate(policy, list(reversed(grains))),
                    )


if __name__ == "__main__":
    unittest.main()
