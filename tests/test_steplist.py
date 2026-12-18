"""Step list validation and compilation."""
import copy

import pytest

from botphone_steps import convert, steplist


def problems(lst):
    with pytest.raises(steplist.StepListError) as e:
        steplist.validate(lst)
    return " | ".join(e.value.problems)


def test_a_valid_list_normalizes(step_list):
    norm = steplist.validate(step_list)
    assert norm["app"] == "com.example.toyapp"


def test_a_list_must_start_with_start_and_end_with_a_success_check(step_list):
    no_start = dict(step_list, steps=step_list["steps"][1:])
    assert "start" in problems(no_start)
    no_success = {k: v for k, v in step_list.items() if k != "success"}
    assert "success" in problems(no_success)


def test_unknown_steps_and_keys_are_refused(step_list):
    bad = copy.deepcopy(step_list)
    bad["steps"].append({"do": "shell", "cmd": "id", "intent": "nope"})
    assert "steps[6]" in problems(bad)
    bad = copy.deepcopy(step_list)
    bad["steps"][2]["surprise"] = 1
    assert problems(bad)


def test_every_step_needs_an_intent(step_list):
    bad = copy.deepcopy(step_list)
    del bad["steps"][1]["intent"]
    assert "intent" in problems(bad)


def test_the_app_must_be_a_package_name(step_list):
    assert problems(dict(step_list, app="not a package"))


def test_compiling_is_deterministic(step_list):
    a = convert.convert_steps(copy.deepcopy(step_list), "t", "T", by="x", drafted_at=1.0)
    b = convert.convert_steps(copy.deepcopy(step_list), "t", "T", by="x", drafted_at=1.0)
    assert a["files"] == b["files"] and a["plan_sha"] == b["plan_sha"]


def test_the_compiled_code_names_screens_through_screens_json(compiled):
    code = compiled["files"]["steps.py"]
    assert 'S["screens"]["mainactivity"]' in code and 'start_app(ctx, S["launch"]' in code
    assert compiled["screens"]["ids"]["tab_albums"].endswith("tab_albums")


def test_a_step_with_a_side_effect_is_recognised():
    from botphone_steps import sidefx
    assert sidefx.step_side_effect({"do": "tap", "id": "btn_send"})
    assert sidefx.step_side_effect({"do": "screen_tap", "side_effect": True})
    assert not sidefx.step_side_effect({"do": "tap", "id": "tab_albums", "text": "Albums"})
