from pathlib import Path
from playwright.sync_api import sync_playwright
from PIL import Image
import io
import os
import unittest

PAGE = Path(__file__).with_name("mascot.html").resolve().as_uri()

class MascotBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = sync_playwright().start()
        options = {"args": ["--disable-gpu", "--disable-webgl"]}
        if os.environ.get("CHROMIUM_PATH"):
            options["executable_path"] = os.environ["CHROMIUM_PATH"]
        cls.browser = cls.p.chromium.launch(**options)
    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.p.stop()
    def setUp(self):
        self.page = self.browser.new_page(viewport={"width":360,"height":310})
        self.errors = []
        self.requests = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("request", lambda r: self.requests.append(r.url))
        self.page.goto(PAGE)
    def tearDown(self):
        self.assertEqual(self.errors,[])
        self.assertFalse(any(u.startswith(("http:","https:")) for u in self.requests))
        self.page.close()
    def test_idle_animations_and_transparency(self):
        p = self.page
        self.assertEqual(p.evaluate("OnibiMascot.getState()"),"idle")
        self.assertEqual(p.locator("#character").evaluate("(el) => getComputedStyle(el).animationName"),"breathe")
        self.assertEqual(p.locator(".eye").first.evaluate("(el) => getComputedStyle(el).animationName"),"blink")
        p.emulate_media(reduced_motion="reduce")
        png = p.screenshot(omit_background=True,path=str(Path(__file__).with_name("preview-idle.png")))
        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.mode, "RGBA")
        self.assertEqual(image.getpixel((0,0))[3],0)
        self.assertGreater(image.getpixel((180,150))[3],245)
        self.assertEqual(p.locator("#character").evaluate("(el) => getComputedStyle(el).animationName"),"none")
    def test_state_transitions_and_timer(self):
        p = self.page
        for state,anim in [("thinking","think-wobble"),("happy","happy-hop"),("alert","alert-bob")]:
            self.assertTrue(p.evaluate("(state) => OnibiMascot.setState(state)",state))
            self.assertEqual(p.evaluate("OnibiMascot.getState()"), state)
            self.assertEqual(p.locator("#character").evaluate("(el) => getComputedStyle(el).animationName"),anim)
            self.assertEqual(p.locator("."+state).first.evaluate("(el) => getComputedStyle(el).visibility"),"visible")
            p.wait_for_timeout(175)
            p.screenshot(omit_background=True,path=str(Path(__file__).with_name("preview-"+state+".png")))
        self.assertFalse(p.evaluate("OnibiMascot.setState('fake')"))
        self.assertEqual(p.evaluate("OnibiMascot.getState()"),"alert")
        self.assertTrue(p.evaluate("OnibiMascot.setState('happy', 100)"))
        p.wait_for_function("OnibiMascot.getState() === 'idle'")
    def test_state_from_query_and_stale_timer_cancel(self):
        p=self.page
        p.goto(PAGE+"?state=thinking")
        self.assertEqual(p.evaluate("OnibiMascot.getState()"),"thinking")
        p.evaluate("OnibiMascot.setState('happy',150); OnibiMascot.setState('alert')")
        p.wait_for_timeout(220)
        self.assertEqual(p.evaluate("OnibiMascot.getState()"),"alert")
    def test_preview_controls(self):
        self.page.goto(Path(__file__).with_name("demo.html").resolve().as_uri())
        avatar = self.page.locator("#avatar")
        for state in ["thinking", "happy", "alert", "idle"]:
            self.page.get_by_role("button", name=state.title(), exact=True).click()
            self.assertEqual(self.page.get_by_role("button", name=state.title(), exact=True).get_attribute("aria-pressed"), "true")
            self.assertEqual(avatar.get_attribute("src"), "mascot.html?state=" + state)
            self.page.frame_locator("#avatar").locator(f'html[data-state="{state}"]').wait_for()
            self.assertEqual(self.page.frame_locator("#avatar").locator("html").get_attribute("data-state"), state)

    def test_no_webgl_canvas_or_external_assets(self):
        self.assertEqual(self.page.locator("canvas, img, link[rel=stylesheet], script[src]").count(),0)
        self.assertEqual(self.page.locator("svg#onibi").count(),1)

if __name__=="__main__":
    unittest.main(verbosity=2)
