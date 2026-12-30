"""규칙 찾기 테스트. 실행: python -m unittest backend.core.test_rules"""
import json
import unittest

import numpy as np
import pandas as pd

from backend.core.rules import FEATURES, evaluate_rules, find_rules

# 지어낸 고객 400명. 지금 잔액이 150 이하인 고객에 부실이 몰려 있다 (40% / 5%)
rng = np.random.default_rng(0)
POOL = pd.DataFrame({
    "loan_id": range(400),
    "balance_now": rng.uniform(0, 400, 400).round(2),
    "monthly_income": rng.uniform(20, 300, 400).round(2),
    "monthly_payment": rng.uniform(2, 50, 400).round(2),
    "loan_amount": rng.uniform(50, 2500, 400).round(2),
    "duration_months": rng.choice([12, 24, 36, 48, 60], 400),
})
POOL["default"] = (rng.random(400) < np.where(POOL["balance_now"] <= 150, 0.4, 0.05)).astype(int)


def play(n, decide):
    """앞에서부터 n명에게 decide(고객)가 돌려주는 도장을 찍은 기록."""
    return [{**{f: c[f] for f in FEATURES}, "decision": decide(c)} for c in POOL.head(n).to_dict("records")]


def by_balance(c):
    return "approve" if c["balance_now"] > 150 else "reject"


class RulesTest(unittest.TestCase):
    def test_finds_player_rule(self):
        result = find_rules(play(30, by_balance))
        self.assertEqual((result["kind"], result["estimated"], result["match_rate"]), ("rules", True, 1.0))
        self.assertEqual(len(result["paths"]), 2)
        for path in result["paths"]:
            self.assertEqual(list(path["ranges"]), ["balance_now"])
        self.assertTrue(any(r.startswith("지금 잔액이 ") and r.endswith("넘으면 승인") for r in result["rules"]))
        json.dumps(result)  # 서버 응답과 DB에 그대로 넣을 수 있어야 한다

    def test_all_same(self):
        for decision, text in (("approve", "모두 승인했습니다"), ("reject", "모두 거절했습니다")):
            result = find_rules(play(10, lambda c: decision))
            self.assertEqual((result["kind"], result["rules"]), ("all_same", [text]))
            self.assertEqual(evaluate_rules(result, pool=POOL)["verdicts"], ["유효하지 않음"])

    def test_few_decisions_give_tendency(self):
        result = find_rules(play(9, by_balance))
        self.assertEqual((result["kind"], result["rules"]), ("tendency", ["지금 잔액이 많은 고객을 주로 승인했습니다"]))
        self.assertIsNone(evaluate_rules(result, pool=POOL))
        self.assertEqual(find_rules([])["kind"], "tendency")  # 기록이 없어도 오류가 나지 않는다

    def test_hold_is_skipped_and_fraud_is_reject(self):
        base = play(30, by_balance)
        held = [{**d, "decision": "hold"} for d in play(2, by_balance)]
        self.assertEqual(find_rules(base + held), find_rules(base))
        fraud = [{**d, "decision": "fraud"} if d["decision"] == "reject" else d for d in base]
        self.assertEqual(find_rules(fraud), find_rules(base))
        with self.assertRaises(KeyError):
            find_rules([{**base[0], "decision": "승인"}])

    def test_missing_value_is_error(self):
        base = play(30, by_balance)
        with self.assertRaisesRegex(ValueError, "balance_now"):  # 칸 이름이 틀림
            find_rules([{("balance" if k == "balance_now" else k): v for k, v in d.items()} for d in base])
        with self.assertRaisesRegex(ValueError, "monthly_income"):  # 한 명만 빠짐
            find_rules([{**base[0], "monthly_income": None}, *base[1:]])

    def test_rules_cover_everyone_once(self):
        # 기준 없이 찍어도 모든 고객이 규칙 하나에만 걸려야 한다
        for seed in range(20):
            r = np.random.default_rng(seed)
            result = find_rules(play(30, lambda c: r.choice(["approve", "reject"])))
            hits = sum(
                np.logical_and.reduce([
                    (POOL[f] > (-np.inf if low is None else low)) & (POOL[f] <= (np.inf if high is None else high))
                    for f, (low, high) in path["ranges"].items()
                ]).astype(int) for path in result["paths"]
            )
            self.assertTrue((hits == 1).all(), seed)

    def test_evaluate(self):
        rules = find_rules(play(30, by_balance))
        result = evaluate_rules(rules, played_ids=range(30), pool=POOL)
        self.assertEqual(result["customers"], 370)  # 심사한 고객은 뺀다
        self.assertLess(result["default_rate"], result["base_rate"])
        self.assertEqual(result["verdicts"], ["유효", "유효"])
        json.dumps(result)

    def test_profit_uses_game_ratio(self):
        # 전부 승인: 정상 7명 × 100 + 부실 3명 × -500 = -800
        approve_all = find_rules(play(10, lambda c: "approve"))
        self.assertEqual(evaluate_rules(approve_all, pool=POOL)["profit"], -800)


if __name__ == "__main__":
    unittest.main()
