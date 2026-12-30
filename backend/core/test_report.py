"""리포트 문구 테스트. 실행: python -m unittest backend.core.test_report"""
import re
import unittest

import numpy as np
import pandas as pd

from backend.core.report import basic_checklist, describe_rules, hidden_combos, key_items, wrong_note
from backend.core.rules import evaluate_rules, find_rules
from backend.core.scoring import break_even_risk, score

SLOTS = ["status", "rule_text", "stat_line", "cost_or_action", "next_check"]
STATUSES = {"valid", "insignificant", "insufficient_sample"}
BANNED = re.compile("주의|신중|꼼꼼|한 번 더|조심|잘 살펴|유의")

# 지어낸 고객 600명. 지금 잔액이 100 이하이면서 매달 갚을 돈이 30을 넘을 때만 부실이 많다 (60% / 5%)
rng = np.random.default_rng(0)
N = 600
POOL = pd.DataFrame({
    "loan_id": range(N), "balance_now": rng.uniform(0, 300, N).round(2), "balance_avg_6m": 150.0,
    "monthly_income": 100.0, "monthly_payment": rng.uniform(1, 60, N).round(2), "loan_amount": 500.0,
    "duration_months": 24, "balance_series": [[150.0, 150.0]] * N,
})
LOW, HEAVY = POOL["balance_now"] <= 100, POOL["monthly_payment"] > 30
POOL["default"] = (rng.random(N) < np.where(LOW & HEAVY, 0.6, 0.05)).astype(int)
ZERO = dict.fromkeys(["bal_mean", "bal_slope_30d", "monthly_income", "loan_amount", "duration_months",
                      "payment_burden", "sanction_cnt", "neg_balance_cnt"], 0.0)
POOL["shap"] = [{**ZERO, "balance_now": 0.5 if a else -0.3, "monthly_payment": 0.4 if b else -0.2}
                for a, b in zip(LOW, HEAVY)]


def play(rows, decide, event="none", day=1):
    history = []
    for c in rows.to_dict("records"):
        bad, decision = bool(c["default"]), decide(c)
        history.append({**c, "day": day, "event": event, "decision": decision, "is_default": bad,
                        "profit": score(decision, bad, event), "risk": 0.4 if bad else 0.05, "transactions": []})
    return history


def report(history, day=1, pool=POOL):
    rules = find_rules(history)
    result = evaluate_rules(rules, [h["loan_id"] for h in history], pool)
    items = describe_rules(rules, result, history)
    return items, key_items(history, day, items, pool)


class ReportTest(unittest.TestCase):
    def test_slots_status_and_wording(self):
        choices = [lambda c: "approve", lambda c: "reject", lambda c: "hold",
                   lambda c: "approve" if c["balance_now"] > 100 else "reject",
                   lambda c: "approve" if c["loan_id"] % 2 else "reject"]
        for decide in choices:
            for n in (1, 9, 10, 30):
                history = play(POOL.head(n), decide)
                items, core = report(history)
                self.assertEqual(list(core), ["hidden_combos", "opportunity_cost", "judgment_shift"])
                for item in [*items, *(i for group in core.values() for i in group)]:
                    self.assertEqual(list(item), SLOTS)
                    self.assertIn(item["status"], STATUSES)
                    for text in item.values():
                        self.assertTrue(text)
                        self.assertNotRegex(text, BANNED)
                        self.assertNotIn("nan", text)
                for h in history:
                    self.assertNotRegex(wrong_note(h), BANNED)

    def test_rule_status(self):
        by_balance = lambda c: "approve" if c["balance_now"] > 100 else "reject"
        self.assertEqual({i["status"] for i in report(play(POOL.head(30), by_balance))[0]}, {"valid"})
        self.assertEqual({i["status"] for i in report(play(POOL.head(9), by_balance))[0]}, {"insufficient_sample"})
        self.assertEqual({i["status"] for i in report(play(POOL.head(9), lambda c: "approve"))[0]},
                         {"insufficient_sample"})
        self.assertEqual({i["status"] for i in report(play(POOL.head(10), lambda c: "approve"))[0]}, {"insignificant"})

    def test_hidden_combo(self):
        bad = POOL[LOW & HEAVY & (POOL["default"] == 1)].head(2)
        items = hidden_combos(play(bad, lambda c: "approve"), bad["loan_id"], POOL)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "valid")
        self.assertEqual(items[0]["rule_text"], "지금 잔액 100만 원 이하 + 매달 갚을 돈 30만 원 초과")
        self.assertIn("2명 중 2명 승인, 승인 손익 -1,000만 원", items[0]["cost_or_action"])

        one_signal = POOL.assign(default=(LOW & (POOL["loan_id"] % 2 == 0)).astype(int))  # 잔액만 상관있을 때
        only_low = one_signal[LOW & HEAVY & (one_signal["default"] == 1)].head(2)
        weak = one_signal.assign(default=(POOL["loan_id"] % 20 == 0).astype(int))
        self.assertEqual(hidden_combos(play(only_low, lambda c: "approve"), [], weak)[0]["status"], "insignificant")
        self.assertEqual(hidden_combos(play(bad, lambda c: "approve"), [], POOL.assign(shap=None)), [])

    def test_opportunity_cost(self):
        good = POOL[POOL["default"] == 0].head(12)
        cost = report(play(good, lambda c: "reject", event="boom"))[1]["opportunity_cost"][0]
        # 호황: 승인 130, 거절 -50 → 한 명에 180
        self.assertEqual(cost["cost_or_action"], "기회비용 2,160만 원 (놓친 이자 1,560 + 거절 감점 600)")

    def test_bias_and_event(self):
        mixed = pd.concat([POOL[POOL["default"] == 1].head(10), POOL[POOL["default"] == 0].head(20)])
        self.assertEqual(report(play(mixed, lambda c: "approve"))[1]["judgment_shift"][0]["rule_text"],
                         "과잉 승인 쪽으로 치우침")
        bad = POOL[POOL["default"] == 1]
        history = play(bad.head(8), lambda c: "reject") + play(bad.iloc[8:16], lambda c: "approve", "war", 2)
        event = report(history, day=2)[1]["judgment_shift"][1]
        self.assertEqual((event["status"], event["stat_line"]), ("valid", "방어율 1판 평소 100.0% → 2판 전쟁 0.0%"))
        self.assertIn("-5,600만 원 (평소 점수라면 -4,000만 원)", event["cost_or_action"])

    def test_total(self):
        bad = POOL[POOL["default"] == 1]
        history = play(bad.head(8), lambda c: "reject") + play(bad.iloc[8:16], lambda c: "approve", "war", 2)
        core = report(history, day=None)[1]
        self.assertIn("3일 동안 이 조건의 고객", core["hidden_combos"][0]["cost_or_action"])
        event = core["judgment_shift"][1]
        self.assertEqual(list(event), SLOTS)
        self.assertEqual((event["status"], event["rule_text"]), ("valid", "마지막 판의 방어율이 앞 판들보다 낮음"))
        self.assertIn("부실 고객 16명 중 8명 방어", event["stat_line"])
        self.assertIn("가장 낮은 2판(전쟁)의 0.0%", event["next_check"])

    def test_wrong_note(self):
        h = {"decision": "approve", "event": "none", "profit": -500, "risk": 0.4, "balance_now": 10,
             "balance_series": [5, -3, 10],
             "shap": {"sanction_cnt": 2.0, "neg_balance_cnt": 1.5, "bal_min": 1.0, "balance_now": 0.6,
                      "bal_mean": 0.5, "payment_burden": 0.4, "n_months": 0.3, "monthly_income": -0.2}}
        self.assertEqual(wrong_note(h), "부실 승인 손실 500만 원 / AI 위험도 40.0%, 기준 20.6%라 AI는 거절 / "
                                        "위험을 높인 요인: 지금 잔액 + 입금액 대비 상환액 + 거래 기간")
        self.assertIn("AI도 승인", wrong_note({**h, "risk": 0.1}))
        self.assertIn("위험을 낮춘 요인: 한 달 입금액", wrong_note({**h, "decision": "reject", "profit": -30}))
        self.assertEqual(wrong_note({**h, "risk": None, "shap": None}), "부실 승인 손실 500만 원")

    def test_checklist(self):
        base = {"balance_now": 10, "balance_series": [5, 10], "transactions": [], "decision": "approve"}
        late = {**base, "transactions": [{"label": "연체 이자", "amount": -1}]}
        minus = {**base, "balance_series": [-5, 10], "decision": "reject"}
        self.assertEqual([(c["count"], c["approved"]) for c in basic_checklist([base, late, minus])], [(1, 1), (1, 0)])

    def test_break_even(self):
        self.assertAlmostEqual(break_even_risk(), 130 / 630)
        self.assertAlmostEqual(break_even_risk("war"), 120 / 820)


if __name__ == "__main__":
    unittest.main()
