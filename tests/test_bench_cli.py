"""Slice B tests: SPEC, bench refusal/matrix, CLI exit codes.

Must pass without hourglass.core present (refusal/skip paths) and with it.
Stdlib only.
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLI = ROOT / "bin" / "hourglass"
BENCH = ROOT / "bench" / "bench.py"
RESULTS = ROOT / "bench" / "results.json"
SCENARIOS = ("steady", "bursty", "mixed_sizes", "overload", "deadline_tight")


def core_present():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        from hourglass import core
    except ImportError:
        return False
    return all(hasattr(core, n) for n in
               ("Grain", "HourglassConfig", "generate_workload",
                "simulate", "POLICIES"))


CORE = core_present()


def run(*args):
    return subprocess.run([sys.executable, *map(str, args)],
                          capture_output=True, text=True, cwd=ROOT)


class SpecTest(unittest.TestCase):
    def test_spec_exists_and_is_not_ietf(self):
        text = (ROOT / "SPEC.md").read_text()
        self.assertIn("not an IETF", text)
        self.assertIn("simulation", text.lower())

    def test_spec_covers_model_aging_fairness_abuse_limits(self):
        text = (ROOT / "SPEC.md").read_text().lower()
        for needle in ("sand", "neck", "flip", "clog", "aging",
                       "fairness", "jain", "grain splitting",
                       "tenant flooding", "flip forcing",
                       "measurement", "honest limits", "token_bucket",
                       "edf", "fifo"):
            self.assertIn(needle, text, needle)


class CliUsageTest(unittest.TestCase):
    def test_cli_exists_with_shebang(self):
        self.assertTrue(CLI.is_file())
        self.assertTrue(CLI.read_text().startswith("#!/usr/bin/env python3"))

    def test_no_args_is_usage_exit_2(self):
        self.assertEqual(run(CLI).returncode, 2)

    def test_help_exit_0(self):
        proc = run(CLI, "--help")
        self.assertEqual(proc.returncode, 0)
        for cmd in ("demo", "bench", "sim"):
            self.assertIn(cmd, proc.stdout)

    def test_unknown_command_exit_2(self):
        self.assertEqual(run(CLI, "frobnicate").returncode, 2)

    def test_unknown_scenario_exit_2(self):
        self.assertEqual(
            run(CLI, "sim", "--scenario", "nope").returncode, 2)

    def test_unknown_policy_exit_2(self):
        self.assertEqual(
            run(CLI, "sim", "--policy", "nope").returncode, 2)


@unittest.skipIf(CORE, "core present: refusal paths not applicable")
class RefusalWithoutCoreTest(unittest.TestCase):
    def test_sim_refuses_exit_2(self):
        proc = run(CLI, "sim", "--scenario", "steady",
                   "--policy", "hourglass")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("absent", proc.stderr)

    def test_demo_refuses_exit_2(self):
        self.assertEqual(run(CLI, "demo").returncode, 2)

    def test_bench_refuses_and_writes_nothing(self):
        before = RESULTS.read_bytes() if RESULTS.exists() else None
        proc = run(BENCH)
        self.assertEqual(proc.returncode, 2)
        after = RESULTS.read_bytes() if RESULTS.exists() else None
        self.assertEqual(before, after,
                         "bench must not create/overwrite results.json "
                         "when core is absent")

    def test_cli_bench_refuses_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "results.json"
            proc = run(CLI, "bench", "--out", out)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(out.exists())


@unittest.skipUnless(CORE, "core absent: matrix paths skipped")
class WithCoreTest(unittest.TestCase):
    def test_sim_exit_0_json_metrics(self):
        proc = run(CLI, "sim", "--scenario", "steady",
                   "--policy", "hourglass")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        metrics = json.loads(proc.stdout[proc.stdout.index("{"):])
        self.assertEqual(metrics["policy"], "hourglass")
        self.assertEqual(metrics["completed"], metrics["total"])

    def test_demo_exit_0_all_policies(self):
        proc = run(CLI, "demo", "--scenario", "bursty")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for policy in ("hourglass", "token_bucket", "edf", "fifo"):
            self.assertIn(policy, proc.stdout)

    def test_bench_full_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "results.json"
            proc = run(BENCH, "--out", out)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(out.read_text())
        self.assertTrue(data["simulation"])
        self.assertEqual(data["seeds"], [42, 43, 44, 45, 46])
        self.assertEqual(sorted(data["scenarios"]), sorted(SCENARIOS))
        self.assertEqual(len(data["runs"]),
                         len(SCENARIOS) * len(data["policies"]) * 5)
        combos = {(r["scenario"], r["policy"], r["seed"])
                  for r in data["runs"]}
        self.assertEqual(len(combos), len(data["runs"]))
        for scenario in SCENARIOS:
            for policy in data["policies"]:
                self.assertIn(policy, data["summary"][scenario])


if __name__ == "__main__":
    unittest.main()
