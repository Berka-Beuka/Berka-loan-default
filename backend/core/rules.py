"""플레이어의 도장 기록에서 판단 규칙을 추정하고, 그 규칙이 쓸 만한지 실제 고객으로 확인한다.

find_rules      승인·거절 기록 → 깊이 3 이하 의사결정나무 → 문장 (실제 부실 여부는 쓰지 않음)
evaluate_rules  찾은 규칙을 플레이하지 않은 실제 고객에게 적용 → 손익, 부실률, 유효/반대 방향/유효하지 않음
"""
import math
from functools import lru_cache
from pathlib import Path

import pandas as pd
from scipy.stats import fisher_exact
from sklearn.tree import DecisionTreeClassifier

from backend.core.sampler import MAX_BAD, MIN_BAD, PER_DAY
from backend.core.scoring import score

# 규칙에 쓸 값: 심사 화면에 보이거나 화면 값으로 계산되는 것만 (이름: 화면 표기, 단위, 기준값을 맞출 눈금)
MONEY = ("만 원", (100, 50, 10, 5, 1, 0.1, 0.01))
BASIC = {
    "balance_now": ("지금 잔액", *MONEY),
    "monthly_income": ("한 달 입금액", *MONEY),
    "monthly_payment": ("매달 갚을 돈", *MONEY),
    "loan_amount": ("빌릴 돈", *MONEY),
    "duration_months": ("기간", "개월", (12, 1)),
}
FEATURES = {
    **BASIC,
    "payment_burden": ("입금액 대비 갚을 돈", "%", (10, 5, 1, 0.1, 0.01)),
    "balance_avg_6m": ("6개월 평균 잔액", *MONEY),
    "balance_change": ("잔액의 한 달 평균 변화량", *MONEY),
    "late_interest": ("최근 거래의 연체 이자 건수", "건", (1,)),
    "negative_months": ("잔액이 마이너스인 달", "개월", (1,)),
}
# 0을 넘는지만 물을 때의 표현: (해당함, 해당 안 함)
YES_NO = {"late_interest": ("최근 거래에 연체 이자가 있", "최근 거래에 연체 이자가 없"),
          "negative_months": ("잔액이 마이너스인 달이 있", "잔액이 마이너스인 달이 없")}
MAX_BURDEN = 1000  # 입금이 거의 없는 고객의 상환 부담(%) 상한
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
          tree        나무 그림. 갈래는 {feature, label, cut, gain, yes, no}, 끝은 {decision, approve, reject, rule}
                      yes는 기준값을 넘는 쪽, rule은 rules의 순서 (경향이면 None)
    """
    used = [d for d in decisions if d["decision"] != "hold"]
    y = pd.Series([LEARN_AS[d["decision"]] for d in used], dtype=object)
    X = signals(pd.DataFrame(used, columns=None if used else ["decision", *BASIC]))
    result = {"estimated": True, "n_used": len(used)}

    if y.nunique() == 1:
        path = {"decision": y[0], "ranges": {}, "count": len(used)}
        leaf = {"decision": y[0], **_counts(y), "rule": 0}
        return {"kind": "all_same", "rules": [f"모두 {KOREAN[y[0]]}했습니다"],
                "match_rate": 1.0, "paths": [path], "tree": leaf, **result}

    if len(used) >= MIN_DECISIONS:
        # 한 규칙에 최소 2명(20명부터는 10%)은 들어가게 해서 한 명 때문에 생기는 규칙을 막는다
        tree = DecisionTreeClassifier(
            max_depth=MAX_DEPTH, min_samples_leaf=max(2, len(used) // 10), random_state=0
        ).fit(X.to_numpy(), y)
        root, paths = _grow(tree, X, y, 0, {})
        paths = sorted(paths, key=lambda p: -p["count"])
        for i, path in enumerate(paths):
            path.pop("leaf")["rule"] = i
        if len(paths) > 1:
            matched = sum((y[_mask(X, p)] == p["decision"]).sum() for p in paths)
            return {"kind": "rules", "rules": [_sentence(p) for p in paths],
                    "match_rate": round(float(matched / len(used)), 2), "paths": paths,
                    "tree": root, **result}
    return {"kind": "tendency", "rules": [_tendency(X, y)], "match_rate": None, "paths": [],
            "tree": None, **result}


def signals(rows: pd.DataFrame) -> pd.DataFrame:
    """고객 표에서 규칙에 쓸 값을 계산한다. 잔액 그래프나 거래내역 칸이 없으면 거기서 나오는 값은 뺀다."""
    X = rows.reindex(columns=list(BASIC)).astype(float)
    missing = X.columns[X.isna().any()].tolist()
    if missing:  # 칸 이름이 틀리거나 값이 빠지면 엉뚱한 규칙이 나오므로 바로 멈춘다
        raise ValueError(f"고객 정보에 빈 값이 있음: {missing}")
    income = X["monthly_income"].where(X["monthly_income"] > 0)
    X["payment_burden"] = (X["monthly_payment"] / income * 100).clip(upper=MAX_BURDEN).fillna(MAX_BURDEN)
    if "balance_avg_6m" in rows:
        X["balance_avg_6m"] = rows["balance_avg_6m"].astype(float)
    if "balance_series" in rows:
        X["balance_change"] = [(s[-1] - s[0]) / (len(s) - 1) if len(s) > 1 else 0.0 for s in rows["balance_series"]]
        X["negative_months"] = [float(sum(v < 0 for v in s)) for s in rows["balance_series"]]
    if "transactions" in rows:
        X["late_interest"] = [float(sum(t["label"] == "연체 이자" for t in ts)) for ts in rows["transactions"]]
    return X[[name for name in FEATURES if name in X]]


def apply_rules(rules: dict, X: pd.DataFrame) -> pd.Series:
    """규칙대로 찍은 도장. X는 signals의 결과. 모든 고객은 규칙 하나에만 해당한다."""
    decision = pd.Series("", index=X.index)
    for path in rules["paths"]:
        decision[_mask(X, path)] = path["decision"]
    return decision


def matched_rules(rules: dict, history: list[dict]) -> list[str | None]:
    """고객마다 해당하는 규칙 문장. 규칙이 없으면 None."""
    result = pd.Series([None] * len(history), dtype=object)
    if rules["paths"]:
        X = signals(pd.DataFrame(history))
        for text, path in zip(rules["rules"], rules["paths"]):
            result[_mask(X, path)] = text
    return result.tolist()


def evaluate_rules(rules: dict, played_ids=(), pool: pd.DataFrame | None = None) -> dict | None:
    """규칙을 플레이하지 않은 실제 고객에게 적용한 결과. 경향만 있으면 None.

    played_ids: 플레이어가 심사한 고객의 loan_id. pool을 안 넣으면 features.csv를 쓴다.
    반환: profit        이 규칙으로 하루(10명, 부실 3명)를 심사했을 때의 예상 손익 (만 원, 평소 점수)
          default_rate  승인한 고객의 부실률 (승인이 없으면 None)
          base_rate     전체 부실률. default_rate가 이보다 낮아야 잘 고른 것
          approved, customers  승인 수 / 적용한 고객 수
          verdicts      규칙별 "유효" / "반대 방향" / "유효하지 않음". rules와 순서가 같다
          matched       규칙별 {"customers": 해당 고객 수, "defaults": 그중 부실 수}. rules와 순서가 같다
    """
    if not rules["paths"]:
        return None
    pool = _load_pool() if pool is None else pool
    pool = pool[~pool["loan_id"].isin(list(played_ids))]
    bad, X = pool["default"] == 1, signals(pool)

    decision = apply_rules(rules, X)
    verdicts, matched = [], []
    for path in rules["paths"]:
        mask = _mask(X, path)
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


def _counts(y) -> dict:
    return {"approve": int((y == "approve").sum()), "reject": int((y == "reject").sum())}


def _impurity(y) -> float:
    """승인과 거절이 섞인 정도 x 고객 수. 갈라서 줄어든 만큼이 그 질문의 비중이다."""
    n = _counts(y)
    return 2 * n["approve"] * n["reject"] / len(y)


def _grow(tree, X, y, node, ranges) -> tuple[dict, list[dict]]:
    """나무를 따라 내려가며 (그림에 쓸 갈래, 갈래 끝마다 규칙 하나)를 만든다. X, y는 이 갈래에 온 고객만."""
    t = tree.tree_
    if t.children_left[node] == -1:  # 더 안 갈라지는 끝
        return _leaf(str(tree.classes_[t.value[node][0].argmax()]), y, ranges)

    name = X.columns[t.feature[node]]
    left = X[name] <= t.threshold[node]
    label, unit, steps = FEATURES[name]
    cut = _round_cut(X.loc[left, name].max(), X.loc[~left, name].min(), steps)
    low, high = ranges.get(name, [None, None])
    no, below = _grow(tree, X[left], y[left], t.children_left[node], {**ranges, name: [low, cut]})
    yes, above = _grow(tree, X[~left], y[~left], t.children_right[node], {**ranges, name: [cut, high]})
    paths = below + above
    if len({p["decision"] for p in paths}) == 1:  # 갈라도 결론이 같으면 하나로 합친다
        return _leaf(paths[0]["decision"], y, ranges)
    gain = _impurity(y) - _impurity(y[left]) - _impurity(y[~left])
    return {"feature": name, "label": label, "cut": f"{cut:,g}{unit}", "gain": round(gain, 4), "yes": yes, "no": no}, paths


def _leaf(decision, y, ranges):
    leaf = {"decision": decision, **_counts(y)}
    return leaf, [{"decision": decision, "ranges": ranges, "count": len(y), "leaf": leaf}]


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
        if name in YES_NO and (low, high) in ((0, None), (None, 0)):
            stem = YES_NO[name][0 if high is None else 1]
            parts.append((f"{stem}고", f"{stem}으면"))
            continue
        label, unit, _ = FEATURES[name]
        subject, object_ = f"{label}{'가' if name == 'late_interest' else '이'}", "를" if unit == "%" else "을"
        if high is None:
            parts.append((f"{subject} {low:,g}{unit}{object_} 넘고", f"{subject} {low:,g}{unit}{object_} 넘으면"))
        else:
            over = f"{low:,g}{unit}{object_} 넘고 " if low is not None else ""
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
            return f"{FEATURES[name][0]}{'가' if name == 'late_interest' else '이'} {word} 고객을 주로 승인했습니다"
    return "아직 뚜렷한 경향이 보이지 않습니다"


def _verdict(bad: pd.Series, mask: pd.Series, decision: str) -> str:
    """승인 규칙은 나머지보다 부실이 적어야, 거절 규칙은 많아야 유효. 뚜렷하게 거꾸로면 반대 방향, 우연이면 유효하지 않음."""
    table = [[(bad & mask).sum(), (~bad & mask).sum()], [(bad & ~mask).sum(), (~bad & ~mask).sum()]]
    good, opposite = ("less", "greater") if decision == "approve" else ("greater", "less")
    if fisher_exact(table, alternative=good)[1] < P_VALUE:
        return "유효"
    return "반대 방향" if fisher_exact(table, alternative=opposite)[1] < P_VALUE else "유효하지 않음"
