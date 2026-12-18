"""The static gate: what a steps.py may and may not do."""
import pytest

from botphone_steps import check


def problems(compiled, code):
    return check.check_steps(code, compiled["screens"], compiled["task"])["problems"]


def with_line(compiled, line):
    """The compiled code with one more statement right after the fixed starting point."""
    code = compiled["files"]["steps.py"]
    return code.replace("fresh=True)\n", "fresh=True)\n    " + line + "\n", 1)


def test_the_compiled_toy_shortcut_passes(compiled):
    assert check.check_steps(compiled["files"]["steps.py"], compiled["screens"], compiled["task"])["ok"]


@pytest.mark.parametrize("line", [
    "import os",
    "eval('1')",
    "exec('1')",
    "x = open('/etc/passwd')",
    "x = getattr(ctx, 'phone')",
    "x = __import__('os')",
    "x = ctx.__class__",
    "x = (lambda: 1)()",
    "x = f'{1}'",
    "x = [i for i in range(3)]",
    "while True:\n        pass",
    "try:\n        pass\n    except Exception:\n        pass",
    "with ctx:\n        pass",
    "global y",
    "x = print('hi')",
])
def test_code_off_the_allowlist_is_refused(compiled, line):
    assert problems(compiled, with_line(compiled, line)), line


def test_deleting_and_uninstalling_are_refused(compiled):
    assert problems(compiled, with_line(compiled, "ctx.warn('please delete the account')"))
    assert problems(compiled, with_line(compiled, "ctx.phone.start('pm uninstall x')"))


def test_typing_into_a_password_like_field_is_refused(compiled):
    code = with_line(compiled, "type_input(ctx, 'album', 'password_field')")
    found = problems(compiled, code)
    assert found, "typing into a password field must not pass"


def test_keys_outside_the_allowed_list_are_refused(compiled):
    assert problems(compiled, with_line(compiled, "ctx.phone.key('KEYCODE_POWER')"))
    assert not problems(compiled, with_line(compiled, "ctx.phone.key('KEYCODE_BACK')"))


def test_the_package_may_only_start_its_own_app(compiled):
    assert problems(compiled, with_line(compiled, "ctx.phone.start('com.other.app/.Main')"))


def test_oversized_code_is_refused(compiled):
    big = compiled["files"]["steps.py"] + "\n# " + "x" * check.MAX_BYTES
    assert problems(compiled, big)


def test_commit_like_buttons():
    assert check.commit_like("com.example:id/btn_send", "", "")
    assert check.commit_like("", "Pay now", "")
    assert check.commit_like("", "", "Delete")
    assert check.commit_like("", "\u53d1\u9001", "")
    assert not check.commit_like("com.example:id/title", "Holiday", "")
    assert not check.commit_like("", "The word send inside a long post body that is clearly not a button at all", "")
