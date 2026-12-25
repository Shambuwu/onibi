import unittest
from dashboard import render_dashboard, planner_panel, h
from gear_planner import planner_demo
from onibi import VERSION


class DashboardTests(unittest.TestCase):
    def test_from_real_demo_output(self):
        html = render_dashboard()
        self.assertIn(f"v{VERSION}", html)
        self.assertIn('id="current-tier">2 / 3', html)
        self.assertIn('id="candidate-tier">3 / 3', html)
        self.assertIn('id="swap-count">1', html)
        self.assertIn('id="multi-status">All example goals reached (estimate)',html)
        self.assertIn('id="multi-swaps">2 proposed changes',html)
        self.assertIn("4 points short", html)
        self.assertIn('id="weight-ratio">70%', html)
        self.assertIn('id="agility">B', html)
        self.assertIn("DEMO ONLY", html)
        self.assertIn("Unverified", html)
        self.assertIn("At least 2.5 over budget", html)
        self.assertIn("≥7 / 15", html)
        self.assertIn('id="brief-capacity">2.5 Onmyo units over',html)
        self.assertIn('id="brief-attribute">4 Skill points short',html)
        self.assertIn('id="fusion-rank">2 → 4',html)
        self.assertIn('id="core-plan">2 / 2 goals · 10 / 10',html)
        self.assertIn("Insufficient resources", html)
        self.assertIn("short 500", html)
        self.assertIn("Verify access to Dream of the Nioh", html)
        self.assertIn('id="road-depths"',html)
        self.assertIn('id="skill-route">Declared route found',html)
        self.assertIn("Assigned unlearned",html)
        self.assertIn('id="soul-level">12 → 15',html)
        self.assertIn("short 300",html)
        self.assertIn('id="soul-batch">2700 required / 2500 owned · short 200',html)
        self.assertIn('id="soul-plan">2 / 2 goals · 2500 required',html)
        self.assertIn("Removed text",html)
        self.assertIn("Declared result matches",html)
        self.assertIn("Declared marker: white",html)
        self.assertIn('id="forge-single">Affordable',html)
        self.assertIn('id="forge-batch">Insufficient',html)
        self.assertIn("Short 200",html)
        self.assertIn('id="remodel-attack">100 → 108',html)
        self.assertIn('id="remodel-defense">100 → 120',html)
        self.assertIn("2 points short",html)
        self.assertIn("0 bytes", html)
        self.assertIn("connect-src 'none'", html)
        self.assertIn("Ten independent fictional views", html)
        self.assertNotIn('src="http', html)

    def test_safe_text(self):
        plan = planner_demo()
        plan["changes"][0]["to"] = '<img src=x onerror=alert(1)>'
        panel = planner_panel(plan)
        self.assertNotIn("<img", panel)
        self.assertIn("&lt;img", panel.lower())
        self.assertEqual(h('<&"'), '&lt;&amp;&quot;')

    def test_withheld_and_budget_limited(self):
        plan = planner_demo()
        plan["search_complete"] = False
        self.assertIn("Budget-limited", planner_panel(plan))
        plan["candidate_tier"] = None
        self.assertIn("Plan withheld", planner_panel(plan))


if __name__ == "__main__":
    unittest.main()
