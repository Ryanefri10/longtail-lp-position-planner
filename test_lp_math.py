"""Unit tests for lp_math.py. Run: python3 -m unittest test_lp_math -v"""

import math
import unittest

from lp_math import (estimate_fees, hodl_value, in_range,
                     liquidity_from_capital, plan, position_amounts,
                     position_value)


class TestClmmMath(unittest.TestCase):
    def test_liquidity_roundtrip(self):
        # A position built from $10,000 must be worth $10,000 at p0.
        L = liquidity_from_capital(10_000, 60.0, 50.0, 70.0)
        self.assertAlmostEqual(position_value(L, 60.0, 50.0, 70.0), 10_000, places=4)

    def test_full_range_matches_classic_amm_il(self):
        # A very wide range behaves like a classic constant-product AMM:
        # at 2x price the impermanent loss is ~ -5.72% of the HODL value
        # (2*sqrt(2)/(1+2) - 1).
        L = liquidity_from_capital(10_000, 100.0, 0.01, 1_000_000.0)
        x0, y0 = position_amounts(L, 100.0, 0.01, 1_000_000.0)
        v = position_value(L, 200.0, 0.01, 1_000_000.0)
        h = hodl_value(x0, y0, 200.0)
        il_pct = (v - h) / h * 100
        self.assertAlmostEqual(il_pct, -5.72, delta=0.15)

    def test_out_of_range_all_quote_above(self):
        L = liquidity_from_capital(10_000, 60.0, 50.0, 70.0)
        x, y = position_amounts(L, 100.0, 50.0, 70.0)
        self.assertEqual(x, 0.0)
        self.assertGreater(y, 0.0)

    def test_out_of_range_all_base_below(self):
        L = liquidity_from_capital(10_000, 60.0, 50.0, 70.0)
        x, y = position_amounts(L, 10.0, 50.0, 70.0)
        self.assertEqual(y, 0.0)
        self.assertGreater(x, 0.0)

    def test_il_is_zero_when_price_unchanged(self):
        L = liquidity_from_capital(10_000, 60.0, 50.0, 70.0)
        x0, y0 = position_amounts(L, 60.0, 50.0, 70.0)
        v = position_value(L, 60.0, 50.0, 70.0)
        self.assertAlmostEqual(v - hodl_value(x0, y0, 60.0), 0.0, places=6)

    def test_il_always_non_positive(self):
        L = liquidity_from_capital(10_000, 60.0, 40.0, 90.0)
        x0, y0 = position_amounts(L, 60.0, 40.0, 90.0)
        for p in [20.0, 30.0, 45.0, 60.0, 80.0, 120.0, 200.0]:
            v = position_value(L, p, 40.0, 90.0)
            self.assertLessEqual(v - hodl_value(x0, y0, p), 1e-6)

    def test_narrower_range_more_il(self):
        # Same capital, same price move: a tighter range loses more vs HODL.
        for lo, hi in [(50.0, 70.0), (30.0, 120.0)]:
            pass
        L_tight = liquidity_from_capital(10_000, 60.0, 55.0, 65.0)
        L_wide = liquidity_from_capital(10_000, 60.0, 30.0, 120.0)
        xt, yt = position_amounts(L_tight, 60.0, 55.0, 65.0)
        xw, yw = position_amounts(L_wide, 60.0, 30.0, 120.0)
        il_tight = position_value(L_tight, 90.0, 55.0, 65.0) - hodl_value(xt, yt, 90.0)
        il_wide = position_value(L_wide, 90.0, 30.0, 120.0) - hodl_value(xw, yw, 90.0)
        self.assertLess(il_tight, il_wide)

    def test_fees_scale_linearly(self):
        f1 = estimate_fees(10_000, 1_000_000, 2_000_000, 0.0025, 30)
        f2 = estimate_fees(10_000, 1_000_000, 2_000_000, 0.0025, 60)
        self.assertAlmostEqual(f2, 2 * f1, places=6)
        # share = 1% of pool; daily pool fees = 2,000,000 * 0.25% = 5,000
        # your daily fees = 50; 30 days = 1,500
        self.assertAlmostEqual(f1, 1500.0, places=6)

    def test_fees_zero_without_volume_or_tvl(self):
        self.assertEqual(estimate_fees(10_000, 0, 2_000_000, 0.0025, 30), 0.0)
        self.assertEqual(estimate_fees(10_000, 1_000_000, 0, 0.0025, 30), 0.0)

    def test_plan_structure_and_expected(self):
        res = plan(10_000, 60.0, 50.0, 70.0, 2_000_000, 1_000_000,
                   0.0025, 30, expected_change=0.0)
        self.assertEqual(len(res["scenarios"]), 8)
        self.assertEqual(res["expected"]["price_change_pct"], 0.0)
        self.assertEqual(res["expected"]["il_usd"], 0.0)
        self.assertAlmostEqual(res["expected"]["fees_usd"], 1500.0, places=2)
        self.assertGreater(res["fee_apr_pct"], 0)
        self.assertEqual(res["capital_usd"], 10_000)

    def test_plan_rejects_price_outside_range(self):
        with self.assertRaises(ValueError):
            plan(10_000, 80.0, 50.0, 70.0, 2_000_000, 1_000_000,
                 0.0025, 30)

    def test_in_range(self):
        self.assertTrue(in_range(60.0, 50.0, 70.0))
        self.assertTrue(in_range(50.0, 50.0, 70.0))
        self.assertFalse(in_range(71.0, 50.0, 70.0))


if __name__ == "__main__":
    unittest.main()
