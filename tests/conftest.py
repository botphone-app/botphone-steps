import copy
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))

import toy_host  # noqa: E402

from botphone_steps import convert  # noqa: E402


@pytest.fixture
def step_list():
    return copy.deepcopy(toy_host.STEP_LIST)


@pytest.fixture
def compiled(step_list):
    return convert.convert_steps(step_list, "toy_task", "Toy", by="tests", drafted_at=1.0)
