"""events.py 테스트. 레포 맨 위 폴더에서 실행: python -m unittest backend.core.test_events"""
import unittest

from backend.core.events import EVENTS, apply_event

# 테스트용 고객 두 명. 금액 단위는 만 원
# REAL: 실제 고객 (월 55만 원씩 24개월, 정상 고객)
REAL = {"is_virtual": False, "monthly_payment": 55, "duration_months": 24, "is_default": False}
# VIRTUAL: 같은 조건의 가상 고객. 위험도 0.20, 추첨 번호 0.25
#   -> 위험도가 0.25를 넘게 만드는 이벤트에서만 부실이 된다
VIRTUAL = {**REAL, "is_virtual": True, "risk": 0.20, "draw_number": 0.25}


class ApplyEventTest(unittest.TestCase):
    def test_no_event_changes_nothing(self):
        # 이벤트가 없으면 고객 정보가 하나도 바뀌지 않아야 한다
        self.assertEqual(apply_event(REAL, None), REAL)

    def test_war_raises_payment_by_8_percent(self):
        # 전쟁: 월 상환액 1.08배 -> 55 × 1.08 = 59.4
        self.assertEqual(apply_event(REAL, "war")["monthly_payment"], 59.4)

    def test_rate_change_uses_annuity_formula(self):
        # 금리 0.25%p 인상·인하는 단순 배율이 아니라 원리금균등상환 공식으로 다시 계산한다
        # 2,000만 원, 36개월, 5.5%는 월 60.3918만 원, 5.75%는 60.62만 원, 5.25%는 60.17만 원
        loan = {**REAL, "monthly_payment": 60.3918, "duration_months": 36}
        self.assertEqual(apply_event(loan, "rate_up")["monthly_payment"], 60.62)
        self.assertEqual(apply_event(loan, "rate_down")["monthly_payment"], 60.17)

    def test_real_customer_answer_never_changes(self):
        # 어떤 이벤트에서도 실제 고객의 정답(정상/부실)은 그대로여야 한다
        for name in EVENTS:
            self.assertFalse(apply_event(REAL, name)["is_default"], name)

    def test_virtual_customer_outcome_follows_draw_number(self):
        # 가상 고객 위험도 0.20 × 이벤트 배율이 추첨 번호 0.25를 넘으면 부실
        #   전쟁 0.20×1.30=0.26, 코로나 0.20×1.40=0.28 -> 부실
        #   나머지(평소 0.20, 호황 0.17, 금리 인상 0.23, 인하 0.18) -> 정상
        outcome = {name: apply_event(VIRTUAL, name)["is_default"] for name in EVENTS}
        self.assertEqual(
            outcome,
            {"none": False, "war": True, "boom": False, "covid": True,
             "rate_up": False, "rate_down": False},
        )

    def test_input_is_not_modified(self):
        # apply_event는 복사본을 돌려줘야 한다. 원본이 바뀌면 다시 채점할 때 결과가 달라진다
        before = dict(VIRTUAL)
        apply_event(VIRTUAL, "covid")
        self.assertEqual(VIRTUAL, before)


if __name__ == "__main__":
    unittest.main()
