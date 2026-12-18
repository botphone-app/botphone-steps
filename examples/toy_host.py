"""A toy host: compiles a small step list and runs it in the sandbox child against an in-memory phone.

A real host talks to a phone and checks every call; this one only shows the protocol. Run it from the repository root:

    python3 examples/toy_host.py
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from botphone_steps import check, convert  # noqa: E402

PKG = "com.example.toyapp"
CHILD = os.path.join(ROOT, "botphone_steps", "child.py")

SCREENS = {
    "home": {"activity": "ui.MainActivity", "nodes": [{"id": "tab_albums", "text": "Albums", "go": "albums"}]},
    "albums": {"activity": "ui.AlbumsActivity", "nodes": [{"id": "album_row", "text": "Holiday", "go": "album"},
                                                          {"id": "album_row", "text": "Garden"}]},
    "album": {"activity": "ui.AlbumActivity", "nodes": [{"id": "title", "text": "Holiday"}]},
}

STEP_LIST = {
    "app": PKG, "launch": PKG + "/" + PKG + ".ui.MainActivity", "first_screen": "MainActivity",
    "goal": "Open the album named Holiday in a made-up gallery app",
    "intent": {"goal": "Open one album of a made-up app so the shortcut can be tried without a real phone",
               "success": "the album screen is open", "steps": ["open the app", "open the Albums tab", "open the album"]},
    "steps": [
        {"do": "start", "intent": "open the app from Home"},
        {"do": "screen_wait", "screen": "MainActivity", "intent": "wait for the home screen"},
        {"do": "screen_tap", "target": {"id": "tab_albums", "text": "Albums"}, "intent": "open the Albums tab"},
        {"do": "screen_wait", "screen": "AlbumsActivity", "intent": "wait for the album list"},
        {"do": "screen_tap", "target": {"id": "album_row", "text": "Holiday"}, "intent": "open the Holiday album"},
        {"do": "screen_wait", "screen": "AlbumActivity", "intent": "wait for the album"},
    ],
    "success": {"end_screen": "AlbumActivity"},
}


class ToyPhone:
    def __init__(self):
        self.screen, self.taps = None, []

    def focus(self):
        if self.screen is None:
            return ""
        return "%s/%s.%s" % (PKG, PKG, SCREENS[self.screen]["activity"])

    def nodes(self):
        if self.screen is None:
            return []
        out = []
        for i, n in enumerate(SCREENS[self.screen]["nodes"]):
            y = 100 + 120 * i
            out.append({"id": PKG + ":id/" + n["id"], "text": n.get("text", ""), "desc": "", "clickable": True,
                        "bounds": [0, y, 1080, y + 100]})
        return out

    def tap(self, x, y):
        for spec, node in zip(SCREENS[self.screen]["nodes"], self.nodes()):
            b = node["bounds"]
            if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                self.taps.append(spec["id"])
                self.screen = spec.get("go", self.screen)
                return


def serve(job, phone):
    """Start the child, answer its calls, return (how it ended, the top-level steps it reported)."""
    p = subprocess.Popen([sys.executable, "-I", "-S", CHILD], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env={}, text=True)
    p.stdin.write(json.dumps(job) + "\n")
    p.stdin.flush()
    seen = []
    for line in p.stdout:
        msg = json.loads(line)
        if "end" in msg:
            p.wait(timeout=10)
            return msg, seen
        name, args, answer = msg["call"], msg["args"], {"ok": None}
        if name == "nodes":
            answer = {"ok": phone.nodes()}
        elif name == "focus":
            answer = {"ok": phone.focus()}
        elif name == "tap":
            phone.tap(*args)
        elif name == "start":
            phone.screen = "home"
        elif name == "step":
            seen.append(args[0])
        elif name == "time_left":
            answer = {"ok": 3600.0}
        elif name in ("turn", "deny_dialog", "side_effect"):
            answer = {"ok": False}
        elif name not in ("sleep", "check", "warn", "count", "keep", "back", "key", "stop", "swipe", "screen_sig"):
            answer = {"error": "the toy host does not do " + name}
        p.stdin.write(json.dumps(answer) + "\n")
        p.stdin.flush()
    return {"end": "closed"}, seen


def main():
    out = convert.convert_steps(STEP_LIST, "toy_task", "Toy", by="toy-host", drafted_at=1.0)
    code, screens, task = out["files"]["steps.py"], out["screens"], out["task"]
    print("the gate:", check.check_steps(code, screens, task)["problems"] or "no problems")
    phone = ToyPhone()
    end, steps = serve({"code": code, "S": screens, "T": task, "cpu_s": 20, "inputs": []}, phone)
    print("ended:", end, "| steps:", steps, "| taps:", phone.taps, "| screen:", phone.screen)
    return 0 if end.get("end") == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
