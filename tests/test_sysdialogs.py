"""Android's permission dialogs: Back in step lists, Don't allow in live commands, never Allow."""
from types import SimpleNamespace as N

from botphone_steps import sysdialogs as SD

FOCUS = "com.google.android.permissioncontroller/com.android.permissioncontroller.permission.ui.GrantPermissionsActivity"
PC = "com.android.permissioncontroller:id/"


def node(rid, text, b):
    return N(resource_id=rid, text=text, desc="", bounds=b, center=((b[0] + b[2]) // 2, (b[1] + b[3]) // 2))


def dialog():
    return [node(PC + "permission_message", "Allow Toy to send you notifications?", (60, 900, 1020, 1000)),
            node(PC + "permission_allow_button", "Allow", (60, 1100, 1020, 1200)),
            node(PC + "permission_deny_button", "Don\u2019t allow", (60, 1250, 1020, 1350))]


def test_only_the_deny_button_of_androids_dialog_is_ever_tapped():
    taps = []
    got = SD.deny(FOCUS, dialog(), lambda x, y: taps.append((x, y)))
    assert taps == [(540, 1300)] and got["answer"] == "deny" and "notifications" in got["question"]
    assert SD.deny("com.example.toyapp/.ui.MainActivity", dialog(), lambda *a: taps.append(a)) == {}
    assert SD.deny(FOCUS, dialog()[:2], lambda *a: taps.append(a)) == {} and len(taps) == 1
    assert SD.deny_button([node("com.example.toyapp:id/no", "Don't allow", (0, 0, 9, 9))]) is None


def test_step_lists_press_back_instead():
    pressed = []
    got = SD.back(FOCUS, dialog(), lambda: pressed.append("back"))
    assert pressed == ["back"] and got["answer"] == "back"
    assert SD.back("com.example.toyapp/.ui.MainActivity", dialog(), lambda: pressed.append("x")) == {}
