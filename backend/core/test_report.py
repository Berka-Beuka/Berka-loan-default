"""리포트 문구 테스트. 실행: python -m unittest backend.core.test_report"""
import re
import unittest

import numpy as np
import pandas as pd

from backend.core.report import describe_rules, explain_wrong, key_items
from backend.core.rules import evaluate_rules, find_rules
from backend.core.scoring import break_even_risk, score

SLOTS = ["status", "rule_text", "facts"]
STATUSES = {"valid", "reversed", "insignificant", "insufficient_sample"}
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


def facts(item):
    return {f["label"]: f["value"] for f in item["facts"]}


def report(history, day=1, pool=POOL):
    rules = find_rules(history)
    result = evaluate_rules(rules, [h["loan_id"] for h in history], pool)
    items = describe_rules(rules, result, history)
    return items, key_items(history, day)


class ReportTest(unittest.TestCase):
    def test_slots_status_and_wording(self):
        choices = [lambda c: "approve", lambda c: "reject", lambda c: "hold",
                   lambda c: "approve" if c["balance_now"] > 100 else "reject",
                   lambda c: "approve" if c["loan_id"] % 2 else "reject"]
        for decide in choices:
            for n in (1, 9, 10, 30):
                history = play(POOL.head(n), decide)
                items, core = report(history)
                self.assertEqual(list(core), ["opportunity_cost", "judgment_shift"])
                for item in [*items, *(i for group in core.values() for i in group)]:
                    self.assertEqual(list(item), SLOTS)
                    self.assertIn(item["status"], STATUSES)
                    for text in [item["rule_text"], *facts(item), *facts(item).values()]:
                        self.assertTrue(text)
                        self.assertNotRegex(text, BANNED)
                        self.assertNotIn("nan", text)

    def test_rule_status(self):
        by_balance = lambda c: "approve" if c["balance_now"] > 100 else "reject"
        self.assertEqual({i["status"] for i in report(play(POOL.head(30), by_balance))[0]}, {"valid"})
        self.assertEqual({i["status"] for i in report(play(POOL.head(9), by_balance))[0]}, {"insufficient_sample"})
        self.assertEqual({i["status"] for i in report(play(POOL.head(9), lambda c: "approve"))[0]},
                         {"insufficient_sample"})
        self.assertEqual({i["status"] for i in report(play(POOL.head(10), lambda c: "approve"))[0]}, {"insignificant"})

    def test_reversed(self):
        items, core = report(play(POOL.head(150), lambda c: "approve" if c["balance_now"] <= 100 else "reject"))
        self.assertEqual({i["status"] for i in items}, {"reversed"})
        self.assertEqual(core["opportunity_cost"][0]["status"], "reversed")

    def test_opportunity_cost(self):
        good = POOL[POOL["default"] == 0].head(12)
        cost = report(play(good, lambda c: "reject", event="boom"))[1]["opportunity_cost"][0]
        # 호황: 승인 130, 거절 -50 → 한 명에 180
        found = facts(cost)
        self.assertEqual((found["기회비용 합계"], found["놓친 이자"], found["거절 감점"]), ("2,160만 원", "1,560만 원", "600만 원"))
        self.assertEqual(found["AI라면 승인했을 고객"], "12명")

    def test_bias_and_event(self):
        mixed = pd.concat([POOL[POOL["default"] == 1].head(10), POOL[POOL["default"] == 0].head(20)])
        self.assertEqual(report(play(mixed, lambda c: "approve"))[1]["judgment_shift"][0]["rule_text"],
                         "과잉 승인 쪽으로 치우침")
        bad = POOL[POOL["default"] == 1]
        history = play(bad.head(8), lambda c: "reject") + play(bad.iloc[8:16], lambda c: "approve", "war", 2)
        event = report(history, day=2)[1]["judgment_shift"][1]
        self.assertEqual((event["status"], facts(event)), ("valid", {
            "DAY 1 평소": "8/8명 막음", "DAY 2 전쟁": "0/8명 막음", "부실 승인 손익": "-5,600만 원", "평소 점수였다면": "-4,000만 원"}))

    def test_total(self):
        bad = POOL[POOL["default"] == 1]
        history = play(bad.head(8), lambda c: "reject") + play(bad.iloc[8:16], lambda c: "approve", "war", 2)
        core = report(history, day=None)[1]
        event = core["judgment_shift"][1]
        self.assertEqual((event["status"], facts(event)["막은 부실 고객"]), ("valid", "8/16명"))

    def test_explain_wrong(self):
        h = {"decision": "approve", "event": "none", "profit": -500, "risk": 0.4, "balance_now": 10,
             "monthly_payment": 20, "monthly_income": 0, "loan_amount": 100, "duration_months": 12,
             "shap": {"sanction_cnt": 2.0, "bal_min": 1.0, "balance_now": 0.6, "payment_burden": 0.4,
                      "n_months": -0.5, "monthly_income": -0.2, "bal_mean": 0.1}}
        note = explain_wrong(h)
        self.assertEqual((note["ai_decision"], note["cutoff"], note["missed"]), ("reject", 0.2063, 0))
        self.assertEqual([f["label"] for f in note["factors"]], ["연체 이자 기록", "최저 잔액", "지금 잔액", "거래 기간", "입금액 대비 상환액"])
        self.assertEqual([f["value"] for f in note["factors"]], [None, None, "10만 원", None, None])  # 입금이 없으면 비율도 없다
        self.assertAlmostEqual(sum(f["effect"] for f in note["factors"]) + note["rest"], sum(h["shap"].values()))
        self.assertEqual(explain_wrong({**h, "risk": 0.1})["ai_decision"], "approve")
        self.assertEqual(explain_wrong({**h, "decision": "reject", "profit": -30})["missed"], 130)
        self.assertEqual(explain_wrong({**h, "risk": None, "shap": None})["factors"], [])

    def test_break_even(self):
        self.assertAlmostEqual(break_even_risk(), 130 / 630)
        self.assertAlmostEqual(break_even_risk("war"), 120 / 820)


if __name__ == "__main__":
    unittest.main()
