import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEMO_FILES = [ROOT / "index.html", ROOT / "web" / "index.html", ROOT / "web" / "hourglass.js"]
# Built by concatenation so this test file itself carries no external URL.
EXTERNAL_MARKERS = ["http" + "://", "https" + "://", "/" + "/cdn", 'src="' + "/" + "/", 'href="' + "/" + "/"]


class DemoTest(unittest.TestCase):
    def test_demo_files_exist(self):
        for path in DEMO_FILES:
            self.assertTrue(path.is_file(), f"missing {path.relative_to(ROOT)}")

    def test_no_external_resources(self):
        for path in DEMO_FILES:
            text = path.read_text(encoding="utf-8")
            for marker in EXTERNAL_MARKERS:
                self.assertNotIn(marker, text, f"{marker!r} found in {path.relative_to(ROOT)}")

    def test_simulation_label_present(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("in-browser simulation", html.lower())

    def test_root_redirects_to_web(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("web/", html)

    def test_policy_toggle_and_counters_present(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for policy in ("hourglass", "edf", "token_bucket"):
            self.assertIn(f'data-policy="{policy}"', html)
        for counter in ("c-completed", "c-misses", "c-flips"):
            self.assertIn(counter, html)

    def test_loading_and_reduced_motion_support(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "web" / "hourglass.js").read_text(encoding="utf-8")
        self.assertIn("Loading simulation", html)
        self.assertIn("prefers-reduced-motion", js)


if __name__ == "__main__":
    unittest.main()
