"""도장 하나의 손익(만 원)을 계산한다.

승인·거절 점수는 config/events.json, 보류 점수는 config/scoring.json에서 읽는다.
"""
import json
from pathlib import Path

from backend.core.events import EVENTS

HOLD = json.loads(
    (Path(__file__).parents[2] / "config" / "scoring.json").read_text(encoding="utf-8")
)["hold"]


def score(decision: str, is_default: bool, event: str | None = None) -> int:
    """decision: approve(승인) / hold(보류) / reject(거절) / fraud(사기)"""
    if decision == "hold":
        return HOLD
    if decision == "fraud":
        decision = "reject"  # 임시: 사기 점수를 팀이 정할 때까지 거절과 같게
    answer = "default" if is_default else "normal"
    return EVENTS[event or "none"]["score"][f"{answer}_{decision}"]
