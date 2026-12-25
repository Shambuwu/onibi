"""User-launched local companion preview. Never attaches to any game."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from gear_planner import planner_demo
from loadout_budget import loadout_demo
from progression import progression_demo
from companion_frames import FRAMES

class Pose(str, Enum):
    IDLE = "idle"
    HAPPY = "happy"
    THINKING = "thinking"
    ALERT = "alert"

@dataclass(frozen=True)
class Card:
    title: str
    detail: str
    pose: Pose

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

def launch_companion(*, self_test=False) -> dict:
    try:
        import tkinter as tk
    except ImportError as exc:
        raise CompanionError("Native UI toolkit is unavailable") from exc
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise CompanionError("Native desktop window is unavailable") from exc
    model = PreviewModel()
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
        tk.Label(panel, text="ONIBI  /  DEMO - NOT LIVE", bg="#171519",
                 fg="#e1bb79", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        body = tk.Frame(panel, bg="#171519")
        body.pack(fill="x", pady=6)
        art = tk.Label(body, bg="#171519", image=images["idle"][0], borderwidth=0)
        art.pack(side="left")
        content = tk.Frame(body, bg="#171519", width=220, height=124)
        content.pack(side="left", padx=(8, 0))
        content.pack_propagate(False)
        title = tk.Label(content, bg="#171519", fg="#f4e3c5", font=("Segoe UI", 13, "bold"),
                         wraplength=216, justify="left")
        title.pack(anchor="w")
        detail = tk.Label(content, bg="#171519", fg="#c8c0bb", font=("Segoe UI", 10),
                          wraplength=216, justify="left")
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
        next_button = tk.Button(controls, text="Next example", command=next_example,
                                bg="#765640", fg="#fff1df", relief="flat", padx=8)
        next_button.pack(side="left")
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
                    if model.card.pose is not Pose.HAPPY or title.cget("text") != model.card.title:
                        raise CompanionError("Example navigation failed")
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
                    result.update(status="pass", fixture="synthetic-native-window", poses=len(images),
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
    return result or {"status": "closed", "fixture": "synthetic-native-window",
                      "live_verified": False, "read_bytes": 0}
