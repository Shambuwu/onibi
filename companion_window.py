"""User-launched local companion preview. Never attaches to any game."""
from __future__ import annotations

from gear_planner import planner_demo
from loadout_budget import loadout_demo
from progression import progression_demo
from companion_frames import FRAMES
from companion_data import Card, Pose, CaptureModel

def example_cards() -> tuple[Card, ...]:
    plan = planner_demo()
    budget = loadout_demo()["pools"][1]
    progress = progression_demo()
    lower = plan["candidate_tier"]["effective_pieces"][0]
    required = plan["target"]["required"]
    return (
        Card("Hello, samurai!", "Choose a fictional example to see how Onibi reacts.", Pose.IDLE),
        Card("Set planner", f"{len(plan['changes'])} trial swap; {lower}/{required} estimated set pieces. Full legality unknown.", Pose.HAPPY),
        Card("Onmyo budget", f"Declared loadout exceeds capacity by {budget['minimum_excess_milli']/1000:g}. Check allocations.", Pose.ALERT),
        Card("Next difficulty", progress["next_action"], Pose.THINKING),
    )

class PreviewModel:
    banner="ONIBI  /  DEMO - NOT LIVE"
    next_label="Next example"
    def __init__(self):
        self.cards = example_cards()
        self.index = 0

    @property
    def card(self):
        return self.cards[self.index]

    def advance(self):
        self.index = (self.index + 1) % len(self.cards)
        return self.card

class CompanionError(RuntimeError):
    pass

def launch_companion(*, self_test=False, model=None, test_reload=None) -> dict:
    try:
        import tkinter as tk
    except ImportError as exc:
        raise CompanionError("Native UI toolkit is unavailable") from exc
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise CompanionError("Native desktop window is unavailable") from exc
    model = PreviewModel() if model is None else model
    capture_mode=isinstance(model,CaptureModel)
    timer = None
    frame = 0
    closed = False
    result = {}
    failed = []
    try:
        root.title("Onibi | Floating companion")
        root.configure(bg="#171519")
        root.resizable(False, False)
        root.attributes("-topmost", False)
        pin = tk.BooleanVar(root, False)
        motion = tk.BooleanVar(root, True)
        images = {pose: tuple(tk.PhotoImage(master=root, data=data) for data in frames)
                  for pose, frames in FRAMES.items()}
        panel = tk.Frame(root, bg="#171519", padx=12, pady=10)
        panel.pack(fill="both", expand=True)
        tk.Label(panel, text=model.banner, bg="#171519",
                 fg="#e1bb79", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        body = tk.Frame(panel, bg="#171519")
        body.pack(fill="x", pady=6)
        art = tk.Label(body, bg="#171519", image=images["idle"][0], borderwidth=0)
        art.pack(side="left")
        content = tk.Frame(body, bg="#171519", width=248 if capture_mode else 220, height=168 if capture_mode else 124)
        content.pack(side="left", padx=(8, 0))
        content.pack_propagate(False)
        title = tk.Label(content, bg="#171519", fg="#f4e3c5", font=("Segoe UI", 13, "bold"),
                         wraplength=240 if capture_mode else 216, justify="left")
        title.pack(anchor="w")
        detail = tk.Label(content, bg="#171519", fg="#c8c0bb", font=("Segoe UI", 10),
                          wraplength=240 if capture_mode else 216, justify="left")
        detail.pack(anchor="w", pady=5)

        def stop_timer():
            nonlocal timer
            if timer is not None:
                root.after_cancel(timer)
                timer = None

        def animate():
            nonlocal frame, timer
            timer = None
            if closed or not motion.get() or not root.winfo_viewable():
                return
            pose = model.card.pose.value
            frames = images[pose]
            frame = (frame + 1) % len(frames)
            art.configure(image=frames[frame])
            delay = (2000, 160, 1800)[frame] if pose == "idle" else 400
            timer = root.after(delay, animate)

        def refresh():
            nonlocal frame, timer
            stop_timer()
            card = model.card
            title.configure(text=card.title)
            detail.configure(text=card.detail)
            frame = 0
            art.configure(image=images[card.pose.value][0])
            if not closed and motion.get() and root.winfo_viewable():
                timer = root.after(2000 if card.pose is Pose.IDLE else 400, animate)

        def next_example():
            model.advance()
            refresh()

        def reload_capture():
            model.reload()
            refresh()

        def apply_pin():
            root.attributes("-topmost", pin.get())

        def close(_event=None):
            nonlocal closed
            if not closed:
                closed = True
                stop_timer()
                root.destroy()

        def map_event(event):
            if event.widget is root and not closed:
                refresh()

        def unmap_event(event):
            if event.widget is root and not closed:
                stop_timer()

        controls = tk.Frame(panel, bg="#171519")
        controls.pack(fill="x")
        next_button = tk.Button(controls, text=model.next_label, command=next_example,
                                bg="#765640", fg="#fff1df", relief="flat", padx=8)
        next_button.pack(side="left")
        reload_button=None
        if capture_mode:
            reload_button=tk.Button(controls,text="Reload file",command=reload_capture,bg="#765640",fg="#fff1df",relief="flat",padx=6)
            reload_button.pack(side="left",padx=(4,0))
        pin_button = tk.Checkbutton(controls, text="Keep above", command=apply_pin, variable=pin,
                                   bg="#171519", fg="#e1bb79", selectcolor="#302b31", activebackground="#171519",
                                   activeforeground="#fff1df")
        pin_button.pack(side="left", padx=6)
        motion_button = tk.Checkbutton(controls, text="Animate", variable=motion, command=refresh,
                                      bg="#171519", fg="#e1bb79", selectcolor="#302b31",
                                      activebackground="#171519", activeforeground="#fff1df")
        motion_button.pack(side="left")
        root.bind("<Escape>", close)
        root.protocol("WM_DELETE_WINDOW", close)
        root.bind("<Map>", map_event)
        root.bind("<Unmap>", unmap_event)
        refresh()

        if self_test:
            def check():
                try:
                    if not root.winfo_viewable() or pin.get() or bool(root.attributes("-topmost")):
                        raise CompanionError("Unexpected initial window state")
                    if title.cget("text") != model.cards[0].title:
                        raise CompanionError("Initial card not displayed")
                    next_button.invoke()
                    if (not capture_mode and model.card.pose is not Pose.HAPPY) or title.cget("text") != model.card.title:
                        raise CompanionError("Card navigation failed")
                    if capture_mode:
                        if model.bundle:
                            if title.cget("text")!="Carried evidence" or "declared count matches" not in detail.cget("text"):
                                raise CompanionError("Bundle scope not displayed")
                            if not any(c.title=="Hypothetical swap" for c in model.cards):
                                raise CompanionError("Bundle swap preview missing")
                            if not any("at least 2.5 over" in c.detail for c in model.cards):
                                raise CompanionError("Bundle build priority missing")
                        elif model.comparison is not None:
                            if title.cget("text")!="Hypothetical swap" or "Example candidate weapon" not in detail.cget("text"):
                                raise CompanionError("Swap preview not displayed")
                            next_button.invoke()
                            expected_risk="Estimated tier loss" if model.gear_path is not None else "Lose one known named-set piece"
                            if expected_risk not in detail.cget("text") or model.card.pose is not Pose.ALERT:
                                raise CompanionError("Swap risk not displayed")
                            if not any("at least 2.5 over" in c.detail for c in model.cards):
                                raise CompanionError("Build priority missing")
                        elif "at least 2.5 over" not in detail.cget("text") or model.card.pose is not Pose.ALERT:
                            raise CompanionError("Build priority not displayed")
                        if model.auxiliary_path is not None:
                            for text_label, expected in (("Soul Cores · carried","1 declared rows; declared count matches"),
                                                        ("Soul Cores · storehouse","Not observed"),
                                                        ("Picture Scrolls · list","1 declared rows; declared count matches"),
                                                        ("Equipped scroll evidence","Example scroll; declared cleared")):
                                for _ in range(len(model.cards)):
                                    if title.cget("text")==text_label:
                                        break
                                    next_button.invoke()
                                if title.cget("text")!=text_label or expected not in detail.cget("text"):
                                    raise CompanionError("Auxiliary inventory evidence card missing")
                        if model.display_path is not None:
                            for _ in range(len(model.cards)):
                                if title.cget("text") == "Display · Base Attack":
                                    break
                                next_button.invoke()
                            if title.cget("text") != "Display · Base Attack" or "300 → 320 (+20 displayed difference)" not in detail.cget("text"):
                                raise CompanionError("Display comparison card missing")
                        if model.effect_path is not None or model.bundle:
                            for _ in range(len(model.cards)):
                                if title.cget("text")=="Swap effect · Example gold":
                                    break
                                next_button.invoke()
                            if (title.cget("text")!="Swap effect · Example gold" or
                                    "Displayed difference: -0.8 percentage points" not in detail.cget("text")):
                                raise CompanionError("Effect display comparison missing")
                        if model.forge_path is not None:
                            for text_label,expected in (("Forge · a","Fits declared budget and reserves"),
                                                        ("Forge · b","Reserve shortfall: 1 example-material"),
                                                        ("Forge · b vs a","gold -200")):
                                for _ in range(len(model.cards)):
                                    if title.cget("text")==text_label:
                                        break
                                    next_button.invoke()
                                if title.cget("text")!=text_label or expected not in detail.cget("text"):
                                    raise CompanionError("Forge reserve card missing")
                        if model.loadout_path is not None:
                            for _ in range(len(model.cards)):
                                if title.cget("text")=="Capacity · onmyo":
                                    break
                                next_button.invoke()
                            if title.cget("text")!="Capacity · onmyo" or "example-talisman 3 → 2; 1 capacity remaining" not in detail.cget("text"):
                                raise CompanionError("Jutsu capacity option missing")
                        if model.skill_path is not None:
                            for text_label,expected in (("Skills · goal-move","2 declared unlock steps"),
                                                        ("Skill step 1 · route-a","2 points from example-weapon"),
                                                        ("Skill budget · example-weapon","3 of 3 declared points spent; 0 remaining"),
                                                        ("Command · example-high-command","declared unlearned")):
                                for _ in range(len(model.cards)):
                                    if title.cget("text")==text_label:
                                        break
                                    next_button.invoke()
                                if title.cget("text")!=text_label or expected not in detail.cget("text"):
                                    raise CompanionError("Skill route card missing")
                        if model.gear_path is not None:
                            for text_label,expected in (("Swap tier · example-set (1)","estimated-loss"),
                                                        ("Swap · Agility estimate","B → C; estimated-worse"),
                                                        ("Swap weight · 70%","Headroom: 2 → -1"),
                                                        ("Set tier · example-set (1)","estimated-active")):
                                for _ in range(len(model.cards)):
                                    if title.cget("text")==text_label:
                                        break
                                    next_button.invoke()
                                if title.cget("text")!=text_label or expected not in detail.cget("text"):
                                    raise CompanionError("Gear context card missing")
                        if test_reload is None or reload_button is None:
                            raise CompanionError("Capture test fixture unavailable")
                        if model.skill_path is not None:
                            test_reload("skill")
                            reload_button.invoke()
                            if title.cget("text")!="Capture withheld" or len(model.cards)!=1:
                                raise CompanionError("Invalid skill plan did not clear advice")
                            test_reload("restore")
                            reload_button.invoke()
                            if not any(c.title=="Skills · goal-move" for c in model.cards):
                                raise CompanionError("Restored skill plan did not restore advice")
                        if model.gear_path is not None:
                            test_reload("gear")
                            reload_button.invoke()
                            if title.cget("text")!="Capture withheld" or len(model.cards)!=1:
                                raise CompanionError("Invalid gear context did not clear advice")
                            test_reload("restore")
                            reload_button.invoke()
                            if not any(c.title=="Swap · Agility estimate" for c in model.cards):
                                raise CompanionError("Restored gear context did not restore advice")
                        if model.effect_path is not None or model.bundle:
                            test_reload("effects")
                            reload_button.invoke()
                            if title.cget("text")!="Capture withheld" or len(model.cards)!=1:
                                raise CompanionError("Invalid effect evidence did not clear advice")
                            test_reload("restore")
                            reload_button.invoke()
                            if not any(c.title=="Swap effect · Example gold" for c in model.cards):
                                raise CompanionError("Restored effect evidence did not restore comparison")
                        if model.auxiliary_path is not None:
                            for failure in ("auxiliary", "auxiliary-invalid"):
                                test_reload(failure)
                                reload_button.invoke()
                                if title.cget("text")!="Capture withheld" or len(model.cards)!=1:
                                    raise CompanionError("Invalid auxiliary inventory did not clear capture")
                                test_reload("restore")
                                reload_button.invoke()
                                if not any(c.title=="Soul Cores · carried" for c in model.cards):
                                    raise CompanionError("Restored auxiliary inventory did not restore cards")
                        test_reload(False)
                        reload_button.invoke()
                        if title.cget("text")!="Capture withheld" or model.card.pose is not Pose.ALERT or len(model.cards)!=1:
                            raise CompanionError("Invalid input did not clear advice")
                        test_reload(True)
                        reload_button.invoke()
                        if title.cget("text")!=("Inventory capture evidence" if model.bundle else "Local inventory") or "Revision 2" not in detail.cget("text"):
                            raise CompanionError("Valid newer capture did not restore cards")
                        if model.auxiliary_path is not None:
                            for _ in range(len(model.cards)):
                                if title.cget("text")=="Soul Cores · carried":
                                    break
                                next_button.invoke()
                            if "2 declared rows; declared count matches" not in detail.cget("text"):
                                raise CompanionError("Auxiliary inventory newer revision did not replace cards")
                    motion_button.invoke()
                    if motion.get() or timer is not None:
                        raise CompanionError("Animation did not stop")
                    pin_button.invoke()
                    root.update_idletasks()
                    if not pin.get() or not bool(root.attributes("-topmost")):
                        raise CompanionError("Pin opt-in failed")
                    pin_button.invoke()
                    root.update_idletasks()
                    if pin.get() or bool(root.attributes("-topmost")):
                        raise CompanionError("Pin opt-out failed")
                    result.update(status="pass", fixture=("manual-capture-bundle-native-window" if model.bundle else "manual-capture-native-window") if capture_mode else "synthetic-native-window", poses=len(images),
                                  live_verified=False, read_bytes=0)
                except Exception as exc:
                    failed.append(exc)
                finally:
                    close()
            root.after(200, check)
        root.mainloop()
    except tk.TclError as exc:
        raise CompanionError("Native companion could not start") from exc
    finally:
        if not closed:
            try:
                root.destroy()
            except tk.TclError:
                pass
    if failed:
        raise CompanionError("Native companion self-test failed: " + type(failed[0]).__name__) from failed[0]
    if self_test and not result:
        raise CompanionError("Native companion self-test exited early")
    return result or {"status": "closed", "fixture": ("manual-capture-bundle-native-window" if model.bundle else "manual-capture-native-window") if capture_mode else "synthetic-native-window",
                      "live_verified": False, "read_bytes": 0}


def self_test_capture(*,bundle=False):
    """Create only ephemeral synthetic manual schema and exercise real GUI reload."""
    import json
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from dataclasses import replace
    from inventory import Source, Observation
    from inventory_capture import template as capture_template
    from auxiliary_inventory import template as auxiliary_template, CORE_FIELDS, SCROLL_FIELDS
    from build_brief import brief_fixture
    from gear_compare import compare_fixture
    from item_display_stats import template as display_template
    from gear_context import template as gear_template
    from effect_catalogue import template as effect_template
    from forge_recipe import example_forge
    from skill_plan import example_plan
    with TemporaryDirectory() as folder:
        path=Path(folder)/"capture.json"
        profile_path=Path(folder)/"profile.json"
        loadout_path=Path(folder)/"loadout.json"
        progress_path=Path(folder)/"progress.json"
        display_path=Path(folder)/"display.json"
        forge_path=Path(folder)/"forge.json"
        skill_path=Path(folder)/"skills.json"
        gear_path=Path(folder)/"gear-context.json"
        effect_path=Path(folder)/"effects.json"
        auxiliary_path=Path(folder)/"auxiliary.json"
        _,skills=example_plan()
        _,_,budget,progress=brief_fixture()
        snap,profile,slot,candidate=compare_fixture()
        observed_effects=((("Example gold","+3.4%"),("Example Ki","+5.5%")),
                          (("Example Ki","+5.5%"),("Example gold","+2.6%")))
        snap=replace(snap,items=tuple(replace(item,familiarity=Observation.observed(fam),
                    effects=Observation.observed(tuple(name+" "+value for name,value in effects)))
                    for item,fam,effects in zip(snap.items,(100,0),observed_effects)))
        stamp=replace(snap.before,source=Source.MANUAL)
        def write_revision(n):
            new=replace(stamp,revision=n)
            captured=replace(snap,before=new,after=new)
            document=captured.to_dict()
            if bundle:
                document=capture_template(captured)
                stock=document["stock"]
                for item in captured.items:
                    stock["gear_locations"][item.instance_id]=Observation.observed("carried").to_dict()
                for loc in ("carried","storehouse"):
                    for kind in ("gear","stacks"):
                        count=len(captured.items) if loc=="carried" and kind=="gear" else 0
                        stock["locations"][loc][kind]={"coverage":"complete","independent_record_count":Observation.observed(count).to_dict()}
            effects=effect_template(captured)
            for item,values in zip(captured.items,observed_effects):
                for row,(name,value) in zip(effects["rows"][item.instance_id],values):
                    row["observation"]=Observation.observed({"name":name,"display_value":value,"code":None,"order":None}).to_dict()
            if bundle:
                document["effects"]=effects
            else:
                effect_path.write_text(json.dumps(effects),encoding="utf-8")
            path.write_text(json.dumps(document),encoding="utf-8")
            if bundle:
                auxiliary=auxiliary_template(document)
                known=lambda value: Observation.observed(value).to_dict()
                missing=lambda: Observation.missing().to_dict()
                auxiliary["soul_cores"]=[
                    {"instance_id":f"example-core-{i}", "location":known("carried"),
                     **{field:missing() for field in CORE_FIELDS},
                     "name":known("Example core"),"purified":known(True)}
                    for i in range(n)]
                auxiliary["picture_scrolls"]=[
                    {"instance_id":"example-scroll","name":known("Example scroll"),
                     **{field:missing() for field in SCROLL_FIELDS if field!="name"},
                     "cleared":known(True)}]
                for scope,count in (("carried-cores",n),("scroll-list",1)):
                    auxiliary["scopes"][scope]={"coverage":"complete","independent_record_count":known(count)}
                auxiliary["equipped_scroll"]=known("example-scroll")
                auxiliary_path.write_text(json.dumps(auxiliary),encoding="utf-8")
            display=display_template(captured)
            for item,context,value in zip(captured.items,("equipped","comparison-candidate"),(300,320)):
                display["items"][item.instance_id]["display_context"]=Observation.observed(context).to_dict()
                display["items"][item.instance_id]["numbers"]={"base_attack":Observation.observed(value).to_dict()}
            display_path.write_text(json.dumps(display),encoding="utf-8")
            gear=gear_template(captured,(slot,candidate))
            gear.update(set_tiers=["named-set|example-set|1"],set_reducers=[i.instance_id+"|false" for i in captured.items],
                        weight_before="68000|68000|100000|100000|false",weight_after="71000|71000|100000|100000|false")
            gear_path.write_text(json.dumps(gear),encoding="utf-8")
            _,quote=example_forge()
            a=replace(quote,stamp=new,count=2,variant_id="a")
            b=replace(a,variant_id="b",costs=Observation.observed((
                replace(a.costs.value[0],amount=Observation.observed(400)),
                replace(a.costs.value[1],amount=Observation.observed(3)))))
            forge_path.write_text(json.dumps({"forge_options_schema_version":1,
                                  "previews":[a.to_dict(),b.to_dict()]}),encoding="utf-8")
            for p,obj in ((profile_path,profile),(loadout_path,budget),(progress_path,progress),(skill_path,skills)):
                p.write_text(json.dumps(replace(obj,stamp=new).to_dict()),encoding="utf-8")
        write_revision(1)
        def mutate(valid):
            if valid=="skill": skill_path.write_text("null",encoding="utf-8")
            elif valid=="gear": gear_path.write_text("null",encoding="utf-8")
            elif valid=="effects":
                if bundle:
                    broken=json.loads(path.read_text(encoding="utf-8"));broken["effects"]=None
                    path.write_text(json.dumps(broken),encoding="utf-8")
                else: effect_path.write_text("null",encoding="utf-8")
            elif valid=="auxiliary":
                broken=json.loads(auxiliary_path.read_text(encoding="utf-8"))
                broken["equipped_scroll"]=Observation.observed(None).to_dict()
                auxiliary_path.write_text(json.dumps(broken),encoding="utf-8")
            elif valid=="auxiliary-invalid": auxiliary_path.write_text("null",encoding="utf-8")
            elif valid=="restore": write_revision(1)
            elif valid: write_revision(2)
            else: forge_path.write_text("null",encoding="utf-8")
        return launch_companion(self_test=True,model=CaptureModel(path,profile_path,loadout_path,progress_path,comparison=(slot,candidate),bundle=bundle,display_path=display_path,forge_path=forge_path,skill_path=skill_path,gear_path=gear_path,effect_path=None if bundle else effect_path,auxiliary_path=auxiliary_path if bundle else None),test_reload=mutate)
