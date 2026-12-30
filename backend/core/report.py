"""리포트에 보일 분석 결과를 계산한다. 설명 문장은 만들지 않는다 (글은 writer.py의 LLM이 쓴다).

핵심 항목 (key_items)
    opportunity_cost  정상 고객을 거절해 놓친 돈
    judgment_shift    판단이 한쪽으로 치우쳤는지, 이벤트에 따라 부실을 얼마나 막았는지
항목마다 status     valid(검증됨) / reversed(뚜렷하지만 기대와 반대 방향) / insignificant(우연과 구분 안 됨)
                     / insufficient_sample(10건 미만)
         rule_text  규칙, 조건, 항목 이름
         facts      [{"label", "value"}]. 화면의 수치 표와 LLM의 근거로 같이 쓴다

숨은 신호는 blindspot.py가 찾는다.
history는 고객 한 명당 고객 정보 + {"day", "event", "decision", "profit", "is_default", "risk", "shap"}.
"""
import pandas as pd
from scipy.stats import fisher_exact

from backend.core.events import EVENTS
from backend.core.rules import MIN_DECISIONS, P_VALUE, _mask, signals
from backend.core.scoring import break_even_risk, score

KOREAN = {"approve": "승인", "reject": "거절"}
STATUS = {"유효": "valid", "반대 방향": "reversed", "유효하지 않음": "insignificant"}
SIGNALS = {  # SHAP 신호의 이름
    "balance_now": "지금 잔액", "bal_mean": "평균 잔액", "bal_min": "최저 잔액", "bal_max": "최고 잔액",
    "bal_slope_30d": "잔액 추세", "monthly_income": "한 달 입금액", "out_month_mean": "한 달 출금액",
    "in_out_ratio": "입금/출금 비율", "months_no_income": "입금 없는 달", "loan_amount": "빌릴 돈",
    "monthly_payment": "매달 갚을 돈", "duration_months": "기간", "payment_burden": "입금액 대비 상환액",
    "n_months": "거래 기간", "sanction_cnt": "연체 이자 기록", "neg_balance_cnt": "마이너스 잔액",
}
# 모델 입력과 심사 화면의 값이 똑같은 신호 (단위). 나머지는 계산 기간이 달라 값을 보여 주지 않는다
SAME_ON_SCREEN = {"balance_now": "만 원", "monthly_income": "만 원", "loan_amount": "만 원", "monthly_payment": "만 원",
                  "duration_months": "개월", "payment_burden": "%"}
N_FACTORS = 5


def key_items(history: list[dict], day: int | None) -> dict:
    """day까지의 history를 쓴다. day가 None이면 하루가 아니라 3일 전체를 본다 (종합 리포트)."""
    return {
        "opportunity_cost": [_over_rejection(history)],
        "judgment_shift": [_bias(history), _event_defense(history, day) if day else _total_defense(history)],
    }


def describe_rules(rules: dict, result: dict | None, history: list[dict]) -> list[dict]:
    """find_rules, evaluate_rules 결과를 규칙마다 슬롯으로 바꾼다. rules["rules"]와 순서가 같다."""
    n_used = rules["n_used"]
    if result is None:  # 경향만 있어 검증할 규칙이 없다
        status = "insufficient_sample" if n_used < MIN_DECISIONS else "insignificant"
        return [_item(status, text, {
            "보류를 뺀 도장": f"{n_used}건", "규칙 검증에 필요한 도장": f"{MIN_DECISIONS}건",
            "지금까지 손익": _won(sum(h["profit"] for h in history))}) for text in rules["rules"]]

    frame = signals(pd.DataFrame(history))
    items = []
    for text, path, verdict, found in zip(rules["rules"], rules["paths"], result["verdicts"], result["matched"]):
        n, bad = found["customers"], found["defaults"]
        status = STATUS[verdict] if min(n_used, n) >= MIN_DECISIONS else "insufficient_sample"
        mine = [h for h, hit in zip(history, _mask(frame, path)) if hit and h["decision"] == path["decision"]]
        facts = {"새 고객 중 해당": f"{n}명", "그중 부실률": _rate(bad, n), "전체 부실률": _pct(result["base_rate"]),
                 f"이 조건으로 내가 {KOREAN[path['decision']]}": f"{len(mine)}건",
                 "그 손익": _won(sum(h["profit"] for h in mine))}
        rejected = _good_rejected(mine)
        if rejected:
            facts["그중 거절한 정상 고객"] = f"{len(rejected)}명"
            facts["놓친 돈"] = f"{_missed(rejected):,}만 원"
        items.append(_item(status, text, facts))
    return items


def explain_wrong(h: dict) -> dict:
    """틀린 고객 한 명: 손익, AI 위험도와 거절 기준, SHAP이 큰 신호 5개와 나머지의 합 (로그 오즈, 양수면 위험을 높임)."""
    result = {"profit": h["profit"], "missed": 0 if h["decision"] == "approve" else _missed([h]),
              "risk": None, "cutoff": None, "ai_decision": None, "factors": [], "rest": 0.0}
    if h["risk"] is None or not h["shap"]:
        return result
    cutoff, shap = break_even_risk(h["event"]), h["shap"]
    top = sorted(shap, key=lambda k: (-abs(shap[k]), k))[:N_FACTORS]
    values = {**h, "payment_burden": h["monthly_payment"] / h["monthly_income"] * 100 if h["monthly_income"] > 0 else None}
    return {**result, "risk": h["risk"], "cutoff": round(cutoff, 4),
            "ai_decision": "reject" if h["risk"] >= cutoff else "approve",
            "factors": [{"label": SIGNALS[k], "effect": round(shap[k], 3),
                         "value": f"{values[k]:,.4g}{SAME_ON_SCREEN[k]}"
                         if k in SAME_ON_SCREEN and values.get(k) is not None else None} for k in top],
            "rest": round(sum(v for k, v in shap.items() if k not in top), 3)}


# ----- 아래는 이 파일 안에서만 쓰는 함수 -----

def _item(status, rule_text, facts: dict) -> dict:
    return {"status": status, "rule_text": rule_text, "facts": [{"label": k, "value": v} for k, v in facts.items()]}


def _rate(part, whole) -> str:
    return _pct(part / whole) if whole else "-"


def _pct(rate) -> str:
    return f"{rate:.1%}"


def _won(amount) -> str:
    return f"{amount:+,}만 원" if amount else "0만 원"


def _good_rejected(rows) -> list[dict]:
    return [h for h in rows if h["decision"] == "reject" and not h["is_default"]]


def _missed(rows) -> int:
    """정상 고객을 승인했다면 더 벌었을 돈 = 승인 수익 - 거절 점수 (그날 이벤트 점수)."""
    return sum(score("approve", False, h["event"]) - h["profit"] for h in rows)


def _compare(a, n_a, b, n_b, side="two-sided") -> str:
    """a/n_a와 b/n_b의 차이가 우연인지. 합쳐서 10건 미만이거나 한쪽이 비면 표본 부족.

    side가 "greater"면 a쪽이 커야 valid이고, 뚜렷하게 작으면 reversed.
    """
    if n_a + n_b < MIN_DECISIONS or not (n_a and n_b):
        return "insufficient_sample"
    table = [[a, n_a - a], [b, n_b - b]]
    if fisher_exact(table, alternative=side)[1] < P_VALUE:
        return "valid"
    if side == "greater" and fisher_exact(table, alternative="less")[1] < P_VALUE:
        return "reversed"
    return "insignificant"


def _over_rejection(history) -> dict:
    """거절한 고객이 승인한 고객보다 정말 부실이 많았는지와, 정상 고객을 거절해 놓친 돈."""
    rejected = [h for h in history if h["decision"] == "reject"]
    approved = [h for h in history if h["decision"] == "approve"]
    good = _good_rejected(history)
    n_bad, n_bad_approved = len(rejected) - len(good), sum(bool(h["is_default"]) for h in approved)
    scored = [h for h in good if h["risk"] is not None]
    penalty = -sum(h["profit"] for h in good)
    facts = {"거절한 고객": f"{len(rejected)}명", "그중 정상 고객": f"{len(good)}명",
             "거절 고객 부실률": _rate(n_bad, len(rejected)), "승인 고객 부실률": _rate(n_bad_approved, len(approved)),
             "놓친 이자": f"{_missed(good) - penalty:,}만 원", "거절 감점": f"{penalty:,}만 원",
             "기회비용 합계": f"{_missed(good):,}만 원"}
    if scored:
        facts["AI라면 승인했을 고객"] = f"{sum(h['risk'] < break_even_risk(h['event']) for h in scored)}명"
    return _item(_compare(n_bad, len(rejected), n_bad_approved, len(approved), "greater"), "정상 고객을 거절한 비용", facts)


def _bias(history) -> dict:
    """부실을 승인한 비율과 정상을 거절한 비율 중 어느 쪽이 큰지 (보류 제외)."""
    judged = [h for h in history if h["decision"] in KOREAN]
    bad = [h for h in judged if h["is_default"]]
    good = [h for h in judged if not h["is_default"]]
    passed, blocked = [h for h in bad if h["decision"] == "approve"], _good_rejected(good)
    status = _compare(len(passed), len(bad), len(blocked), len(good))
    miss = len(passed) / len(bad) if bad else 0
    over = len(blocked) / len(good) if good else 0
    text = "승인·거절 치우침"
    if status == "valid":
        text = "과잉 승인 쪽으로 치우침" if miss > over else "과잉 거절 쪽으로 치우침"
    return _item(status, text, {
        "부실 고객 중 승인": f"{len(passed)}/{len(bad)}명 ({_rate(len(passed), len(bad))})",
        "정상 고객 중 거절": f"{len(blocked)}/{len(good)}명 ({_rate(len(blocked), len(good))})",
        "부실 승인 손실": f"{-sum(h['profit'] for h in passed):,}만 원", "정상 거절 기회비용": f"{_missed(blocked):,}만 원"})


def _event_defense(history, day) -> dict:
    """날마다 부실 고객을 승인하지 않은 비율(방어율)과, 이벤트 때문에 달라진 손실."""
    counts = _defense_counts(history)
    event, safe, n = counts[day]
    before = [c for d, c in counts.items() if d < day]
    return _item(
        _compare(safe, n, sum(c[1] for c in before), sum(c[2] for c in before)),
        f"{EVENTS[event]['name']} 상황의 부실 방어",
        {**_defense_facts(counts), **_passed_cost([h for h in history if h["day"] == day])})


def _total_defense(history) -> dict:
    """3일 전체의 방어율과, 마지막 판의 방어율이 앞 판들과 달라졌는지."""
    counts = _defense_counts(history)
    *before, (_, safe, n) = [counts[d] for d in sorted(counts)]
    safe_before, n_before = sum(c[1] for c in before), sum(c[2] for c in before)
    return _item(_compare(safe, n, safe_before, n_before), "DAY별 부실 방어",
                 {"막은 부실 고객": f"{safe + safe_before}/{n + n_before}명", **_defense_facts(counts), **_passed_cost(history)})


def _defense_counts(history) -> dict:
    """{날짜: (이벤트, 막은 수, 부실 수)}"""
    counts = {}
    for h in history:
        event, safe, n = counts.get(h["day"], (h["event"], 0, 0))
        if h["is_default"]:
            safe, n = safe + (h["decision"] != "approve"), n + 1
        counts[h["day"]] = (event, safe, n)
    return counts


def _defense_facts(counts) -> dict:
    return {f"DAY {d} {EVENTS[e]['name']}": f"{s}/{m}명 막음" for d, (e, s, m) in sorted(counts.items())}


def _passed_cost(rows) -> dict:
    """승인한 부실 고객의 손익을 평소 점수와 비교한다."""
    passed = [h for h in rows if h["is_default"] and h["decision"] == "approve"]
    return {"부실 승인 손익": _won(sum(h["profit"] for h in passed)),
            "평소 점수였다면": _won(sum(score("approve", True) for _ in passed))}
