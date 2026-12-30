"""날마다 적용할 경제 이벤트를 뽑고, 뉴스와 매뉴얼 화면에 보일 문구를 준다."""
import json
from pathlib import Path

import numpy as np

from backend.core.events import EVENTS

# 기본 매뉴얼 [{"title", "desc"}, ...]. 날짜나 이벤트와 상관없이 같다
MANUAL = json.loads(
    (Path(__file__).parents[2] / "config" / "manual.json").read_text(encoding="utf-8")
)


def pick_events(seed: int) -> list[str]:
    """3일치 이벤트를 겹치지 않게 뽑는다 ("none" = 평소 포함). 같은 seed면 같은 결과."""
    # [seed, 1]: 고객 뽑기와 같은 seed를 써도 다른 난수가 나오게 한다
    return np.random.default_rng([seed, 1]).choice(list(EVENTS), 3, replace=False).tolist()


def get_news(event: str) -> dict:
    """뉴스 화면 문구 (docs/화면목록.md 형식). 점수와 위험도 배율은 빼고 준다."""
    return {key: EVENTS[event][key] for key in ("name", "head", "body", "tip", "bars")}
