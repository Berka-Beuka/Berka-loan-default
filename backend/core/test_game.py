"""고객 뽑기·이벤트 뽑기·채점 테스트. 실행: python -m unittest backend.core.test_game"""
import unittest

import pandas as pd

from backend.core.daily_events import get_news, pick_events
from backend.core.events import EVENTS
from backend.core.sampler import sample_customers
from backend.core.scoring import allowed_decisions, score

# Berka와 같은 구성: 682명 중 부실 76명
POOL = pd.DataFrame({"loan_id": range(682), "default": [1] * 76 + [0] * 606})
# backend.md 점수표: 정상 승인, 부실 승인, 정상 거절, 부실 거절 (만 원)
TABLE = {
    "none": (100, -500, -30, 0),
    "rate_up": (120, -650, -40, 0),
    "rate_down": (180, -500, -20, 0),
    "war": (100, -700, -20, 0),
    "boom": (130, -450, -50, 0),
    "covid": (80, -650, -20, 0),
}
# 사기 고객 승인: 부실 승인의 1.4배 (평소 -500 : -700과 같은 비율)
SCAMMER_APPROVE = {"none": -700, "rate_up": -910, "rate_down": -700, "war": -980, "boom": -630, "covid": -910}


class GameTest(unittest.TestCase):
    def test_customers(self):
        bad_counts = set()
        for seed in range(100):
            game = sample_customers(POOL, seed)
            self.assertEqual(game["round"].value_counts().to_dict(), {1: 10, 2: 10, 3: 10})
            self.assertTrue(game["loan_id"].is_unique)
            bad_counts |= set(game.groupby("round")["default"].sum())
        self.assertEqual(bad_counts, {2, 3, 4})

    def test_events(self):
        games = [pick_events(seed) for seed in range(300)]
        self.assertTrue(all(len(set(game)) == 3 for game in games))
        for day in range(3):  # 어느 날이든 평소 포함 6종이 다 나올 수 있다
            self.assertEqual({game[day] for game in games}, set(EVENTS))

    def test_news_hides_score(self):
        for event in EVENTS:
            self.assertEqual(set(get_news(event)), {"name", "head", "body", "tip", "bars"})

    def test_same_seed_gives_same_game(self):
        pd.testing.assert_frame_equal(sample_customers(POOL, 7), sample_customers(POOL, 7))
        self.assertEqual(pick_events(7), pick_events(7))
        # 표의 행 순서가 달라도 같은 고객 (features.csv와 DB는 순서가 다르다)
        shuffled = POOL.sample(frac=1, random_state=0)
        pd.testing.assert_frame_equal(sample_customers(shuffled, 7), sample_customers(POOL, 7))

    def test_score(self):
        self.assertEqual(set(TABLE), set(EVENTS))
        for event, expected in TABLE.items():
            actual = tuple(score(d, bad, event) for d in ("approve", "reject") for bad in (False, True))
            self.assertEqual(actual, expected, event)
            # 이벤트와 상관없이 같은 점수: 보류, 사기 신고
            self.assertEqual([score("hold", bad, event) for bad in (False, True)], [-10, 0])
            self.assertEqual([score("fraud", bad, event) for bad in (False, True)], [-150, -100])
            for bad in (False, True):  # 사기 고객이면 부실 여부는 상관없다
                actual = [score(d, bad, event, is_scammer=True) for d in ("approve", "reject", "hold", "fraud")]
                self.assertEqual(actual, [SCAMMER_APPROVE[event], 0, 0, 50])
        self.assertEqual(score("approve", True), -500)  # 이벤트를 안 넣으면 평소
        with self.assertRaises(KeyError):
            score("승인", False)

    def test_allowed_decisions(self):
        # 보류는 하루 2번까지, 사기 버튼은 가상 사기 고객이 생길 때까지 꺼 둔다
        self.assertEqual(allowed_decisions([]), ["approve", "reject", "hold"])
        self.assertEqual(allowed_decisions(["hold", "approve"]), ["approve", "reject", "hold"])
        self.assertEqual(allowed_decisions(["hold", "approve", "hold"]), ["approve", "reject"])


if __name__ == "__main__":
    unittest.main()
