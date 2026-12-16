import pytest

from issueops.tools.bug_detectors import detect_last_item_index
from tests.fake_github import ORIGINAL


@pytest.mark.parametrize('content,context', [
    ('x = "items[len(items)]"', 'last item IndexError'),
    ('def f(items, len):\n    return items[len(items)]\n', 'last item IndexError'),
    ('def f(items):\n    return items[len(items)]\n', 'unrelated failure'),
    ('def f(items):\n    return items[len(other)]\n', 'last item IndexError'),
    ('def f(items):\n    return items[len(items)]\ndef g(items):\n    return items[len(items)]\n', 'last item IndexError'),
])
def test_detector_rejects_ungrounded_cases(content, context):
    assert detect_last_item_index(content, 'app.py', context) is None


def test_detector_is_grounded_in_actual_ast():
    match = detect_last_item_index(ORIGINAL, 'app.py', 'last element IndexError')
    assert match.find_snippet == 'items[len(items)]'
    assert match.replace_with == 'items[-1]'


