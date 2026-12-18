"""The sandbox child, driven by the toy host."""
import json
import os
import subprocess
import sys

import toy_host


def run(compiled, code=None, screens=None):
    phone = toy_host.ToyPhone()
    job = {"code": code or compiled["files"]["steps.py"], "S": screens or compiled["screens"], "T": compiled["task"],
           "cpu_s": 20, "inputs": []}
    end, steps = toy_host.serve(job, phone)
    return end, steps, phone


def test_the_toy_shortcut_runs_to_its_end_screen(compiled):
    end, steps, phone = run(compiled)
    assert end == {"end": "ok"}
    assert steps == [0, 1, 2, 3, 4, 5]
    assert phone.taps == ["tab_albums", "album_row"] and phone.screen == "album"


def test_a_missing_element_ends_the_run_as_stuck(compiled):
    toy_host.SCREENS["albums"]["nodes"][0]["text"] = "Not there"
    try:
        end, _, phone = run(compiled)
    finally:
        toy_host.SCREENS["albums"]["nodes"][0]["text"] = "Holiday"
    assert end["end"] == "stuck" and phone.screen == "albums"


def test_the_child_runs_the_gate_again_and_refuses_bad_code(compiled):
    code = compiled["files"]["steps.py"].replace("def run(ctx):\n", "def run(ctx):\n    x = open('/etc/passwd')\n", 1)
    end, steps, _ = run(compiled, code=code)
    assert end["end"] == "refused" and steps == []


def test_the_child_starts_with_a_locked_down_environment(compiled):
    """The child is launched with -I -S and an empty environment, and replies on stdout only."""
    p = subprocess.run([sys.executable, "-I", "-S", toy_host.CHILD], input=json.dumps(
        {"code": "def run(ctx):\n    pass\n", "S": {}, "T": {}, "cpu_s": 5}) + "\n", capture_output=True, text=True,
        env={}, timeout=30)
    last = json.loads(p.stdout.strip().splitlines()[-1])
    assert "end" in last
    assert p.stdout.count("\n") == len(p.stdout.strip().splitlines())


def test_the_main_example_exits_zero():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = subprocess.run([sys.executable, os.path.join(root, "examples", "toy_host.py")], capture_output=True, text=True,
                       timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
