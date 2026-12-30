"""숨은 신호 테스트. 실행: python -m unittest backend.core.test_blindspot"""
import unittest

import numpy as np
import pandas as pd

from backend.core.blindspot import find_blind_spots, hidden_signals
from backend.core.rules import find_rules

# 지어낸 고객 600명. 지금 잔액과 상관없이, 6개월 중 바닥을 찍은 적이 있는 고객에 부실이 몰려 있다 (50% / 4%)
rng = np.random.default_rng(0)
N = 600
DIPPED = rng.random(N) < 0.3
NOW = rng.uniform(50, 400, N).round(2)
POOL = pd.DataFrame({
    "loan_id": range(N), "balance_now": NOW, "balance_avg_6m": 200.0, "monthly_income": rng.uniform(50, 200, N).round(2),
    "monthly_payment": 20.0, "loan_amount": 500.0, "duration_months": 24, "risk": np.where(DIPPED, 0.5, 0.05),
    "balance_series": [[200.0, 5.0 if dip else 180.0, now] for dip, now in zip(DIPPED, NOW)], "transactions": [[]] * N,
    "default": (rng.random(N) < np.where(DIPPED, 0.5, 0.04)).astype(int)})


def play(pool, n=30):
    """지금 잔액만 보고 심사하는 플레이어."""
    return [{**c, "decision": "approve" if c["balance_now"] > 150 else "reject", "is_default": c["default"], "profit": 0}
            for c in pool.head(n).to_dict("records")]


class BlindSpotTest(unittest.TestCase):
    def test_finds_what_the_player_missed(self):
        history = play(POOL)
        spots = find_blind_spots(find_rules(history), history, POOL)
        self.assertEqual([s["kind"] for s in spots], ["trap", "missed"])
        for s in spots:
            self.assertEqual(s["status"], "valid")
            rate, other = (g["defaults"] / g["customers"] for g in (s["matched"], s["others"]))
            self.assertGreater(rate - other if s["kind"] == "trap" else other - rate, 0.25)
        trap = spots[0]
        self.assertEqual(trap["ai_rejected"], trap["matched"]["customers"])
        bad, good = trap["twins"]
        self.assertEqual((bad["is_default"], good["is_default"]), (True, False))
        self.assertLess(min(bad["balance_series"]), min(good["balance_series"]))
        self.assertNotIn("loan_id", bad)

    def test_upcoming_customers_are_not_shown(self):
        history = play(POOL)
        rules = find_rules(history)
        shown = find_blind_spots(rules, history, POOL)[0]["twins"]
        ids = POOL.loc[POOL["balance_now"].isin([t["balance_now"] for t in shown]), "loan_id"]
        after = find_blind_spots(rules, history, POOL, upcoming=ids)[0]["twins"]
        self.assertFalse({t["balance_now"] for t in shown} & {t["balance_now"] for t in after})

    def test_luck_is_not_called_valid(self):
        """부실을 무작위로 섞으면 찾은 조건이 확인 단계에서 대부분 떨어진다 (기준 5%)."""
        valid = total = 0
        for seed in range(10):
            pool = POOL.assign(default=np.random.default_rng(seed).permutation(POOL["default"]))
            history = play(pool)
            spots = find_blind_spots(find_rules(history), history, pool)
            valid, total = valid + sum(s["status"] == "valid" for s in spots), total + len(spots)
        self.assertGreater(total, 10)
        self.assertLessEqual(valid, total * 0.2)

    def test_no_rules_and_no_ai(self):
        few = play(POOL, 5)
        self.assertEqual(find_blind_spots(find_rules(few), few, POOL), [])
        history = play(POOL)
        for s in find_blind_spots(find_rules(history), history, POOL.assign(risk=None)):
            self.assertIsNone(s["ai_rejected"])

    def test_signals_are_finite(self):
        rows = POOL.head(2).assign(balance_avg_6m=0.0, balance_now=0.0, monthly_payment=0.0, balance_series=[[0.0], [-5.0, 0.0]],
                                   transactions=[[], [{"label": "현금 출금", "amount": -3}]])
        self.assertTrue(np.isfinite(hidden_signals(rows).to_numpy()).all())


if __name__ == "__main__":
    unittest.main()
