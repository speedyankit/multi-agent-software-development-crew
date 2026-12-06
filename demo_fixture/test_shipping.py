import unittest

from shipping import shipping_fee


class ShippingFeeTests(unittest.TestCase):
    def test_below_threshold(self):
        self.assertEqual(shipping_fee(4999), 499)

    def test_at_threshold(self):
        self.assertEqual(shipping_fee(5000), 0)

    def test_above_threshold(self):
        self.assertEqual(shipping_fee(5001), 0)
