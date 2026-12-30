"""리포트의 비교 자료: 혼동 행렬, AI 성적 비교, 고객 분포도, 행동 기록 분석.

모두 첫날부터 그날까지 찍은 도장(history)으로 계산한다.
history는 고객 한 명당 고객 정보 + {"day", "event", "decision", "profit", "is_default", "risk", "seconds", "viewed"}.
"""
from statistics import median

import pandas as pd

from backend.core.report import KOREAN, _compare
from backend.core.rules import apply_rules, signals
from backend.core.scoring import break_even_risk, score

# 내 규칙과 AI가 무엇을 봤는지 비교할 묶음 (이름: 규칙에 쓰는 값, AI 모델의 입력)
SIGNAL_GROUPS = {
    "잔액 수준": ({"balance_now", "balance_avg_6m"}, {"balance_now", "bal_mean", "bal_min", "bal_max"}),
    "잔액 추세": ({"balance_change"}, {"bal_slope_30d"}),
    "입금과 출금": ({"monthly_income"}, {"monthly_income", "out_month_mean", "in_out_ratio", "months_no_income"}),
    "대출 금액과 기간": ({"loan_amount", "monthly_payment", "duration_months"},
                  {"loan_amount", "monthly_payment", "duration_months"}),
    "상환 부담": ({"payment_burden"}, {"payment_burden"}),
    "연체와 마이너스": ({"late_interest", "negative_months"}, {"sanction_cnt", "neg_balance_cnt"}),
    "거래 기간": (set(), {"n_months"}),
}
VIEW_LABELS = {"balance_chart": "잔액 그래프", "transactions": "거래내역"}


def confusion_matrix(rows) -> dict:
    """rows는 (도장, 부실 여부) 목록. 보류와 사기는 승인도 거절도 아니라서 other로 센다."""
    count = {"approve_normal": 0, "approve_default": 0, "reject_normal": 0, "reject_default": 0, "other": 0}
    for decision, is_default in rows:
        count[f"{decision}_{'default' if is_default else 'normal'}" if decision in KOREAN else "other"] += 1
    return count


def compare_ai(history: list[dict]) -> dict | None:
    """같은 고객을 AI가 심사했다면. 위험도가 그날 이벤트의 손익 기준 이상이면 거절한다. AI 결과가 없으면 None.

    위험도는 그날 이벤트에 맞춰, 그 고객을 빼고 학습한 모델에서 나온 값이라 AI도 답을 미리 본 것이 아니다.
    """
    if any(h["risk"] is None for h in history):
        return None
    ai = ["reject" if h["risk"] >= break_even_risk(h["event"]) else "approve" for h in history]
    judged = [(h["decision"], a) for h, a in zip(history, ai) if h["decision"] in KOREAN]
    return {
        "my_profit": sum(h["profit"] for h in history),
        "ai_profit": sum(score(a, bool(h["is_default"]), h["event"]) for h, a in zip(history, ai)),
        "matrix": confusion_matrix((a, h["is_default"]) for h, a in zip(history, ai)),
        "judged": len(judged),
        "agreed": sum(mine == a for mine, a in judged),  # 보류를 뺀 도장 중 AI와 같은 수
    }


def duel(rules: dict, played_ids, pool: pd.DataFrame) -> dict | None:
    """심사하지 않은 실제 고객 전원을 내 규칙과 AI가 각각 심사한 결과 (평소 점수). 규칙이나 AI 결과가 없으면 None.

    실제 부실 비율(약 11%) 그대로라 전부 승인해도 이익이 난다. 그래서 '전부 승인'을 기준선으로 함께 준다.
    """
    pool = pool[~pool["loan_id"].isin(list(played_ids))]
    if not rules["paths"] or pool.empty or pool["risk"].isna().any():
        return None
    bad = pool["default"] == 1
    mine = apply_rules(rules, signals(pool))
    ai = pd.Series(["reject" if r >= break_even_risk() else "approve" for r in pool["risk"]], index=pool.index)

    def result(who, decision):
        approved = decision == "approve"
        return {"who": who, "profit": sum(score(d, bool(b)) for d, b in zip(decision, bad)),
                "approved": int(approved.sum()), "missed_defaults": int((approved & bad).sum()),
                "rejected_normals": int((~approved & ~bad).sum())}

    differ = mine != ai
    return {"customers": len(pool), "defaults": int(bad.sum()),
            "sides": [result("me", mine), result("ai", ai), result("all", pd.Series("approve", index=pool.index))],
            "differ": int(differ.sum()), "ai_right": int((differ & ((ai == "reject") == bad)).sum())}


def focus(rules: dict, history: list[dict]) -> list[dict] | None:
    """판단에서 각 묶음이 차지한 비중 (0~1). 나는 나무가 갈라질 때 줄어든 섞임, AI는 심사한 고객들의 SHAP 절댓값.

    규칙이 갈라지지 않았거나 AI 결과가 없으면 None.
    """
    gains, nodes = {}, [rules.get("tree")]
    while nodes:
        node = nodes.pop()
        if node and "feature" in node:
            gains[node["feature"]] = gains.get(node["feature"], 0) + node["gain"]
            nodes += [node["yes"], node["no"]]
    if not sum(gains.values()) or any(not h["shap"] for h in history):
        return None
    effects = {name: sum(abs(h["shap"].get(name, 0)) for h in history) for name in history[0]["shap"]}
    total = sum(effects.values())
    if not total:
        return None
    share = lambda values, names: round(sum(v for k, v in values.items() if k in names) / sum(values.values()), 3)
    return [{"label": label, "me": share(gains, mine), "ai": share(effects, ai)}
            for label, (mine, ai) in SIGNAL_GROUPS.items()]


def customer_map(history: list[dict]) -> list[dict]:
    """분포도의 점. x는 지금 잔액(만 원), y는 한 달 입금액 대비 매달 갚을 돈(%). 입금이 없으면 y는 None."""
    return [{
        "name": h["name"], "day": h["day"], "decision": h["decision"], "is_default": bool(h["is_default"]),
        "balance_now": h["balance_now"],
        "payment_burden": round(h["monthly_payment"] / h["monthly_income"] * 100, 1) if h["monthly_income"] > 0 else None,
    } for h in history]


def behavior(history: list[dict]) -> dict:
    """자료를 열어 봤을 때와 아닐 때, 오래 고민했을 때와 아닐 때의 정답률. 보류는 뺀다.

    한 게임은 30명뿐이고 어려운 고객일수록 오래 볼 수 있어서, 원인이 아니라 경향으로만 읽는다.
    """
    judged = [h for h in history if h["decision"] in KOREAN]
    items = [_split(f"{label} 열어 봄", "열지 않음", judged, lambda h, view=view: view in h["viewed"])
             for view, label in VIEW_LABELS.items()]
    middle = median(h["seconds"] for h in judged) if judged else 0
    items.append(_split(f"{middle:.0f}초보다 오래 고민함", f"{middle:.0f}초 이하", judged, lambda h: h["seconds"] > middle))
    return {"judged": len(judged), "median_seconds": round(middle, 1), "items": items}


def _split(yes_label, no_label, rows, test) -> dict:
    yes, no = [h for h in rows if test(h)], [h for h in rows if not test(h)]
    right = [sum((h["decision"] == "reject") == bool(h["is_default"]) for h in group) for group in (yes, no)]
    return {
        "status": _compare(right[0], len(yes), right[1], len(no)),
        "groups": [{"label": label, "count": len(group), "correct": n}
                   for label, group, n in zip((yes_label, no_label), (yes, no), right)],
    }
