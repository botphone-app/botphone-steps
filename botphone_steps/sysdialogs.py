"""Known Android system permission dialogs: closed with Back in step lists, answered
"Don't allow" in live commands.

After a fresh app start, Android can put its own permission question over the app (Android 13+: "Allow <app> to send
you notifications?"). It is not the app's screen, so wait_for_screen stood waiting behind it and the run stopped.

The rule, in one place for saved runs (the sandbox parent) and live commands (POST /phones/{name}/do):
- only Android's permission controller (GrantPermissionsActivity of the packages below) counts as a known system
  dialog; any other screen is left to the list's own on_unexpected rules;
- step lists (the sandbox parent) press Back (back: no answer is saved, nothing denied); live commands tap the deny button ("Don't allow" / "Deny", by resource id first; deny). Never Allow: no
  "allow" button is ever looked for, and a live dialog without a deny button is left alone;
- on by default; a step list turns it off with on_unexpected.system_dialogs: false, a live command with
  system_dialogs: false;
- every answer is recorded: a run warning and its count (saved runs), an audit row (live).
The trusted side does it: the task's code only asks (ctx.phone.deny_dialog); it never chooses what gets tapped.
"""
PACKAGES = ("com.google.android.permissioncontroller", "com.android.permissioncontroller",
            "com.google.android.packageinstaller", "com.android.packageinstaller")
ACTIVITY = "GrantPermissionsActivity"
DENY_IDS = ("permission_deny_button", "permission_deny_and_dont_ask_again_button")
DENY_TEXTS = ("Don't allow", "Don\u2019t allow", "Deny", "DENY", "Don't Allow", "Don\u2019t Allow")


def is_dialog(focus: str) -> bool:
    """Is Android's permission question in front? (focus = the window, package/activity)"""
    f = focus or ""
    return any(p + "/" in f for p in PACKAGES) and ACTIVITY in f


def deny_button(nodes):
    """The deny button of the dialog on screen, or None. By resource id of the permission controller first, then by
    its exact text; never a node whose id or text says allow."""
    def rid(n):
        return (getattr(n, "resource_id", "") or "")

    def pkg_ok(n):
        r = rid(n)
        return any(r.startswith(p + ":id/") for p in PACKAGES)
    for want in DENY_IDS:
        for n in nodes:
            if pkg_ok(n) and rid(n).split(":id/")[-1] == want:
                return n
    for n in nodes:
        t = (getattr(n, "text", "") or "").strip()
        if t in DENY_TEXTS and "allow_button" not in rid(n) and (not rid(n) or pkg_ok(n)):
            return n
    return None


def deny(focus: str, nodes, tap) -> dict:
    """If a known system permission dialog is in front: tap its deny button. -> {what, button} or {}."""
    if not is_dialog(focus):
        return {}
    n = deny_button(nodes)
    if n is None:
        return {}
    q = [m for m in nodes if rid_tail(m) == "permission_message" and (getattr(m, "text", "") or "").strip()]
    tap(*n.center)
    return {"what": "Android permission dialog", "question": (q[0].text.strip()[:160] if q else ""),
            "button": ((getattr(n, "text", "") or "").strip() or rid_tail(n))[:40], "answer": "deny"}


def back(focus: str, nodes, press_back) -> dict:
    """Step lists without their own rule answer
    a known system permission dialog with Back, which closes the question without saving an answer. -> {what, button,
    answer: "back"} or {}."""
    if not is_dialog(focus):
        return {}
    q = [m for m in nodes if rid_tail(m) == "permission_message" and (getattr(m, "text", "") or "").strip()]
    press_back()
    return {"what": "Android permission dialog", "question": (q[0].text.strip()[:160] if q else ""),
            "button": "Back", "answer": "back"}


def rid_tail(n) -> str:
    return (getattr(n, "resource_id", "") or "").split(":id/")[-1]
