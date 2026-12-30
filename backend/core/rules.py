"""플레이어의 도장 기록에서 판단 규칙을 추정하고, 그 규칙이 쓸 만한지 실제 고객으로 확인한다.

find_rules      승인·거절 기록 → 깊이 3 이하 의사결정나무 → 문장 (실제 부실 여부는 쓰지 않음)
evaluate_rules  찾은 규칙을 플레이하지 않은 실제 고객에게 적용 → 손익, 부실률, 유효/유효하지 않음
"""
import math
from functools import lru_cache
from pathlib import Path

import pandas as pd
from scipy.stats import fisher_exact
from sklearn.tree import DecisionTreeClassifier

from backend.core.sampler import MAX_BAD, MIN_BAD, PER_DAY
from backend.core.scoring import score

# 규칙에 쓸 값: 심사 화면에 보이는 것만 (이름: 화면 표기, 단위, 기준값을 맞출 눈금)
MONEY = ("만 원", (100, 50, 10, 5, 1, 0.1, 0.01))
FEATURES = {
    "balance_now": ("지금 잔액", *MONEY),
    "monthly_income": ("한 달 입금액", *MONEY),
    "monthly_payment": ("매달 갚을 돈", *MONEY),
    "loan_amount": ("빌릴 돈", *MONEY),
    "duration_months": ("기간", "개월", (12, 1)),
}
LEARN_AS = {"approve": "approve", "reject": "reject", "fraud": "reject"}  # 보류는 학습에서 뺀다
KOREAN = {"approve": "승인", "reject": "거절"}
MIN_DECISIONS = 10  # 이보다 적으면 규칙 대신 경향만
MAX_DEPTH = 3
MIN_GAP = 0.5  # 경향으로 볼 최소 차이 (승인·거절 평균 차이 / 표준편차)
P_VALUE = 0.05  # 유효 판정 기준


def find_rules(decisions: list[dict]) -> dict:
    """도장 기록(지금까지 찍은 것 전부)에서 규칙을 찾는다.

    decisions: 고객 한 명당 {"decision": "approve", "balance_now": 249.21, ...FEATURES의 값}
    반환: kind        rules(규칙) / tendency(경향) / all_same(전부 같은 도장)
          rules       화면에 보일 문장 목록
          estimated   항상 True. 화면에 '추정'으로 표시
          n_used      학습에 쓴 도장 수 (보류 제외)
          match_rate  규칙이 플레이어의 실제 선택과 일치한 비율 (경향이면 None)
          paths       evaluate_rules가 쓰는 규칙. rules와 순서가 같다 (경향이면 빈 목록)
    """
    used = [d for d in decisions if d["decision"] != "hold"]
    y = pd.Series([LEARN_AS[d["decision"]] for d in used], dtype=object)
    X = pd.DataFrame(used, columns=["decision", *FEATURES])[list(FEATURES)].astype(float)
    missing = X.columns[X.isna().any()].tolist()
    if missing:  # 칸 이름이 틀리거나 값이 빠지면 엉뚱한 규칙이 나오므로 바로 멈춘다
        raise ValueError(f"고객 정보에 빈 값이 있음: {missing}")
    result = {"estimated": True, "n_used": len(used)}

    if y.nunique() == 1:
        path = {"decision": y[0], "ranges": {}, "count": len(used)}
        return {"kind": "all_same", "rules": [f"모두 {KOREAN[y[0]]}했습니다"],
                "match_rate": 1.0, "paths": [path], **result}

    if len(used) >= MIN_DECISIONS:
        # 한 규칙에 최소 2명(20명부터는 10%)은 들어가게 해서 한 명 때문에 생기는 규칙을 막는다
        tree = DecisionTreeClassifier(
            max_depth=MAX_DEPTH, min_samples_leaf=max(2, len(used) // 10), random_state=0
        ).fit(X.to_numpy(), y)
        paths = sorted(_paths(tree, X, y, 0, {}), key=lambda p: -p["count"])
        if len(paths) > 1:
            matched = sum((y[_mask(X, p)] == p["decision"]).sum() for p in paths)
            return {"kind": "rules", "rules": [_sentence(p) for p in paths],
                    "match_rate": round(float(matched / len(used)), 2), "paths": paths, **result}
    return {"kind": "tendency", "rules": [_tendency(X, y)], "match_rate": None, "paths": [], **result}


def evaluate_rules(rules: dict, played_ids=(), pool: pd.DataFrame | None = None) -> dict | None:
    """규칙을 플레이하지 않은 실제 고객에게 적용한 결과. 경향만 있으면 None.

    played_ids: 플레이어가 심사한 고객의 loan_id. pool을 안 넣으면 features.csv를 쓴다.
    반환: profit        이 규칙으로 하루(10명, 부실 3명)를 심사했을 때의 예상 손익 (만 원, 평소 점수)
          default_rate  승인한 고객의 부실률 (승인이 없으면 None)
          base_rate     전체 부실률. default_rate가 이보다 낮아야 잘 고른 것
          approved, customers  승인 수 / 적용한 고객 수
          verdicts      규칙별 "유효" / "유효하지 않음". rules와 순서가 같다
          matched       규칙별 {"customers": 해당 고객 수, "defaults": 그중 부실 수}. rules와 순서가 같다
    """
    if not rules["paths"]:
        return None
    pool = _load_pool() if pool is None else pool
    pool = pool[~pool["loan_id"].isin(list(played_ids))]
    bad = pool["default"] == 1

    decision = pd.Series("", index=pool.index)
    verdicts, matched = [], []
    for path in rules["paths"]:
        mask = _mask(pool, path)
        decision[mask] = path["decision"]
        verdicts.append(_verdict(bad, mask, path["decision"]))
        matched.append({"customers": int(mask.sum()), "defaults": int((bad & mask).sum())})

    # 실제 고객은 부실이 11%뿐이라 그대로 더하면 '전부 승인'이 이득으로 나온다.
    # 그래서 정상·부실 고객의 평균 손익을 따로 구해 게임의 비율로 섞는다.
    profit = pd.Series([score(d, b) for d, b in zip(decision, bad)], index=pool.index)
    n_bad = (MIN_BAD + MAX_BAD) / 2
    approved = decision == "approve"
    return {
        "profit": round(float(profit[bad].mean() * n_bad + profit[~bad].mean() * (PER_DAY - n_bad))),
        "default_rate": round(float(bad[approved].mean()), 3) if approved.any() else None,
        "base_rate": round(float(bad.mean()), 3),
        "approved": int(approved.sum()),
        "customers": len(pool),
        "verdicts": verdicts,
        "matched": matched,
    }


@lru_cache
def _load_pool() -> pd.DataFrame:
    return pd.read_csv(Path(__file__).parents[2] / "data" / "processed" / "features.csv")


def _mask(X: pd.DataFrame, path: dict) -> pd.Series:
    """규칙에 해당하는 고객. ranges = {이름: [초과, 이하]}, None이면 제한 없음."""
    mask = pd.Series(True, index=X.index)
    for name, (low, high) in path["ranges"].items():
        if low is not None:
            mask &= X[name] > low
        if high is not None:
            mask &= X[name] <= high
    return mask


def _paths(tree, X, y, node, ranges) -> list[dict]:
    """나무를 따라 내려가며 갈래마다 규칙 하나를 만든다. X, y는 이 갈래에 온 고객만."""
    t = tree.tree_
    if t.children_left[node] == -1:  # 더 안 갈라지는 끝
        decision = str(tree.classes_[t.value[node][0].argmax()])
        return [{"decision": decision, "ranges": ranges, "count": len(X)}]

    name = list(FEATURES)[t.feature[node]]
    left = X[name] <= t.threshold[node]
    cut = _round_cut(X.loc[left, name].max(), X.loc[~left, name].min(), FEATURES[name][2])
    low, high = ranges.get(name, [None, None])
    paths = (_paths(tree, X[left], y[left], t.children_left[node], {**ranges, name: [low, cut]})
             + _paths(tree, X[~left], y[~left], t.children_right[node], {**ranges, name: [cut, high]}))
    if len({p["decision"] for p in paths}) == 1:  # 갈라도 결론이 같으면 하나로 합친다
        return [{"decision": paths[0]["decision"], "ranges": ranges, "count": len(X)}]
    return paths


def _round_cut(below: float, above: float, steps) -> float:
    """below 이상 above 미만에서 가장 딱 떨어지는 기준값 (예: 143.2와 161 사이 → 150)."""
    middle = (below + above) / 2
    for step in steps:
        for k in (round(middle / step), math.ceil(below / step)):
            cut = round(k * step, 2)
            if below <= cut < above:
                return cut
    return float(below)


def _sentence(path: dict) -> str:
    """{"balance_now": [150, None]} → "지금 잔액이 150만 원을 넘으면 승인"."""
    parts = []  # (이어질 때, 끝날 때)
    for name, (low, high) in path["ranges"].items():
        label, unit, _ = FEATURES[name]
        subject = f"{label}이"
        if high is None:
            parts.append((f"{subject} {low:,g}{unit}을 넘고", f"{subject} {low:,g}{unit}을 넘으면"))
        else:
            over = f"{low:,g}{unit}을 넘고 " if low is not None else ""
            parts.append((f"{subject} {over}{high:,g}{unit} 이하이고", f"{subject} {over}{high:,g}{unit} 이하이면"))
    return ", ".join([p[0] for p in parts[:-1]] + [parts[-1][1]]) + f" {KOREAN[path['decision']]}"


def _tendency(X: pd.DataFrame, y: pd.Series) -> str:
    """승인한 고객과 거절한 고객의 평균이 가장 크게 다른 항목 하나를 말한다."""
    if y.nunique() == 2:
        gap = (X[y == "approve"].mean() - X[y == "reject"].mean()) / X.std(ddof=0).replace(0, math.inf)
        name = gap.abs().idxmax()
        if abs(gap[name]) >= MIN_GAP:
            more, less = ("긴", "짧은") if name == "duration_months" else ("많은", "적은")
            word = more if gap[name] > 0 else less
            return f"{FEATURES[name][0]}이 {word} 고객을 주로 승인했습니다"
    return "아직 뚜렷한 경향이 보이지 않습니다"


def _verdict(bad: pd.Series, mask: pd.Series, decision: str) -> str:
    """승인 규칙은 나머지보다 부실이 적어야, 거절 규칙은 많아야 유효 (우연이면 유효하지 않음)."""
    table = [[(bad & mask).sum(), (~bad & mask).sum()], [(bad & ~mask).sum(), (~bad & ~mask).sum()]]
    side = "less" if decision == "approve" else "greater"
    return "유효" if fisher_exact(table, alternative=side)[1] < P_VALUE else "유효하지 않음"
