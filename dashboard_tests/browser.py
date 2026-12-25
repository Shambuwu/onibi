"""Actual file:// browser smoke against the generated dashboard; no web server."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class DashboardBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        path = Path(cls.tmp.name)
        cls.html = path / "dashboard.html"
        subprocess.run([sys.executable, str(ROOT / "dashboard.py"), "--output", str(cls.html)], check=True)
        shutil.copytree(ROOT / "mascot", path / "mascot")
        cls.p = sync_playwright().start()
        options = {}
        if os.environ.get("CHROMIUM_PATH"):
            options["executable_path"] = os.environ["CHROMIUM_PATH"]
        cls.browser = cls.p.chromium.launch(**options)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.p.stop()
        cls.tmp.cleanup()

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width":1100, "height":760}, reduced_motion="reduce")
        self.errors = []
        self.requests = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("request", lambda r: self.requests.append(r.url))
        self.page.goto(self.html.as_uri())

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.assertFalse(any(url.startswith(("http:", "https:")) for url in self.requests))
        self.page.close()

    def assert_pose(self, name):
        frame = self.page.locator("#mascot").content_frame
        frame.locator(f'html[data-state="{name}"]').wait_for()
        self.assertEqual(frame.locator("#character").evaluate("(el) => getComputedStyle(el).animationName"), "none")

    def test_navigation_and_mascot(self):
        p = self.page
        self.assertTrue(p.locator("#planner").is_visible())
        self.assertEqual(p.locator("#candidate-tier").inner_text(), "3 / 3")
        self.assertEqual(p.locator("#multi-swaps").inner_text(),"2 proposed changes")
        self.assertEqual(p.locator("#multi-status").inner_text(),"All example goals reached (estimate)")
        self.assertEqual(p.locator("#swap-count").inner_text(), "1")
        self.assert_pose("happy")
        p.get_by_role("button", name="Attributes").click()
        self.assertTrue(p.locator("#character").is_visible())
        self.assertFalse(p.locator("#planner").is_visible())
        self.assertIn("4 points short", p.locator("#character").inner_text())
        self.assertIn("Unknown", p.locator("#character").inner_text())
        self.assert_pose("alert")
        p.get_by_role("button", name="Gear check").click()
        self.assertEqual(p.locator("#agility").inner_text(), "B")
        self.assertEqual(p.locator("#weight-ratio").inner_text(), "70%")
        self.assert_pose("thinking")
        p.get_by_role("button", name="Loadout").click()
        self.assertIn("At least 2.5 over budget", p.locator("#budget-onmyo").inner_text())
        self.assertIn("≥7 / 15", p.locator("#budget-guardian-primary").inner_text())
        self.assert_pose("alert")
        p.get_by_role("button", name="Blacksmith").click()
        self.assertIn("Affordable", p.locator("#temper-example-a").inner_text())
        self.assertIn("short 500", p.locator("#temper-example-b").inner_text())
        self.assertIn("Eligibility unknown", p.locator("#temper-example-c").inner_text())
        self.assert_pose("thinking")
        p.get_by_role("button", name="Roadmap").click()
        self.assertIn("Verify access to Dream of the Nioh", p.locator("#next-stage").inner_text())
        p.locator("#road-depths summary").click()
        self.assertIn("Depths 30", p.locator("#road-depths").inner_text())
        self.assert_pose("idle")
        p.get_by_role("button", name="Skills").click()
        self.assertEqual(p.locator("#skill-route").inner_text(),"Declared route found")
        self.assertIn("3 points",p.locator("#skill-spent").inner_text())
        self.assertIn("Assigned unlearned",p.locator("#skill-commands").inner_text())
        self.assert_pose("thinking")
        p.get_by_role("button", name="Soul Match").click()
        self.assertEqual(p.locator("#soul-level").inner_text(),"12 → 15")
        self.assertIn("short 300",p.locator("#soul-costs").inner_text())
        self.assertIn("Removed text",p.locator("#soul-effects").inner_text())
        self.assertIn("Declared result matches",p.locator("#soul-inheritance").inner_text())
        self.assertIn("Example donor effect",p.locator("#soul-inheritance").inner_text())
        self.assert_pose("alert")
        p.get_by_role("button", name="Forge", exact=True).click()
        self.assertEqual(p.locator("#forge-single").inner_text(),"Affordable")
        self.assertEqual(p.locator("#forge-batch").inner_text(),"Insufficient")
        self.assertIn("Short 200",p.locator("#forge-costs").inner_text())
        self.assert_pose("alert")
        p.get_by_role("button", name="Remodel").click()
        self.assertEqual(p.locator("#remodel-attack").inner_text(),"100 → 108")
        self.assertEqual(p.locator("#remodel-defense").inner_text(),"100 → 120")
        self.assertIn("2 points short",p.locator("#remodel-req").inner_text())
        self.assert_pose("thinking")
        p.get_by_role("button", name="Set planner").click()
        self.assert_pose("happy")
        self.assertIn("DEMO ONLY", p.locator(".status").inner_text())

    def test_responsive_no_overflow(self):
        for width in (320,390,768,1100):
            self.page.set_viewport_size({"width":width,"height":760})
            for label in ("Set planner", "Attributes", "Gear check", "Loadout", "Blacksmith", "Roadmap", "Skills", "Soul Match", "Forge", "Remodel"):
                self.page.get_by_role("button", name=label).click()
                self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                                f"{width}px {label}")
                self.assertTrue(self.page.locator("#mascot").is_visible())
                self.assertTrue(self.page.locator(".status").is_visible())


if __name__ == "__main__":
    unittest.main()
