"""도장 하나의 손익(만 원)을 계산하고, 지금 누를 수 있는 도장을 알려 준다.

점수 이름은 "고객유형_도장" (예: default_approve = 부실 고객을 승인).
고객 유형: normal(정상) / default(부실) / scammer(사기 고객)
이벤트마다 다른 점수(정상·부실의 승인과 거절, 사기 고객 승인)는 config/events.json,
이벤트와 상관없는 점수와 도장 규칙은 config/scoring.json에서 읽는다.
"""
import json
from pathlib import Path

from backend.core.events import EVENTS

CONFIG = json.loads(
    (Path(__file__).parents[2] / "config" / "scoring.json").read_text(encoding="utf-8")
)


def score(decision: str, is_default: bool, event: str | None = None, is_scammer: bool = False) -> int:
    """decision: approve(승인) / hold(보류) / reject(거절) / fraud(사기 신고)

    is_scammer가 True면 is_default와 상관없이 사기 고객으로 채점한다.
    """
    customer = "scammer" if is_scammer else "default" if is_default else "normal"
    return {**CONFIG["score"], **EVENTS[event or "none"]["score"]}[f"{customer}_{decision}"]


def allowed_decisions(today: list[str]) -> list[str]:
    """오늘 이미 찍은 도장 목록을 받아, 다음 고객에게 누를 수 있는 도장을 반환."""
    allowed = ["approve", "reject"]
    if today.count("hold") < CONFIG["max_hold_per_day"]:
        allowed.append("hold")
    if CONFIG["fraud_button"]:  # 가상 사기 고객을 만들기 전까지 꺼 둔다
        allowed.append("fraud")
    return allowed
