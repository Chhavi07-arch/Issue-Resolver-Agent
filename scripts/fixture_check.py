"""Approved local deterministic fixture only; never execute arbitrary remote source."""
import unittest


def before(items):
    return items[len(items)]


def after(items):
    return items[-1]


class FixtureBehavior(unittest.TestCase):
    def test_bug_reproduced(self):
        with self.assertRaises(IndexError):
            before([10, 20, 30])

    def test_proposed_fix_behavior(self):
        self.assertEqual(after([10, 20, 30]), 30)
        self.assertEqual(after([10]), 10)
        with self.assertRaises(IndexError):
            after([])


if __name__ == '__main__':
    unittest.main(verbosity=2)
