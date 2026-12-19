import unittest
from token_accounting import counter, breakdown, delta


class ArithmeticTests(unittest.TestCase):
    def test_subsets_and_total(self):
        u = breakdown(counter(dict(input_tokens=100, cached_input_tokens=70, output_tokens=20, reasoning_output_tokens=12, total_tokens=999)))
        self.assertEqual(u['total_tokens'], 120)
        self.assertEqual(u['non_cached_input_tokens'], 30)
        self.assertEqual(u['cache_hit_percentage'], 70)
        self.assertEqual(u['reasoning_output_tokens'], 12)

    def test_invalid_and_missing(self):
        for u in ({}, {'input_tokens': -1, 'output_tokens': 2}, {'input_tokens': 1, 'output_tokens': 1, 'cached_input_tokens': 2}, {'input_tokens': True, 'output_tokens': 1}):
            self.assertIsNone(counter(u))

    def test_zero_and_reset(self):
        u = counter(dict(input_tokens=0, output_tokens=0))
        self.assertEqual(breakdown(u)['cache_hit_percentage'], 0)
        self.assertIsNone(delta(u, counter(dict(input_tokens=1, output_tokens=0))))
