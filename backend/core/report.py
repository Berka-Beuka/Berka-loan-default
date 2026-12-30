"""리포트에 보일 문구를 만든다. 모든 문구는 계산한 수치로만 채우고, 자유 서술은 넣지 않는다.

핵심 항목 (key_items). 항목마다 고정 슬롯 5개만 돌려준다.
    hidden_combos     화면 값 두 개가 겹칠 때 위험한 조건 (SHAP 상위 신호 → 실제 고객으로 검증)
    opportunity_cost  정상 고객을 거절해 놓친 돈, 유효하지 않은 규칙
    judgment_shift    판단이 한쪽으로 치우쳤는지, 이벤트에 따라 부실을 얼마나 막았는지
슬롯: status          valid(검증됨) / insignificant(우연과 구분 안 됨) / insufficient_sample(10건 미만)
      rule_text       규칙이나 조건
      stat_line       근거 수치
      cost_or_action  손익 (만 원)
      next_check      다음에 비교할 수치

연체 이자, 마이너스 잔액처럼 눈으로 바로 보이는 신호는 basic_checklist로 따로 준다.
history는 고객 한 명당 고객 정보 + {"day", "event", "decision", "profit", "is_default", "risk", "shap"}.
"""
import pandas as pd
from scipy.stats import fisher_exact
from sklearn.tree import DecisionTreeClassifier

from backend.core.events import EVENTS
from backend.core.rules import MIN_DECISIONS, P_VALUE, _mask
from backend.core.scoring import break_even_risk, score

KOREAN = {"approve": "승인", "reject": "거절"}
STATUS = {"유효": "valid", "유효하지 않음": "insignificant"}
SIMPLE_SIGNALS = {"sanction_cnt", "neg_balance_cnt"}  # 눈으로 바로 보여서 핵심 항목과 요인에서 뺀다
# SHAP 신호: (이름, 묶음). 비슷한 신호가 겹치지 않게 묶음마다 하나만 고른다
SIGNALS = {
    "balance_now": ("지금 잔액", "잔액"), "bal_mean": ("평균 잔액", "잔액"),
    "bal_min": ("최저 잔액", "잔액"), "bal_max": ("최고 잔액", "잔액"),
    "bal_slope_30d": ("잔액 추세", "추세"),
    "monthly_income": ("한 달 입금액", "입출금"), "out_month_mean": ("한 달 출금액", "입출금"),
    "in_out_ratio": ("입금/출금 비율", "입출금"), "months_no_income": ("입금 없는 달", "입출금"),
    "loan_amount": ("빌릴 돈", "상환"), "monthly_payment": ("매달 갚을 돈", "상환"),
    "duration_months": ("기간", "상환"), "payment_burden": ("입금액 대비 상환액", "상환"),
    "n_months": ("거래 기간", "이력"),
}
# 복합 조건에 쓸 신호: 심사 화면에 보이는 값만 (이름, 단위, 기준값 눈금)
ON_SCREEN = {
    "balance_now": ("지금 잔액", "만 원", 5),
    "bal_mean": ("6개월 평균 잔액", "만 원", 5),
    "bal_slope_30d": ("잔액 그래프의 한 달 평균 변화", "만 원", 5),
    "monthly_income": ("한 달 입금액", "만 원", 5),
    "loan_amount": ("빌릴 돈", "만 원", 50),
    "monthly_payment": ("매달 갚을 돈", "만 원", 1),
    "duration_months": ("기간", "개월", 12),
    "payment_burden": ("한 달 입금액 대비 매달 갚을 돈", "%", 5),
}
MAX_COMBOS = 2
MAX_BAD_RULES = 2


def key_items(history: list[dict], day: int | None, rule_items: list[dict], pool: pd.DataFrame) -> dict:
    """pool: 실제 고객 전체 (loan_id, default, shap, 화면에 보이는 값). day까지의 history를 쓴다.

    day가 None이면 하루가 아니라 history 전체를 한 번에 본다 (3일 종합 리포트).
    """
    today = [h for h in history if day in (None, h["day"])]
    # 정상 고객을 거절한 규칙부터
    bad_rules = sorted((r for r in rule_items if r["status"] == "insignificant"),
                       key=lambda r: "기회비용" not in r["cost_or_action"])
    return {
        "hidden_combos": hidden_combos(today, [h["loan_id"] for h in history], pool, "오늘" if day else "3일 동안"),
        "opportunity_cost": [_over_rejection(history), *bad_rules[:MAX_BAD_RULES]],
        "judgment_shift": [_bias(history), _event_defense(history, day) if day else _total_defense(history)],
    }


def describe_rules(rules: dict, result: dict | None, history: list[dict]) -> list[dict]:
    """find_rules, evaluate_rules 결과를 규칙마다 슬롯으로 바꾼다. rules["rules"]와 순서가 같다."""
    n_used = rules["n_used"]
    if result is None:  # 경향만 있어 검증할 규칙이 없다
        short = n_used < MIN_DECISIONS
        return [_slots(
            "insufficient_sample" if short else "insignificant", text,
            f"보류를 뺀 도장 {n_used}건, 검증 기준 {MIN_DECISIONS}건" if short
            else f"도장 {n_used}건에서 승인과 거절을 가르는 기준값 없음",
            f"지금까지 손익 {_won(sum(h['profit'] for h in history))}",
            f"규칙 검증까지 도장 {MIN_DECISIONS - n_used}건 부족" if short
            else "승인·거절을 가를 기준값 하나를 정해 적용하고 같은 표로 비교",
        ) for text in rules["rules"]]

    frame = pd.DataFrame(history)
    items = []
    for text, path, verdict, found in zip(rules["rules"], rules["paths"], result["verdicts"], result["matched"]):
        n, bad = found["customers"], found["defaults"]
        status = STATUS[verdict] if min(n_used, n) >= MIN_DECISIONS else "insufficient_sample"
        mine = frame[_mask(frame, path) & (frame["decision"] == path["decision"])].to_dict("records")
        cost = f"이 조건으로 {KOREAN[path['decision']]}한 {len(mine)}건 손익 {_won(sum(h['profit'] for h in mine))}"
        rejected = _good_rejected(mine)
        if rejected:
            cost += f", 그중 정상 {len(rejected)}명 거절의 기회비용 {_missed(rejected):,}만 원"
        if status == "insufficient_sample":
            check = (f"규칙 검증까지 도장 {MIN_DECISIONS - n_used}건 부족" if n_used < MIN_DECISIONS
                     else f"조건에 맞는 실제 고객이 {n}명뿐이라 기준값을 넓혀 비교")
        elif status == "insignificant":
            check = (f"이 조건을 뺀 뒤 정상 고객 거절 수를 {len(rejected)}명과 비교" if path["decision"] == "reject"
                     else f"이 조건을 뺀 뒤 승인 고객 부실률을 {_pct(bad / n)}와 비교")
        elif path["decision"] == "approve":
            check = f"이 조건으로 승인한 고객의 부실률이 {_pct(bad / n)} 이하로 유지되는지 비교"
        else:
            check = f"이 조건으로 거절한 고객 중 정상 비율이 {_pct(1 - bad / n)} 이하로 유지되는지 비교"
        items.append(_slots(
            status, text,
            f"심사하지 않은 실제 고객 {n}명의 부실률 {_pct(bad / n)} (전체 {_pct(result['base_rate'])})"
            if n else "심사하지 않은 실제 고객 중 해당하는 사람 0명", cost, check))
    return items


def hidden_combos(today: list[dict], played_ids, pool: pd.DataFrame, when: str = "오늘") -> list[dict]:
    """today에 나온 부실 고객에게서 겹친 위험 신호 두 개를 찾아, 심사하지 않은 실제 고객으로 확인한다.

    신호는 SHAP 순서로 고르고, 기준값은 SHAP이 위험 쪽으로 바뀌는 지점에서 정한다.
    valid: '둘 다 해당'이 '하나만 해당'보다 부실이 많고, 부실률이 거절이 이득인 선(break_even_risk)도 넘음.
    AI 결과(shap)가 없으면 빈 목록.
    """
    pool = pool[pool["shap"].notna()]
    if pool.empty:
        return []
    values, shap = _screen_values(pool), pd.DataFrame(pool["shap"].tolist(), index=pool.index)
    cuts = {name: cut for name, (_, _, step) in ON_SCREEN.items()
            if name in shap and (cut := _risk_cut(values[name], shap[name], step))}
    today_values = _screen_values(pd.DataFrame(today))

    losses = {}  # {(신호, 신호): 오늘 그 조건의 부실 고객에게서 난 손익}
    for i, h in enumerate(today):
        if not h["is_default"] or not h["shap"]:
            continue
        hit = {name: h["shap"][name] for name, cut in cuts.items()
               if h["shap"][name] > 0 and _over(today_values[name], cut).iloc[i]}
        pair = tuple(sorted(_one_per_group(hit)[:2]))
        if len(pair) == 2:
            losses[pair] = losses.get(pair, 0) + h["profit"]

    unseen = ~pool["loan_id"].isin(list(played_ids))
    bad = pool["default"] == 1
    items = []
    for a, b in sorted(losses, key=lambda p: (losses[p], p))[:MAX_COMBOS]:
        in_a, in_b = _over(values[a], cuts[a]), _over(values[b], cuts[b])
        both, one = unseen & in_a & in_b, unseen & (in_a ^ in_b)
        n, n_one = int(both.sum()), int(one.sum())
        if min(n, n_one) < MIN_DECISIONS:
            status = "insufficient_sample"
        else:
            table = [[(bad & both).sum(), (~bad & both).sum()], [(bad & one).sum(), (~bad & one).sum()]]
            worse = fisher_exact(table, alternative="greater")[1] < P_VALUE
            status = "valid" if worse and bad[both].mean() >= break_even_risk() else "insignificant"
        met = _over(today_values[a], cuts[a]) & _over(today_values[b], cuts[b])
        matched = [h for h, m in zip(today, met) if m]
        approved = [h for h in matched if h["decision"] == "approve"]
        rate = _pct(bad[both].mean()) if n else "-"
        rate_one = _pct(bad[one].mean()) if n_one else "-"
        items.append(_slots(
            status, f"{_condition(a, cuts[a])} + {_condition(b, cuts[b])}",
            f"둘 다 해당하는 실제 고객 {n}명의 부실률 {rate}, 하나만 해당하는 {n_one}명은 {rate_one}",
            f"{when} 이 조건의 고객 {len(matched)}명 중 {len(approved)}명 승인, "
            f"승인 손익 {_won(sum(h['profit'] for h in approved))}",
            {"valid": f"두 조건에 모두 걸린 고객의 승인 수를 {len(approved)}명과 비교",
             "insignificant": f"하나만 볼 때와 차이가 없거나 부실률이 거절 이득선 {_pct(break_even_risk())} 미만이라 매뉴얼에서 제외",
             "insufficient_sample": f"비교할 실제 고객이 {MIN_DECISIONS}명 미만이라 매뉴얼에서 제외"}[status]))
    return items


def wrong_note(h: dict) -> str:
    """틀린 고객 한 명의 설명: 손익 → AI 위험도 → SHAP 상위 요인 3개까지."""
    approved = h["decision"] == "approve"
    parts = [f"부실 승인 손실 {-h['profit']:,}만 원" if approved else f"정상 거절 기회비용 {_missed([h]):,}만 원"]
    if h["risk"] is None or not h["shap"]:
        return parts[0]
    line = break_even_risk(h["event"])
    ai = "reject" if h["risk"] >= line else "approve"
    parts.append(f"AI 위험도 {_pct(h['risk'])}, 기준 {_pct(line)}라 AI{'도' if ai == h['decision'] else '는'} {KOREAN[ai]}")
    skip = SIMPLE_SIGNALS | ({"bal_min"} if _went_negative(h) else set())
    sign = 1 if approved else -1  # 부실은 위험을 높인 요인, 정상은 위험을 낮춘 요인
    factors = _one_per_group({k: v * sign for k, v in h["shap"].items() if k not in skip and v * sign > 0})[:3]
    if factors:
        parts.append(f"위험을 {'높인' if approved else '낮춘'} 요인: " + " + ".join(SIGNALS[f][0] for f in factors))
    return " / ".join(parts)


def basic_checklist(today: list[dict]) -> list[dict]:
    """거래내역과 잔액 그래프에 바로 보이는 신호. 해당 고객 수와 그중 승인한 수."""
    checks = (("최근 거래에 연체 이자가 있음", lambda h: any(t["label"] == "연체 이자" for t in h["transactions"])),
              ("잔액 그래프에 마이너스인 달이 있음", _went_negative))
    result = []
    for label, check in checks:
        found = [h for h in today if check(h)]
        result.append({"label": label, "count": len(found),
                       "approved": sum(h["decision"] == "approve" for h in found)})
    return result


# ----- 아래는 이 파일 안에서만 쓰는 함수 -----

def _slots(status, rule_text, stat_line, cost_or_action, next_check) -> dict:
    return {"status": status, "rule_text": rule_text, "stat_line": stat_line,
            "cost_or_action": cost_or_action, "next_check": next_check}


def _pct(rate) -> str:
    return f"{rate:.1%}"


def _won(amount) -> str:
    return f"{amount:+,}만 원" if amount else "0만 원"


def _went_negative(h) -> bool:
    return min([h["balance_now"], *h["balance_series"]]) < 0


def _good_rejected(rows) -> list[dict]:
    return [h for h in rows if h["decision"] == "reject" and not h["is_default"]]


def _missed(rows) -> int:
    """정상 고객을 승인했다면 더 벌었을 돈 = 승인 수익 - 거절 점수 (그날 이벤트 점수)."""
    return sum(score("approve", False, h["event"]) - h["profit"] for h in rows)


def _compare(a, n_a, b, n_b, side="two-sided") -> str:
    """a/n_a와 b/n_b의 차이가 우연인지. 합쳐서 10건 미만이거나 한쪽이 비면 표본 부족."""
    if n_a + n_b < MIN_DECISIONS or not (n_a and n_b):
        return "insufficient_sample"
    p = fisher_exact([[a, n_a - a], [b, n_b - b]], alternative=side)[1]
    return "valid" if p < P_VALUE else "insignificant"


def _over_rejection(history) -> dict:
    """거절한 고객이 승인한 고객보다 정말 부실이 많았는지와, 정상 고객을 거절해 놓친 돈."""
    rejected = [h for h in history if h["decision"] == "reject"]
    approved = [h for h in history if h["decision"] == "approve"]
    good = _good_rejected(history)
    n_bad, n_bad_approved = len(rejected) - len(good), sum(bool(h["is_default"]) for h in approved)
    scored = [h for h in good if h["risk"] is not None]
    low = sum(h["risk"] < break_even_risk(h["event"]) for h in scored)
    parts = [f"거절 고객 부실률 {_pct(n_bad / len(rejected)) if rejected else '-'}",
             f"승인 고객 부실률 {_pct(n_bad_approved / len(approved)) if approved else '-'}"]
    penalty = -sum(h["profit"] for h in good)
    return _slots(
        _compare(n_bad, len(rejected), n_bad_approved, len(approved), "greater"),
        f"거절 {len(rejected)}건 중 정상 고객 {len(good)}명", ", ".join(parts),
        f"기회비용 {_missed(good):,}만 원 (놓친 이자 {_missed(good) - penalty:,} + 거절 감점 {penalty:,})",
        f"거절한 정상 고객 {len(scored)}명 중 AI가 승인으로 본 {low}명의 오답노트 요인 대조" if scored
        else f"정상 고객 거절 수를 {len(good)}명과 비교")


def _bias(history) -> dict:
    """부실을 승인한 비율과 정상을 거절한 비율 중 어느 쪽이 큰지 (보류 제외)."""
    judged = [h for h in history if h["decision"] in KOREAN]
    bad = [h for h in judged if h["is_default"]]
    good = [h for h in judged if not h["is_default"]]
    passed, blocked = [h for h in bad if h["decision"] == "approve"], _good_rejected(good)
    status = _compare(len(passed), len(bad), len(blocked), len(good))
    miss = len(passed) / len(bad) if bad else 0
    over = len(blocked) / len(good) if good else 0
    if status == "valid":
        text = "과잉 승인 쪽으로 치우침" if miss > over else "과잉 거절 쪽으로 치우침"
    else:
        text = "승인·거절 어느 쪽으로도 치우쳤다고 확인되지 않음"
    loss, missed = -sum(h["profit"] for h in passed), _missed(blocked)
    return _slots(
        status, text,
        f"부실 {len(bad)}명 중 {len(passed)}명 승인({_pct(miss)}), 정상 {len(good)}명 중 {len(blocked)}명 거절({_pct(over)})",
        f"부실 승인 손실 {loss:,}만 원, 정상 거절 기회비용 {missed:,}만 원",
        f"더 큰 쪽인 부실 승인 비율을 {_pct(miss)}와 비교" if loss >= missed
        else f"더 큰 쪽인 정상 거절 비율을 {_pct(over)}와 비교")


def _event_defense(history, day) -> dict:
    """날마다 부실 고객을 승인하지 않은 비율(방어율)과, 이벤트 때문에 달라진 손실."""
    counts = _defense_counts(history)
    event, safe, n = counts[day]
    before = [c for d, c in counts.items() if d < day]
    name = EVENTS[event]["name"]
    rate = _pct(safe / n) if n else "-"
    return _slots(
        _compare(safe, n, sum(c[1] for c in before), sum(c[2] for c in before)),
        f"{name}: 부실 고객 {n}명 중 {safe}명 방어",
        _defense_line(counts), _passed_cost([h for h in history if h["day"] == day]),
        f"이벤트가 바뀐 판의 방어율을 {rate}와 비교")


def _total_defense(history) -> dict:
    """3일 전체의 방어율과, 마지막 판의 방어율이 앞 판들과 달라졌는지."""
    counts = _defense_counts(history)
    *before, (_, safe, n) = [counts[d] for d in sorted(counts)]
    safe_before, n_before = sum(c[1] for c in before), sum(c[2] for c in before)
    status = _compare(safe, n, safe_before, n_before)
    if status == "valid":
        text = f"마지막 판의 방어율이 앞 판들보다 {'높음' if safe / n > safe_before / n_before else '낮음'}"
    else:
        text = "마지막 판의 방어율이 앞 판들과 달라졌다고 확인되지 않음"
    rates = {d: s / m for d, (_, s, m) in counts.items() if m}
    worst = min(rates, key=rates.get, default=None)
    return _slots(
        status, text,
        f"3일 동안 부실 고객 {n + n_before}명 중 {safe + safe_before}명 방어, {_defense_line(counts)}",
        _passed_cost(history),
        f"방어율이 가장 낮은 {worst}판({EVENTS[counts[worst][0]]['name']})의 {_pct(rates[worst])}와 다음 게임을 비교"
        if rates else "부실 고객이 나온 판의 방어율을 비교")


def _defense_counts(history) -> dict:
    """{날짜: (이벤트, 막은 수, 부실 수)}"""
    counts = {}
    for h in history:
        event, safe, n = counts.get(h["day"], (h["event"], 0, 0))
        if h["is_default"]:
            safe, n = safe + (h["decision"] != "approve"), n + 1
        counts[h["day"]] = (event, safe, n)
    return counts


def _defense_line(counts) -> str:
    return "방어율 " + " → ".join(f"{d}판 {EVENTS[e]['name']} {_pct(s / m) if m else '-'}"
                                  for d, (e, s, m) in sorted(counts.items()))


def _passed_cost(rows) -> str:
    """승인한 부실 고객의 손익을 평소 점수와 비교한 문구."""
    passed = [h for h in rows if h["is_default"] and h["decision"] == "approve"]
    usual = sum(score("approve", True) for _ in passed)
    return f"부실 승인 손익 {_won(sum(h['profit'] for h in passed))} (평소 점수라면 {_won(usual)})"


def _screen_values(rows: pd.DataFrame) -> pd.DataFrame:
    """심사 화면에 보이는 값에서 ON_SCREEN 신호를 계산한다."""
    values = rows[["balance_now", "monthly_income", "loan_amount", "monthly_payment", "duration_months"]].astype(float)
    return values.assign(
        bal_mean=rows["balance_avg_6m"].astype(float),
        bal_slope_30d=[(s[-1] - s[0]) / (len(s) - 1) if len(s) > 1 else 0.0 for s in rows["balance_series"]],
        payment_burden=(values["monthly_payment"] / values["monthly_income"] * 100),
    )


def _risk_cut(value: pd.Series, shap: pd.Series, step: int) -> tuple[str, float] | None:
    """SHAP이 양수(위험)인 고객을 가장 잘 가르는 기준값. ("<=", 100)이면 100 이하가 위험."""
    risky = shap > 0
    tree = DecisionTreeClassifier(max_depth=1, min_samples_leaf=MIN_DECISIONS, class_weight="balanced",
                                  random_state=0).fit(value.to_numpy().reshape(-1, 1), risky)
    if tree.tree_.node_count == 1:
        return None
    low = value <= tree.tree_.threshold[0]
    # 읽기 쉬운 눈금으로 맞춘다. 검증도 맞춘 값으로 하므로 결과와 어긋나지 않는다
    return ("<=" if risky[low].mean() > risky[~low].mean() else ">", round(tree.tree_.threshold[0] / step) * step)


def _over(value: pd.Series, cut) -> pd.Series:
    side, limit = cut
    return value <= limit if side == "<=" else value > limit


def _condition(name, cut) -> str:
    label, unit, _ = ON_SCREEN[name]
    return f"{label} {cut[1]:,g}{unit} {'이하' if cut[0] == '<=' else '초과'}"


def _one_per_group(strength: dict) -> list[str]:
    """값이 큰 순서로, 묶음마다 하나씩."""
    chosen = {}
    for name in sorted(strength, key=lambda k: (-strength[k], k)):
        chosen.setdefault(SIGNALS[name][1], name)
    return list(chosen.values())
