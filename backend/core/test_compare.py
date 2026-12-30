"""실행: python -m unittest backend.core.test_compare"""
import unittest

from backend.core.compare import behavior, compare_ai, confusion_matrix, customer_map


def stamped(decision, is_default, profit=0, risk=0.1, seconds=5, viewed=(), income=100):
    return {"name": "고객", "day": 1, "event": "none", "decision": decision, "is_default": int(is_default),
            "profit": profit, "risk": risk, "seconds": seconds, "viewed": list(viewed),
            "balance_now": 50.0, "monthly_payment": 20.0, "monthly_income": income}


class CompareTest(unittest.TestCase):
    def test_confusion_matrix(self):
        rows = [("approve", 0), ("approve", 1), ("reject", 0), ("reject", 1), ("reject", 1), ("hold", 1), ("fraud", 0)]
        self.assertEqual(confusion_matrix(rows), {"approve_normal": 1, "approve_default": 1, "reject_normal": 1,
                                                  "reject_default": 2, "other": 2})

    def test_ai_profit(self):
        # AI: 부실 거절 0, 부실 승인 -500, 정상 승인 +100 (평소 점수). 기준 위험도는 약 0.206
        history = [stamped("approve", True, -500, risk=0.9), stamped("approve", True, -500, risk=0.2),
                   stamped("hold", False, -10, risk=0.1)]
        result = compare_ai(history)
        self.assertEqual((result["my_profit"], result["ai_profit"]), (-1010, -400))
        self.assertEqual((result["judged"], result["agreed"]), (2, 1))
        self.assertEqual(result["matrix"], {"approve_normal": 1, "approve_default": 1, "reject_normal": 0,
                                            "reject_default": 1, "other": 0})
        self.assertIsNone(compare_ai([*history, stamped("approve", False, risk=None)]))

    def test_customer_map_without_income(self):
        points = customer_map([stamped("approve", False), stamped("reject", True, income=0)])
        self.assertEqual([p["payment_burden"] for p in points], [20.0, None])

    def test_behavior(self):
        history = [stamped("approve", False, seconds=20, viewed=["balance_chart"])] * 10
        history += [stamped("approve", True, seconds=2)] * 10 + [stamped("hold", True, seconds=99)]
        result = behavior(history)
        self.assertEqual((result["judged"], result["median_seconds"]), (20, 11))
        chart, transactions, slow = result["items"]
        self.assertEqual(chart["status"], "valid")
        self.assertEqual([(g["count"], g["correct"]) for g in chart["groups"]], [(10, 10), (10, 0)])
        self.assertEqual(transactions["status"], "insufficient_sample")  # 한 번도 안 열어 봄
        self.assertEqual([g["count"] for g in slow["groups"]], [10, 10])

    def test_all_hold(self):
        self.assertEqual(behavior([stamped("hold", True)])["judged"], 0)


if __name__ == "__main__":
    unittest.main()
