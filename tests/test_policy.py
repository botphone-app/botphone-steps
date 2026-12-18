"""The commit vocabulary: the public list, and the private extension file."""
import json
import re

import pytest

from botphone_steps import policy


def test_the_public_vocabulary_is_the_default():
    en, zh = policy.commit_vocabulary(environ={})
    assert en == "|".join(policy.COMMIT_WORDS_EN)
    assert zh == "(" + "|".join(policy.COMMIT_WORDS_ZH) + ")"


def test_a_policy_file_only_adds_words(tmp_path):
    f = tmp_path / "policy.json"
    f.write_text(json.dumps({"commit_words_en": ["tip", "send", "check in"], "commit_words_zh": ["\u6253\u8d4f"]}))
    en, zh = policy.commit_vocabulary(path=str(f))
    assert en.startswith("|".join(policy.COMMIT_WORDS_EN)) and en.endswith("|tip|check in")
    assert zh.endswith("|\u6253\u8d4f)")
    assert re.compile("(?i)(%s)" % en).search("TIP")


@pytest.mark.parametrize("body", [
    "not json", '["a"]', '{"other": []}', '{"commit_words_en": "send"}', '{"commit_words_en": [1]}',
    '{"commit_words_en": [""]}', '{"commit_words_zh": ["' + "x" * 41 + '"]}',
])
def test_a_bad_policy_file_fails_closed(tmp_path, body):
    f = tmp_path / "policy.json"
    f.write_text(body)
    with pytest.raises(policy.PolicyError):
        policy.commit_vocabulary(path=str(f))


def test_a_missing_policy_file_fails_closed(tmp_path):
    with pytest.raises(policy.PolicyError):
        policy.commit_vocabulary(path=str(tmp_path / "nope.json"))
