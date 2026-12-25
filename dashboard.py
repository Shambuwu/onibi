"""Generate an offline, explicitly synthetic companion dashboard from real demo outputs."""
from __future__ import annotations

import argparse
from html import escape
from pathlib import Path

from character_profile import synthetic_profile_demo
from gear_planner import planner_demo
from multi_planner import multi_demo
from gear_rules import analyze_gear, gear_demo
from onibi import VERSION
from loadout_budget import loadout_demo
from core_planner import core_demo
from core_fusion import fusion_demo
from build_brief import brief_demo
from temper_preview import temper_demo
from remodel_preview import remodel_demo
from forge_recipe import forge_demo
from soul_match import soul_demo
from soul_batch import batch_demo
from soul_planner import planner_demo as soul_plan_demo
from skill_plan import skill_demo
from progression import progression_demo, GUIDES, Stage


def h(value) -> str:
    return escape(str(value), quote=True)


def obs_text(observation: dict) -> str:
    return h(observation["value"]) if observation["state"] == "observed" else "Unknown"


def range_text(bounds) -> str:
    return h(bounds[0]) if bounds[0] == bounds[1] else f"{h(bounds[0])}–{h(bounds[1])}"


def fixture_name(instance: str) -> str:
    return h(instance.removeprefix("fixture-").replace("-", " ").capitalize())


def planner_panel(plan: dict) -> str:
    current, candidate = plan["current_tier"], plan["candidate_tier"]
    goal = plan["target"]["required"]
    changes = plan["changes"]
    if candidate is None or current is None:
        return '<h2>Plan withheld</h2><p>No complete comparable inventory.</p>'
    rows = "".join(
        f'<li><span class="slot">{h(change["slot"].replace("_", " ").title())}</span>'
        f'<span>{fixture_name(change["from"])}</span><b aria-label="to">→</b>'
        f'<strong>{fixture_name(change["to"])}</strong></li>'
        for change in changes
    ) or '<li>No changes needed for the tested objective.</li>'
    status = "Estimated goal reached" if candidate["status"] == "estimated-active" else (
        "Estimated goal not reached" if candidate["status"] == "estimated-inactive" else "Goal uncertain")
    coverage = "Structural search complete" if plan["search_complete"] else "Budget-limited; best tested candidate only"
    return f'''
    <p class="eyebrow">01 / SET GOAL · FICTIONAL LOADOUT</p>
    <h2>{status}</h2>
    <p>Example set · target {h(goal)} effective pieces. Hold every currently empty slot empty.</p>
    <div class="metrics">
      <div class="metric"><label>Current</label><strong id="current-tier">{range_text(current["effective_pieces"])} / {h(goal)}</strong><small>Estimated effective pieces</small></div>
      <div class="metric good"><label>Proposed</label><strong id="candidate-tier">{range_text(candidate["effective_pieces"])} / {h(goal)}</strong><small>{range_text(candidate["physical_pieces"])} physical pieces + {range_text(candidate["reduction"])} reduction</small></div>
      <div class="metric"><label>Changes</label><strong id="swap-count">{len(changes)}</strong><small>Owned instances only</small></div>
    </div>
    <h3>Proposed equipment change</h3><ul class="changes">{rows}</ul>
    <div class="note"><strong>{h(coverage)}</strong> · {h(plan["nodes"])} candidate checks. This is a structure-only preview, not a damage ranking or confirmed set activation.</div>
    '''


def multi_panel(plan: dict) -> str:
    if plan["candidate_tiers"] is None:
        return '<h3>Multi-goal plan withheld</h3>'
    rows="".join(f'<li><span>Priority {h(goal["priority"])} · {h(goal["id"])}</span><span>{range_text(current["effective_pieces"])} → {range_text(proposed["effective_pieces"])}</span><strong id="multi-goal-{h(goal["priority"])}">{h(goal["required"])} target · {"Met (estimate)" if proposed["status"]=="estimated-active" else "Unconfirmed"}</strong></li>' for goal,current,proposed in zip(plan["goals"],plan["current_tiers"],plan["candidate_tiers"]))
    changes="".join(f'<li><span class="slot">{h(c["slot"].replace("_"," ").title())}</span><span>{fixture_name(c["from"])}</span><b>→</b><strong>{fixture_name(c["to"])}</strong></li>' for c in plan["changes"]) or '<li>No changes</li>'
    label="All example goals reached (estimate)" if plan["all_goals_estimated_met"] else "Some goals unconfirmed or below target"
    coverage="Structural search complete" if plan["search_complete"] else "Budget-limited; best tested only"
    return f'<h3>Combine set and Grace · separate fictional loadout</h3><div class="note"><strong id="multi-status">{label}</strong> · {h(coverage)}. Earlier goals take priority; only confirmed lower bounds count.</div><ul class="requirements">{rows}</ul><h3 id="multi-swaps">{len(plan["changes"])} proposed changes</h3><ul class="changes">{changes}</ul>'


def character_panel(profile: dict, gear: dict) -> str:
    attrs = "".join(f'<div class="stat"><label>{h(name.title())}</label><strong>{obs_text(obs)}</strong></div>'
                    for name, obs in profile["attributes"].items())
    reqs = []
    for item in gear["effect_requirements"] or []:
        for req in item["requirements"]:
            text = ("Met" if req["status"] == "met" else
                    f'{h(req["points_short"])} points short' if req["status"] == "below-minimum" else "Unknown")
            reqs.append(f'<li><span>{h(req["attribute"].title())} minimum {h(req["minimum"])}</span>'
                        f'<span>Observed {obs_text(req["observed"])}</span><strong>{text}</strong></li>')
    return f'''
    <p class="eyebrow">02 / ATTRIBUTES · SEPARATE FICTIONAL CHARACTER</p>
    <h2>Check requirements before equipping</h2>
    <p>Only values declared in this fixture are known. Missing values are not zero.</p>
    <div class="stats">{attrs}</div>
    <h3>Declared effect requirements</h3><ul class="requirements">{"".join(reqs) or "<li>Unknown requirements</li>"}</ul>
    <div class="note">A point deficit may prevent effects from activating. It does not prove that the item cannot be equipped.</div>
    '''


def gear_panel(gear: dict) -> str:
    agility = gear["agility"]
    tier = gear["tiers"][0]
    total = agility["total_weight_milli"]["value"]
    capacity = agility["capacity_milli"]["value"]
    weight = f'{100*total/capacity:g}%' if total is not None and capacity else "Unknown"
    return f'''
    <p class="eyebrow">03 / GEAR · SEPARATE FICTIONAL CONFIGURATION</p>
    <h2>Understand your equipment</h2>
    <p>Examples of supplied weight/capacity and known set pieces.</p>
    <div class="metrics">
      <div class="metric"><label>Weight ratio</label><strong id="weight-ratio">{h(weight)}</strong><small>Supplied values, not calculated from items</small></div>
      <div class="metric good"><label>Agility estimate</label><strong id="agility">{h(agility["grade"] or "Unknown")}</strong><small>Community-derived thresholds</small></div>
      <div class="metric"><label>Effective set pieces</label><strong>{range_text(tier["effective_pieces"])}</strong><small>{range_text(tier["physical_pieces"])} physical + {range_text(tier["reduction"])} reduction</small></div>
    </div>
    <h3>What still needs verification</h3>
    <ul class="requirements"><li><span>Slot compatibility</span><strong>{h(gear["slot_check"])}</strong></li>
    <li><span>Complete equip legality</span><strong>Unknown</strong></li>
    <li><span>Damage, active effects and live game parity</span><strong>Unknown</strong></li></ul>
    <div class="note">Weight and tier estimates are provisional. Display rounding near thresholds may change the result.</div>
    '''


def milli(value):
    if value is None:
        return "Unknown"
    whole, rem = divmod(value, 1000)
    return str(whole) if rem == 0 else f"{whole}.{rem:03d}".rstrip("0")


def loadout_panel(result: dict) -> str:
    core=core_demo()
    fusion=fusion_demo()
    labels = {"ninjutsu":"Ninjutsu", "onmyo":"Onmyo", "guardian-primary":"Primary Spirit",
              "guardian-secondary":"Secondary Spirit"}
    rows = []
    for pool in result["pools"]:
        state = pool["status"]
        if state == "within-observed-budget":
            outcome = "Fits declared budget"
        elif state == "over-budget":
            outcome = f'At least {milli(pool["minimum_excess_milli"])} over budget'
        elif state == "unavailable":
            outcome = "Unavailable"
        else:
            outcome = "Unknown — incomplete budget"
        cost = pool["exact_cost_milli"]
        lower = pool["known_cost_lower_milli"]
        used = milli(cost) if cost is not None else f'≥{milli(lower)}' if lower is not None else "Unknown"
        rows.append(f'<li id="budget-{h(pool["pool"])}"><span>{h(labels[pool["pool"]])}</span>'
                    f'<span>{h(used)} / {milli(pool["capacity_milli"])}</span><strong>{h(outcome)}</strong></li>')
    return f"""
    <p class="eyebrow">04 / LOADOUT · SEPARATE FICTIONAL BUDGETS</p>
    <h2>Respect your capacity</h2>
    <p>Each readying or attunement allocation has its own cost. Jutsu charges and Anima are separate resources.</p>
    <h3>Used / declared capacity</h3><ul class="requirements">{"".join(rows)}</ul>
    <h3>Build review · separate fictional capture</h3>
    <ul class="requirements">
    <li><span>First verify capacity</span><strong id="brief-capacity">{h(milli(brief_demo()["priorities"][0]["minimum_excess_milli"]))} Onmyo units over</strong></li>
    <li><span>Review effect minimum</span><strong id="brief-attribute">{h(brief_demo()["attribute_minima"][0]["points_short"])} Skill points short</strong></li>
    </ul>
    <p>Known arithmetic issues are shown first, missing evidence next, stage guidance last. No overall readiness score.</p>
    <h3>Soul Core attunement example</h3>
    <ul class="requirements">
      <li><span>Alternative primary spirit cores</span><strong id="core-plan">{sum(g["proposed_estimated_met"] for g in core["goals"])} / {len(core["goals"])} goals · {milli(core["proposed_cost_milli"])} / {milli(core["capacity_milli"])}</strong></li>
      <li><span>Other spirit protected</span><strong>{len(core["protected_other"])} assigned core</strong></li>
    </ul>
    <h3>Soul Fusion menu preview</h3>
    <ul class="requirements"><li><span>Projected rank</span><strong id="fusion-rank">{fusion["numeric_changes"]["rank"]["before"]} → {fusion["numeric_changes"]["rank"]["after"]}</strong></li>
    <li><span>Projected new effect</span><strong>{h(fusion["effect_changes"]["added"][0])}</strong></li></ul>
    <p>Material core would be consumed. Attuned cores are protected in both spirits. No fusion performed.</p>
    <p>Declared attunement capacity and exact goal text only; no combined spirit effect or damage estimate.</p>
    <div class="note">≥ marks a known lower bound, not the exact total. No skill unlock, slot, core ownership, rank or active-effect validation is implied.</div>
    """


def temper_panel(result: dict) -> str:
    if result["status"] == "withheld":
        return '<h2>Preview withheld</h2><p>No complete matching observation.</p>'
    rows = []
    for option in result["offers"]:
        availability = {"affordable":"Affordable", "insufficient":"Insufficient resources",
                        "unknown":"Cost unknown"}[option["affordability"]]
        eligibility = {"observed-preview":"Declared menu preview", "withheld":"Protected",
                       "not-confirmed":"Not confirmed", "unknown":"Eligibility unknown"}[option["eligibility"]]
        costs = []
        for r in option["costs"]:
            required = "Unknown" if r["required"] is None else str(r["required"])
            available = "Unknown" if r["available"] is None else str(r["available"])
            deficit = f' · short {r["deficit"]}' if r["deficit"] else ""
            costs.append(f'{h(r["id"])}: {h(required)} required / {h(available)} owned{h(deficit)}')
        rows.append(f'<li id="temper-{h(option["offer_id"])}"><span>{h(option["effect"] or "Unknown effect")}<br>'
                    f'<small>{h(eligibility)} · {"; ".join(costs) or "No confirmed cost list"}</small></span>'
                    f'<strong>{h(availability)}</strong></li>')
    return f"""
    <p class="eyebrow">05 / BLACKSMITH · SEPARATE FICTIONAL TEMPER OPTIONS</p>
    <h2>Compare before spending materials</h2>
    <p>Example selected effect: <strong>{h(result["current_effect"])}</strong>. Each offer is an independent alternative, not a chain of purchases.</p>
    <h3>Declared offers and resource costs</h3><ul class="requirements">{"".join(rows)}</ul>
    <div class="note">Affordable does not mean recommended or legal. No assumed effect pool, RNG or forge recipe. Locked or uncertain gear is protected; Onibi never performs changes.</div>
    """


def progress_panel(result: dict) -> str:
    current = result["current"]
    current_title = GUIDES[Stage(current["value"])].title if current["state"] == "observed" else "Unknown stage"
    rows = []
    for row in result["roadmap"]:
        access = row["access"]
        access_text = "Reported accessible" if access["state"] == "observed" and access["value"] else (
            "Reported unavailable" if access["state"] == "observed" else "Access unknown")
        guide = GUIDES[Stage(row["stage"])]
        priorities = "".join(f"<li>{h(p)}</li>" for p in guide.priorities)
        rows.append(f'<details id="road-{h(row["stage"])}"><summary>{h(row["title"])} · {h(access_text)}</summary>'
                    f'<p>{h(row["goal"])}</p><ol>{priorities}</ol></details>')
    actions = "".join(f'<li>{h(p)}</li>' for p in result["priorities"])
    return f"""
    <p class="eyebrow">06 / ROADMAP · FICTIONAL PROGRESSION</p>
    <h2>{h(current_title)}</h2>
    <p>{h(result["goal"] or "Verify the current stage before giving a definitive next step.")}</p>
    <h3>Next actions for this example</h3><ol class="road-actions">{actions}</ol>
    <div class="note" id="next-stage">{h(result["next_action"])}<br>{h(result["access_note"] or "")}</div>
    <h3>Explore the full roadmap</h3><p>These are stage goals, not proof of your unlocks.</p>
    <div class="roadmap">{"".join(rows)}</div>
    """


def skill_panel(result: dict) -> str:
    route=result["route"]
    steps="".join(f"<li>{fixture_name(step)}</li>" for step in (route["steps"] or []))
    point_rows="".join(f'<li><span>{fixture_name(tree)}</span><strong>{h(cost)} points</strong></li>'
                       for tree,cost in (route["spent"] or {}).items())
    commands="".join(f'<li><span>{fixture_name(c["slot_id"])}</span><strong>{h(c["status"].replace("-"," ").capitalize())}</strong></li>'
                     for c in result["commands"])
    return f"""
    <p class="eyebrow">07 / SKILLS · FICTIONAL PREREQUISITE GRAPH</p>
    <h2 id="skill-route">{'Declared route found' if route["status"]=="declared-route-found" else h(route["status"])}</h2>
    <p>Example target: {fixture_name(route["target"])}. Only explicitly learned skills satisfy current prerequisites.</p>
    <h3>Dry-run acquisition order</h3><ol id="skill-steps">{steps or "<li>No confirmed route</li>"}</ol>
    <h3>Separate declared point costs</h3><ul class="requirements" id="skill-spent">{point_rows}</ul>
    <h3>Current command observations</h3><ul class="requirements" id="skill-commands">{commands}</ul>
    <div class="note">This route is an example, not a proven game unlock. Command eligibility, hidden drops, and actual usability remain unverified.</div>
    """

def soul_panel(result: dict) -> str:
    fields={f["field"]:f for f in result["fields"]}
    effects=result["effects"] or {"removed":None,"added":None}
    costs="".join(f'<li><span>{h(r["id"])}</span><strong>{h(r["required"])} required / {h(r["available"])} owned'
                  f'{" · short "+h(r["deficit"]) if r["deficit"] else ""}</strong></li>' for r in result["costs"])
    changes="".join(f'<li><span>{h(e)}</span><strong>Removed text</strong></li>' for e in effects["removed"] or [])
    changes+="".join(f'<li><span>{h(e)}</span><strong>Added text</strong></li>' for e in effects["added"] or [])
    inheritance=result["inheritance"]
    batch=batch_demo()
    batch_row=batch["rows"][0]
    upgrade=soul_plan_demo()
    upgrade_row=upgrade["batch"]["rows"][0]
    def pair(key):
        row=fields.get(key)
        return f'{obs_text(row["before"])} → {obs_text(row["after"])}' if row else "Unknown"
    return f"""
    <p class="eyebrow">08 / SOUL MATCH · FICTIONAL MENU PREVIEW</p>
    <h2>Check what you would lose</h2>
    <p>Distinct example base and material. This is a declared preview, not a calculated result.</p>
    <div class="metrics">
      <div class="metric"><label>Level</label><strong id="soul-level">{pair("level")}</strong></div>
      <div class="metric"><label>+ value</label><strong id="soul-plus">{pair("plus_value")}</strong></div>
      <div class="metric"><label>Material</label><strong>{"Consumed" if result["material_consumed"]["state"]=="observed" and result["material_consumed"]["value"] is True else "Unconfirmed"}</strong><small>Declared outcome; check actual menu</small></div>
    </div>
    <h3>Declared resource costs</h3><ul class="requirements" id="soul-costs">{costs or "<li>Unknown</li>"}</ul>
    <h3>Effect text differences</h3><ul class="requirements" id="soul-effects">{changes or "<li>Unknown or no declared difference</li>"}</ul>
    <h3>Declared inheritance evidence</h3>
    <ul class="requirements" id="soul-inheritance">
      <li><span>Declared marker: {h(inheritance["kind"] or "Unknown")}</span><strong>{h(inheritance["status"].replace("-"," ").capitalize())}</strong></li>
      <li><span>{h(inheritance["donor_text"] or "Unknown donor effect")}</span><strong>{h(inheritance["output_value"] or "Unknown outcome")}</strong></li>
      <li><span>Declared replacement</span><strong>{h(inheritance["target_text"] or "Not specified")}</strong></li>
    </ul>
    <h3>Independent batch example</h3>
    <ul class="requirements">
      <li><span>Two individually affordable upgrades + reserve</span><strong id="soul-batch">{h(batch_row["required_exact"])} required / {h(batch_row["available"])} owned · short {h(batch_row["minimum_deficit"])}</strong></li>
    </ul>
    <p>Separate donors, no double spending. Future quotes and preservation are not guaranteed.</p>
    <h3>Alternative donor plan</h3>
    <ul class="requirements">
      <li><span>Choose an alternative donor and keep the reserve</span><strong id="soul-plan">{sum(g["estimated_met"] for g in upgrade["goals"])} / {len(upgrade["goals"])} goals · {h(upgrade_row["required_exact"])} required</strong></li>
    </ul>
    <p>Example preview selection only. Inspect both donors and changed effects before actual upgrades.</p>
    <div class="note">A higher level does not make the trade worthwhile. Verify donor value and inheritance rules; no game operation was performed.</div>
    """

def forge_panel(result: dict) -> str:
    batch=result["batch"]
    output=result["output"] or {}
    rarity=output.get("possible_rarities",{})
    options=", ".join(h(v) for v in rarity.get("value",[]) or []) if rarity.get("state")=="observed" else "Unknown"
    rows="".join(f'<li><span>{h(r["id"])}<br><small>{h(r["batch_cost"])} batch + {h(r["reserve"])} reserve / {h(r["available"])} owned</small></span>'
                 f'<strong>{"Short "+h(r["minimum_deficit"]) if r["status"]=="insufficient" else h(r["status"].capitalize())}</strong></li>'
                 for r in batch["rows"])
    return f"""
    <p class="eyebrow">09 / FORGE · FICTIONAL RECIPE QUOTE</p>
    <h2>Budget before crafting</h2>
    <p>Declared recipe: {h(result["recipe_id"])} · {h(result["availability"].replace("-"," "))}</p>
    <div class="metrics">
      <div class="metric"><label>One attempt</label><strong id="forge-single">{h(result["single_attempt"]["status"].capitalize())}</strong></div>
      <div class="metric"><label>Requested attempts</label><strong>{h(result["count"])}</strong><small>{h(batch["quote_scope"].replace("-"," "))}</small></div>
      <div class="metric"><label>With reserves</label><strong id="forge-batch">{h(batch["status"].capitalize())}</strong></div>
    </div>
    <h3>Declared resource needs including reserves</h3><ul class="requirements" id="forge-costs">{rows or "<li>Unknown</li>"}</ul>
    <h3>Displayed possible rarities</h3><p id="forge-output">{options}</p>
    <div class="note">Possible outcomes are not guarantees. Roll probability and expected attempts are unknown. No item or currency was spent.</div>
    """

def remodel_panel(result: dict) -> str:
    weapon,armor=result["weapon"],result["armor"]
    rows="".join(f'<li><span>{h(r["attribute"].title())}</span><strong>{obs_text(r["before"])} → {obs_text(r["after"])}</strong></li>'
                 for r in weapon["scaling"] or [])
    def pair(row):
        return f'{obs_text(row["before"])} → {obs_text(row["after"])}' if row else "Unknown"
    reqs=armor["requirements"]["after"]
    reqtext="; ".join(f'{h(r["attribute"].title())}: {h(r["points_short"])} points short' for r in reqs["requirements"] if r["status"]=="below-minimum")
    return f"""
    <p class="eyebrow">10 / REMODEL · TWO FICTIONAL MENU PREVIEWS</p>
    <h2>Compare the tradeoff</h2>
    <p>These are separate examples from declared display values, not calculated combat damage.</p>
    <h3>Weapon scaling</h3><ul class="requirements" id="remodel-scaling">{rows}</ul>
    <div class="metrics">
      <div class="metric"><label>Displayed attack</label><strong id="remodel-attack">{pair(weapon["attack"])}</strong></div>
      <div class="metric"><label>Displayed defense</label><strong id="remodel-defense">{pair(armor["defense"])}</strong></div>
      <div class="metric"><label>Armor weight</label><strong id="remodel-weight">{milli(armor["weight_milli"]["before"]["value"])} → {milli(armor["weight_milli"]["after"]["value"])}</strong></div>
    </div>
    <h3>Projected armor effect requirements</h3><p id="remodel-req">{reqtext or "Unknown"}</p>
    <div class="note">Higher displayed values do not prove a stronger build. Requirements may deactivate effects; no equip prohibition or actual remodel is asserted.</div>
    """

CSS = """
:root{color-scheme:dark;--ink:#131416;--panel:#1d2123;--line:#393934;--gold:#e4b97b;--cream:#f3e8d7;--muted:#c0b9ac;--teal:#b2e0d1;--amber:#f5c780}
*{box-sizing:border-box}html{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;background:#141719;color:var(--cream)}
body{margin:0;background:radial-gradient(ellipse at 82% 1%,#3e2a24 0,transparent 45%),linear-gradient(150deg,#141719,#1d2020 70%,#151616);min-height:100vh}
main{max-width:1180px;margin:auto;padding:30px clamp(16px,4vw,48px) 25px}
header{display:flex;align-items:center;justify-content:space-between;gap:15px;border-bottom:1px solid #aa865158;padding-bottom:18px}
.brand{font-family:Georgia,serif;font-size:clamp(34px,6vw,48px);font-weight:normal;letter-spacing:.08em;margin:0;color:#f5d6a5}
.brand small{display:block;font:600 10px system-ui;letter-spacing:.22em;text-transform:uppercase;color:var(--muted)}
.status{border:1px solid #ba8f56;color:var(--amber);background:#342919;border-radius:4px;padding:8px 12px;font-size:12px;font-weight:700;letter-spacing:.06em;text-align:center}
.notice{display:flex;gap:10px;align-items:baseline;color:#e3c9a6;font-size:14px;padding:14px 0 18px}.notice b{color:var(--gold)}
.layout{display:grid;grid-template-columns: minmax(0,1.8fr) minmax(250px,1fr);gap:18px;align-items:start}
.card,.side{background:linear-gradient(154deg,#252827,#1c1f20);border:1px solid var(--line);box-shadow:0 12px 30px #0004;border-radius:9px}
nav{display:flex;gap:6px;flex-wrap:wrap;border-bottom:1px solid var(--line);padding:10px}
button{color:var(--muted);background:transparent;border:1px solid transparent;border-radius:5px;padding:10px 14px;font:600 13px system-ui;cursor:pointer}
button[aria-pressed=true]{color:var(--cream);background:#483b2d;border-color:#a7804c}button:hover{color:var(--cream);background:#ffffff0b}
button:focus-visible{outline:2px solid var(--teal);outline-offset:2px}
.panel{padding:clamp(18px,3vw,30px)}[hidden]{display:none!important}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.11em;color:var(--gold);margin:0 0 10px}h2{font-family:Georgia,serif;font-size:clamp(23px,3vw,33px);font-weight:400;margin:0 0 9px}h3{font-size:15px;font-weight:600;letter-spacing:.035em;margin:25px 0 10px}p{line-height:1.55;color:var(--muted);margin:0 0 16px}
.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:24px}.metric,.stat{display:flex;flex-direction:column;justify-content:space-between;gap:7px;min-width:0;background:#171b1c;border:1px solid #43413b;border-radius:6px;padding:14px 12px}
.metric label,.stat label{font-size:11px;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:.04em}.metric strong{font:400 clamp(22px,3.8vw,32px) Georgia,serif;color:#f1ddba}.metric strong{overflow-wrap:anywhere}.metric.good strong{color:var(--teal)}small{font-size:11px;color:var(--muted)}
.changes,.requirements{list-style:none;padding:0;margin:0;display:grid;gap:7px}.changes li,.requirements li{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:11px;background:#15191a;border-left:3px solid #947346;border-radius:4px;font-size:13px;color:var(--muted)}
.changes strong,.requirements strong{color:var(--teal);overflow-wrap:anywhere}.changes b{color:var(--gold)}.slot{font-size:10px;border:1px solid #5b5248;padding:4px 5px;border-radius:3px;text-transform:uppercase}.requirements li span:first-child{flex:1}
.note{font-size:12px;color:#d4c6b5;border-top:1px solid var(--line);margin-top:22px;padding-top:14px;line-height:1.6}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}.stat strong{font-size:17px;color:var(--teal);overflow-wrap:anywhere}
.side{padding:20px;position:relative;text-align:center;overflow:hidden}.side::before{content:'';position:absolute;inset:30px 20px auto;height:220px;background:radial-gradient(ellipse,#52837b52,transparent 67%);pointer-events:none}
.side h2{font-size:26px;margin:0}.side iframe{display:block;position:relative;width:100%;height:230px;border:0;pointer-events:none}.side p{font-size:14px}.side .speech{padding:12px;background:#151b1c;border-radius:6px;border:1px solid #55786c;text-align:left;color:#e1eee7;min-height:72px}.side .badge{font-size:11px;color:var(--gold);letter-spacing:.14em;text-transform:uppercase}
.side dl{margin:16px 0 0;display:grid;grid-template-columns:1fr auto;gap:10px 6px;text-align:left;font-size:12px;border-top:1px solid var(--line);padding-top:15px}.side dt{color:var(--muted)}.side dd{margin:0;color:var(--amber);text-align:right}
footer{padding-top:18px;color:var(--muted);font-size:12px;line-height:1.5}
.roadmap{display:grid;gap:8px}.roadmap details{padding:10px 12px;border:1px solid var(--line);border-radius:5px;background:#171b1c;color:var(--muted);font-size:13px}.roadmap summary{cursor:pointer;color:var(--cream);font-weight:600;overflow-wrap:anywhere}.roadmap summary:focus-visible{outline:2px solid var(--teal)}.roadmap details p{margin:12px 0 0}.roadmap ol,.road-actions{padding-left:22px;line-height:1.55;color:var(--muted)}.roadmap li,.road-actions li{padding:3px 0}
@media(max-width:760px){.layout{grid-template-columns:1fr}.side{display:grid;grid-template-columns:140px minmax(0,1fr);gap:8px;text-align:left;align-items:center}.side iframe{height:140px;grid-row:1/5;grid-column:1}.side h2,.side .badge,.side .speech,.side dl{grid-column:2}.side dl{grid-column:1/-1}.side::before{inset:0 auto auto 0;width:180px;height:180px}}
@media(max-width:420px){main{padding:14px 12px}.status{max-width:130px}.metrics{grid-template-columns:1fr}.stats{grid-template-columns:repeat(2,minmax(0,1fr))}.notice{display:block}.side{grid-template-columns:110px minmax(0,1fr)}.side iframe{height:110px}}
"""

SCRIPT = """
(() => {
  const views = {
    planner: {pose:'happy', text:'One change meets the example set goal. Verify the actual gear before acting.'},
    character: {pose:'alert', text:'A declared attribute minimum is unmet in this example. Check the effect before equipping.'},
    gear: {pose:'thinking', text:'These gear estimates are provisional. I need real observations before offering live advice.'},
    loadout: {pose:'alert', text:'The example Onmyo loadout exceeds its declared capacity. The primary Spirit cost is incomplete.'},
    temper: {pose:'thinking', text:'Compare the declared costs first. The expensive example needs more gold and material.'},
    progress: {pose:'idle', text:'Build for your current stage, not an endgame reward that you cannot access yet.'},
    skills: {pose:'thinking', text:'This fictional route fits its declared points. Learn and assign are separate checks.'},
    soul: {pose:'alert', text:'The example costs too much gold and drops an existing effect. Compare the donor and preview before spending.'},
    forge: {pose:'alert', text:'One fictional attempt fits, but three attempts would eat into the declared gold and material reserve.'},
    remodel: {pose:'thinking', text:'The example armor gains displayed defense but adds weight and an unmet requirement. Compare both before spending.'}
  };
  const buttons = [...document.querySelectorAll('button[data-view]')];
  function select(view) {
    if (!Object.hasOwn(views,view)) return;
    for (const button of buttons) button.setAttribute('aria-pressed',String(button.dataset.view===view));
    for (const panel of document.querySelectorAll('.panel')) panel.hidden=panel.id!==view;
    const state=views[view];
    document.getElementById('mascot').src='mascot/mascot.html?state='+state.pose;
    document.getElementById('speech').textContent=state.text;
  }
  for(const button of buttons) button.addEventListener('click',()=>select(button.dataset.view));
})();
"""


def render_dashboard() -> str:
    plan = planner_demo()
    snapshot, profile = synthetic_profile_demo()
    char_gear = analyze_gear(snapshot, profile=profile)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src file:; base-uri 'none'; form-action 'none'; connect-src 'none'">
<title>Onibi · Local companion preview</title><style>{CSS}</style></head>
<body><main>
<header><h1 class="brand">ONIBI<small>Way of the companion · v{h(VERSION)}</small></h1><span class="status">DEMO ONLY · NOT LIVE</span></header>
<div class="notice"><b>Offline preview.</b> Ten independent fictional views. No game process or actual inventory is read.</div>
<div class="layout"><section class="card" aria-label="Build advisor demo">
<nav aria-label="Example views">
<button data-view="planner" aria-pressed="true" aria-controls="planner">Set planner</button>
<button data-view="character" aria-pressed="false" aria-controls="character">Attributes</button>
<button data-view="gear" aria-pressed="false" aria-controls="gear">Gear check</button>
<button data-view="loadout" aria-pressed="false" aria-controls="loadout">Loadout</button>
<button data-view="temper" aria-pressed="false" aria-controls="temper">Blacksmith</button>
<button data-view="progress" aria-pressed="false" aria-controls="progress">Roadmap</button>
<button data-view="skills" aria-pressed="false" aria-controls="skills">Skills</button>
<button data-view="soul" aria-pressed="false" aria-controls="soul">Soul Match</button>
<button data-view="forge" aria-pressed="false" aria-controls="forge">Forge</button>
<button data-view="remodel" aria-pressed="false" aria-controls="remodel">Remodel</button>
</nav>
<section id="planner" class="panel">{planner_panel(plan)}{multi_panel(multi_demo())}</section>
<section id="character" class="panel" hidden>{character_panel(profile.to_dict(), char_gear)}</section>
<section id="gear" class="panel" hidden>{gear_panel(gear_demo())}</section>
<section id="loadout" class="panel" hidden>{loadout_panel(loadout_demo())}</section>
<section id="temper" class="panel" hidden>{temper_panel(temper_demo())}</section>
<section id="progress" class="panel" hidden>{progress_panel(progression_demo())}</section>
<section id="skills" class="panel" hidden>{skill_panel(skill_demo())}</section>
<section id="soul" class="panel" hidden>{soul_panel(soul_demo())}</section>
<section id="forge" class="panel" hidden>{forge_panel(forge_demo())}</section>
<section id="remodel" class="panel" hidden>{remodel_panel(remodel_demo())}</section>
</section>
<aside class="side" aria-label="Onibi companion"><div class="badge">Your spirit companion</div><h2>Onibi</h2>
<iframe id="mascot" title="Animated Onibi cat" sandbox="allow-scripts" src="mascot/mascot.html?state=happy"></iframe>
<p id="speech" class="speech" aria-live="polite">One change meets the example set goal. Verify the actual gear before acting.</p>
<dl><dt>Game inventory</dt><dd>Unverified</dd><dt>Game memory read</dt><dd>0 bytes</dd><dt>Source</dt><dd>Synthetic</dd><dt>Live overlay</dt><dd>Not connected</dd></dl>
</aside></div>
<footer>Local standalone preview · No accounts, telemetry, network calls or game writes. Community-derived rules are not verified against a live build.</footer>
</main><script>{SCRIPT}</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.write_text(render_dashboard(), encoding="utf-8")


if __name__ == "__main__":
    main()
