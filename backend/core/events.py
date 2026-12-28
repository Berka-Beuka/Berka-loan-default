"""경제 이벤트를 고객에게 반영한다. 값은 config/events.json에서 읽는다.

events.json 구조 (이벤트 이름 → 설정):
    name, head, body, tip  뉴스 화면에 보일 문구 (이벤트 이름, 제목, 본문, 오늘의 심사 포인트)
    bars                   뉴스 화면 그래프 막대 높이 4개
    score                  도장별 손익(만 원). normal = 실제 정상, default = 실제 부실
                           예: default_approve = 부실 고객을 승인했을 때의 손익
    payment_multiplier     월 상환액에 곱할 배율. 없으면 1 (상환액 변화 없음)
    rate_steps             기준금리 변화 횟수. 1 = 0.25%p 인상, -1 = 0.25%p 인하
                           이 값이 있으면 payment_multiplier 대신 금리 공식으로 상환액을 다시 계산
    risk_multiplier        가상 고객의 부실 위험도에 곱할 배율 (실제 고객에게는 쓰지 않음)
"""
import json
from pathlib import Path

# 서버가 켜질 때 한 번만 읽는다. backend/core/에서 두 단계 위가 레포 맨 위 폴더
EVENTS = json.loads(
    (Path(__file__).parents[2] / "config" / "events.json").read_text(encoding="utf-8")
)
RATE_STEP = 0.0025  # 기준금리 0.25%p
BASE_RATE = 0.055  # 가정한 대출 연이율


def _annuity_factor(annual_rate: float, months: int) -> float:
    """원리금균등상환에서 원금 1당 월 상환액."""
    # 공식: 월 상환액 = 원금 × r(1+r)^n / ((1+r)^n - 1), r = 월 이율, n = 개월 수
    r = annual_rate / 12
    return r * (1 + r) ** months / ((1 + r) ** months - 1)


def _new_payment(payment: float, months: int, event: dict) -> float:
    """이벤트가 반영된 새 월 상환액."""
    # 금리 이벤트가 아니면 배율만 곱한다 (전쟁 1.08배, 나머지는 그대로)
    if "rate_steps" not in event:
        return payment * event.get("payment_multiplier", 1)
    # 금리 이벤트: 5.5%에서 0.25%p씩 올리거나 내린 금리
    changed = BASE_RATE + event["rate_steps"] * RATE_STEP
    # Berka에는 금리가 없어서, 기존 상환액에 '바뀐 금리 / 기준 금리'의 비율을 곱한다.
    return payment * _annuity_factor(changed, months) / _annuity_factor(BASE_RATE, months)


def apply_event(customer: dict, event: str | None) -> dict:
    """실제 고객은 금액만, 가상 고객은 위험도까지 바꾼 새 고객을 반환."""
    # 이벤트가 없는 날(None)은 "none"(평소) 설정을 쓴다
    setting = EVENTS[event or "none"]
    # 원본 고객 정보는 건드리지 않고 복사본을 고친다 (같은 고객을 다시 채점해도 결과가 같도록)
    result = dict(customer)
    # 월 상환액은 만 원 단위 소수 둘째 자리(100원)까지. 0.25%p 금리 변화도 보이도록
    result["monthly_payment"] = round(
        _new_payment(customer["monthly_payment"], customer["duration_months"], setting), 2
    )
    # 실제 고객의 정답(is_default)은 Berka 실제 기록이라 바꾸지 않는다
    if customer["is_virtual"]:
        # 가상 고객: 위험도에 배율을 곱하되 1(100%)을 넘지 않게 한다
        result["risk"] = min(1.0, customer["risk"] * setting["risk_multiplier"])
        # 미리 뽑아 둔 추첨 번호보다 위험도가 크면 부실. 번호가 고정이라 결과도 항상 같다
        result["is_default"] = result["risk"] > customer["draw_number"]
    return result
