"""규칙 찾기 테스트. 실행: python -m unittest backend.core.test_rules"""
import json
import unittest

import numpy as np
import pandas as pd

from backend.core.rules import BASIC, evaluate_rules, find_rules, matched_rules, signals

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
    return [{**{f: c[f] for f in BASIC}, "decision": decide(c)} for c in POOL.head(n).to_dict("records")]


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
        X = signals(POOL)
        for seed in range(20):
            r = np.random.default_rng(seed)
            result = find_rules(play(30, lambda c: r.choice(["approve", "reject"])))
            hits = sum(
                np.logical_and.reduce([
                    (X[f] > (-np.inf if low is None else low)) & (X[f] <= (np.inf if high is None else high))
                    for f, (low, high) in path["ranges"].items()
                ]).astype(int) for path in result["paths"]
            )
            self.assertTrue((hits == 1).all(), seed)

    def test_tree_matches_rules(self):
        """나무 그림의 끝 갈래가 규칙과 하나씩 짝이 맞고, 도장 수를 모두 더하면 학습에 쓴 수와 같다."""
        for seed in range(20):
            r = np.random.default_rng(seed)
            history = play(30, lambda c: r.choice(["approve", "reject"]))
            result, leaves, nodes = find_rules(history), [], []
            nodes.append(result["tree"])
            while nodes:
                node = nodes.pop()
                if "decision" in node:
                    leaves.append(node)
                else:
                    self.assertGreaterEqual(node["gain"], 0)
                    nodes += [node["yes"], node["no"]]
            self.assertEqual(sorted(leaf["rule"] for leaf in leaves), list(range(len(result["paths"]))))
            self.assertEqual(sum(leaf["approve"] + leaf["reject"] for leaf in leaves), 30)
            for leaf in leaves:
                path = result["paths"][leaf["rule"]]
                self.assertEqual((leaf["decision"], leaf["approve"] + leaf["reject"]), (path["decision"], path["count"]))
            self.assertNotIn(None, matched_rules(result, history))

    def test_derived_signals(self):
        """상환 부담이나 연체 기록으로만 판단해도 그 규칙을 찾는다."""
        late = [{"label": "연체 이자", "amount": -1}]
        pool = POOL.assign(balance_avg_6m=100.0, balance_series=[[1.0, 1.0]] * 400,
                           transactions=[late if i % 3 == 0 else [] for i in range(400)]).head(30)
        for decide, text in ((lambda c: c["transactions"] == [], "최근 거래에 연체 이자가 있으면 거절"),
                             (lambda c: c["monthly_payment"] / c["monthly_income"] <= 0.2, "입금액 대비 갚을 돈이 20% 이하이면 승인")):
            history = [{**c, "decision": "approve" if decide(c) else "reject"} for c in pool.to_dict("records")]
            result = find_rules(history)
            self.assertEqual(result["match_rate"], 1.0)
            self.assertIn(text, result["rules"])
        no_income = signals(pool.assign(monthly_income=0.0))
        self.assertTrue(np.isfinite(no_income.to_numpy()).all())

    def test_evaluate(self):
        rules = find_rules(play(30, by_balance))
        result = evaluate_rules(rules, played_ids=range(30), pool=POOL)
        self.assertEqual(result["customers"], 370)  # 심사한 고객은 뺀다
        self.assertLess(result["default_rate"], result["base_rate"])
        self.assertEqual(result["verdicts"], ["유효", "유효"])
        json.dumps(result)

    def test_reversed_rule(self):
        """안전한 고객을 거절하고 위험한 고객을 승인하면 우연이 아니라 반대 방향이라고 알린다."""
        rules = find_rules(play(30, lambda c: "reject" if by_balance(c) == "approve" else "approve"))
        self.assertEqual(evaluate_rules(rules, played_ids=range(30), pool=POOL)["verdicts"], ["반대 방향", "반대 방향"])

    def test_profit_uses_game_ratio(self):
        # 전부 승인: 정상 7명 × 100 + 부실 3명 × -500 = -800
        approve_all = find_rules(play(10, lambda c: "approve"))
        self.assertEqual(evaluate_rules(approve_all, pool=POOL)["profit"], -800)


if __name__ == "__main__":
    unittest.main()
