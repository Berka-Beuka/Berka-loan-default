"""내 규칙이 놓친 숨은 신호를 찾는다. 화면의 값 하나만 봐서는 안 보이고, 값들을 견줘 봐야 드러나는 것만 다룬다.

    trap    내 규칙이라면 승인했을 고객 중 부실이 몰린 조건 (겉보기엔 안전한 함정)
    missed  내 규칙이라면 거절했을 고객 중 정상이 몰린 조건 (놓친 좋은 고객)

심사하지 않은 실제 고객을 반으로 나눠, 한쪽에서 조건을 찾고 다른 쪽에서 확인한다.
찾을 때 본 고객으로 다시 채점하면 우연히 맞은 조건도 그럴듯해 보이기 때문이다. 돌려주는 수치는 모두 확인한 쪽의 값이다.
"""
import numpy as np
import pandas as pd
from scipy.stats import fisher_exact

from backend.core.rules import BASIC, MIN_DECISIONS, P_VALUE, apply_rules, signals
from backend.core.scoring import break_even_risk

# 숨은 신호: (무엇이, 무엇의 몇 배)
HIDDEN = {
    "swing": ("6개월 동안 가장 많았던 달과 적었던 달의 잔액 차이", "평균 잔액"),
    "low_cover": ("6개월 중 가장 적었던 달의 잔액", "매달 갚을 돈"),
    "low_vs_avg": ("6개월 중 가장 적었던 달의 잔액", "평균 잔액"),
    "now_vs_avg": ("지금 잔액", "6개월 평균 잔액"),
    "loan_vs_avg": ("빌릴 돈", "6개월 평균 잔액"),
    "bigout_vs_now": ("최근 거래 중 가장 큰 출금", "지금 잔액"),
}
MIN_GROUP = 15  # 조건을 찾을 때 양쪽에 있어야 하는 최소 고객 수
QUANTILES = np.arange(0.1, 0.95, 0.05)
KINDS = {"trap": ("approve", 1), "missed": ("reject", 0)}  # (내 규칙의 도장, 몰려 있는지 볼 실제 결과)


def hidden_signals(rows: pd.DataFrame) -> pd.DataFrame:
    """고객 표(원래 칸)에서 숨은 신호를 계산한다. 나누는 값이 1만 원보다 작으면 1만 원으로 본다."""
    series = rows["balance_series"]
    low, high = series.map(min).astype(float), series.map(max).astype(float)
    average, now = rows["balance_avg_6m"].astype(float).clip(lower=1), rows["balance_now"].astype(float)
    biggest = rows["transactions"].map(lambda ts: max([-t["amount"] for t in ts if t["amount"] < 0], default=0.0))
    return pd.DataFrame({
        "swing": (high - low) / average,
        "low_cover": low / rows["monthly_payment"].astype(float).clip(lower=1),
        "low_vs_avg": low / average,
        "now_vs_avg": now / average,
        "loan_vs_avg": rows["loan_amount"].astype(float) / average,
        "bigout_vs_now": biggest / now.clip(lower=1),
    }, index=rows.index)


def find_blind_spots(rules: dict, history: list[dict], pool: pd.DataFrame, upcoming=()) -> list[dict]:
    """rules는 find_rules의 결과. upcoming은 이 게임에서 앞으로 나올 고객(loan_id)이라 예시로 보여 주지 않는다."""
    if not rules["paths"]:
        return []
    rest = pool[~pool["loan_id"].isin([h["loan_id"] for h in history])].sort_values("loan_id").reset_index(drop=True)
    mine, hidden = apply_rules(rules, signals(rest)), hidden_signals(rest)
    search = pd.Series(np.random.default_rng(0).permutation(len(rest)) < len(rest) / 2)  # 찾는 쪽. 항상 같게 나눈다

    played = pd.DataFrame(history)
    played_hidden = hidden_signals(played)
    spots = []
    for kind, (stamp, target) in KINDS.items():
        group, hit = mine == stamp, rest["default"] == target
        found = _search(hidden[group & search], hit[group & search])
        if found is None:
            continue
        name, side, cut = found
        inside = _meets(hidden[name], side, cut)
        yes, no = group & ~search & inside, group & ~search & ~inside
        n, n_other = int(yes.sum()), int(no.sum())
        a, b = int((hit & yes).sum()), int((hit & no).sum())
        if min(n, n_other) < MIN_DECISIONS:
            status = "insufficient_sample"
        else:
            p = fisher_exact([[a, n - a], [b, n_other - b]], alternative="greater")[1]
            status = "valid" if p < P_VALUE else "insignificant"
        met = [h for h, m in zip(history, _meets(played_hidden[name], side, cut)) if m and h["decision"] == stamp]
        risk = rest["risk"][yes]
        what, base = HIDDEN[name]
        spots.append({
            "kind": kind, "status": status, "signal": what, "base": base, "side": side, "cut": cut,
            "text": f"{what}{_josa(what)} {base}의 {cut:g}배{'를 넘음' if side == '>' else ' 이하'}",
            "matched": {"customers": n, "defaults": int((rest["default"][yes] == 1).sum())},
            "others": {"customers": n_other, "defaults": int((rest["default"][no] == 1).sum())},
            # 같은 고객들을 AI는 몇 명 거절하는지 (AI 학습 전이면 None)
            "ai_rejected": None if risk.isna().any() else int((risk >= break_even_risk()).sum()),
            "mine": {"count": len(met), "wrong": sum(bool(h["is_default"]) == (kind == "trap") for h in met),
                     "profit": sum(h["profit"] for h in met)},
            "twins": _twins(rest, hidden[name], yes & hit, no & ~hit, upcoming) if status == "valid" else [],
        })
    return spots


# ----- 아래는 이 파일 안에서만 쓰는 함수 -----

def _meets(values: pd.Series, side: str, cut: float) -> pd.Series:
    return values > cut if side == ">" else values <= cut


def _search(X: pd.DataFrame, hit: pd.Series):
    """hit이 가장 뚜렷하게 몰린 (신호, 방향, 기준값). 양쪽에 고객이 충분한 조건이 없으면 None."""
    best = None
    for name in X:
        for cut in sorted({round(float(q), 1) for q in X[name].quantile(QUANTILES)}):
            for side in ("<=", ">"):
                m = _meets(X[name], side, cut)
                n, n_other = int(m.sum()), int((~m).sum())
                if min(n, n_other) < MIN_GROUP:
                    continue
                a, b = int((hit & m).sum()), int((hit & ~m).sum())
                p = fisher_exact([[a, n - a], [b, n_other - b]], alternative="greater")[1]
                if best is None or p < best[0]:
                    best = (p, name, side, cut)
    return best and best[1:]


def _twins(rest, values, inside, outside, upcoming) -> list[dict]:
    """화면의 값은 가장 비슷한데 숨은 신호와 실제 결과가 갈린 두 고객. 이름은 넣지 않는다."""
    free = ~rest["loan_id"].isin(list(upcoming))
    X = rest[list(BASIC)].astype(float)
    X = (X - X.mean()) / X.std(ddof=0).replace(0, 1)
    A, B = X[inside & free], X[outside & free]
    if A.empty or B.empty:
        return []
    distance = ((A.to_numpy()[:, None] - B.to_numpy()[None]) ** 2).sum(axis=2)
    i, j = np.unravel_index(distance.argmin(), distance.shape)
    return [{**{k: float(rest.at[row, k]) for k in BASIC}, "balance_series": rest.at[row, "balance_series"],
             "is_default": bool(rest.at[row, "default"]), "ratio": round(float(values[row]), 2)}
            for row in (A.index[i], B.index[j])]


def _josa(word: str) -> str:
    return "이" if (ord(word[-1]) - ord("가")) % 28 else "가"
