"""부실 예측 AI 학습 + 고객별 위험도와 SHAP. 02.features.py 다음에 실행.

로지스틱 회귀, 공용 XGBoost, 이벤트별 XGBoost 6개를 같은 5-fold x 5회로 비교하고, 게임에는 이벤트별 모델을 쓴다.
고객별 위험도와 SHAP은 그 고객을 빼고 학습한 모델 5개의 평균이다.

이벤트별 모델은 두 가지가 다르다. 정답(부실 여부)은 Berka 실제 기록 그대로다.
    입력    그 이벤트가 반영된 월 상환액과 상환 부담
    가중치  그 이벤트에서 부실을 놓친 손해 / 정상을 거절한 손해만큼 부실 고객을 무겁게 학습
가중치 때문에 부풀려진 위험도는 다시 확률로 되돌려, 이벤트별 거절 기준(break_even_risk)과 바로 비교한다.

출력 (data/processed/)
    ai_scores.csv    이벤트 6개 x 682명의 위험도(risk)와 신호별 SHAP (숨길 것)
    ai_metrics.json  교차검증 점수
SHAP 단위는 로그 오즈: 양수면 위험을 높인 신호, 음수면 낮춘 신호.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shap
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, f1_score,
                             recall_score, roc_auc_score)
from sklearn.model_selection import RepeatedStratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.core.events import EVENTS, apply_event  # noqa: E402
from backend.core.scoring import break_even_risk  # noqa: E402
from backend.core.scoring import score as stamp_profit  # noqa: E402

PROCESSED_DIR = Path("data/processed")
SEED = 42
N_SPLITS, N_REPEATS = 5, 5
CUTOFF = break_even_risk()  # 평소 점수에서 승인과 거절의 기대 손익이 같아지는 위험도 (약 0.206)

# 정답(default, status), 번호(loan_id, account_id), 대출일은 넣지 않는다.
# n_trans는 n_months와, net_month_mean은 월 입금-출금과, no_income_ratio는 months_no_income과 겹쳐서 뺐다
FEATURES = [
    "loan_amount", "duration_months", "monthly_payment", "payment_burden",
    "bal_mean", "bal_min", "bal_max", "balance_now", "bal_slope_30d", "neg_balance_cnt",
    "monthly_income", "out_month_mean", "in_out_ratio",
    "months_no_income", "n_months", "sanction_cnt",
]
# 부실이 76건뿐이라 나무를 얕게 잡는다. 점수를 보고 고른 값이 아니라 처음부터 정한 값.
XGB_PARAMS = {"n_estimators": 150, "max_depth": 3, "learning_rate": 0.05, "min_child_weight": 3,
              "subsample": 0.8, "colsample_bytree": 0.8, "reg_lambda": 5.0,
              "random_state": SEED, "n_jobs": 1}


def score(y, risk, cutoff=CUTOFF):
    """한 fold의 점수. recall과 f1은 cutoff 이상을 부실로 볼 때의 값."""
    guess = risk >= cutoff
    return {"pr_auc": average_precision_score(y, risk), "roc_auc": roc_auc_score(y, risk),
            "recall": recall_score(y, guess), "f1": f1_score(y, guess, zero_division=0),
            "brier": brier_score_loss(y, risk)}


def mean_profit(y, risk, event):
    """그 이벤트의 기준으로 승인·거절했을 때 고객 1명당 손익(만 원). 부실 비율은 실제(11.1%) 그대로다."""
    cutoff = break_even_risk(event)
    return float(np.mean([stamp_profit("reject" if r >= cutoff else "approve", bool(bad), event)
                          for r, bad in zip(risk, y)]))


def event_inputs(X, event):
    """이벤트가 반영된 입력. 게임 화면과 똑같이 apply_event로 상환액을 바꾼다."""
    paid = np.array([apply_event({"monthly_payment": p, "duration_months": m, "is_virtual": False}, event)["monthly_payment"]
                     for p, m in zip(X["monthly_payment"], X["duration_months"])])
    return X.assign(monthly_payment=paid, payment_burden=X["payment_burden"] * paid / X["monthly_payment"])


def summarize(rows):
    table = pd.DataFrame(rows)
    return {c: {"mean": round(float(table[c].mean()), 4), "std": round(float(table[c].std()), 4)} for c in table}


# 1. 데이터 읽기 (정렬해서 입력 순서가 달라도 결과가 같게)
data = pd.read_csv(PROCESSED_DIR / "features.csv").sort_values("loan_id").reset_index(drop=True)
assert len(data) == 682 and data["default"].sum() == 76
X, y = data[FEATURES], data["default"]

# 2. 교차검증: 모든 모델이 똑같은 분할을 쓴다
inputs = {event: event_inputs(X, event) for event in EVENTS}
risk = {event: np.zeros(len(X)) for event in EVENTS}
shap_values = {event: np.zeros((len(X), len(FEATURES))) for event in EVENTS}
tested = np.zeros(len(X), dtype=int)
fold_scores = {"logistic": [], "xgboost": []}
event_scores = {event: [] for event in EVENTS}

for train, test in RepeatedStratifiedKFold(n_splits=N_SPLITS, n_repeats=N_REPEATS,
                                           random_state=SEED).split(X, y):
    logistic = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
    logistic.fit(X.iloc[train], y.iloc[train])
    fold_scores["logistic"].append(score(y.iloc[test], logistic.predict_proba(X.iloc[test])[:, 1]))

    shared = xgb.XGBClassifier(**XGB_PARAMS).fit(X.iloc[train], y.iloc[train])  # 비교용 공용 모델
    shared_risk = shared.predict_proba(X.iloc[test])[:, 1]
    fold_scores["xgboost"].append(score(y.iloc[test], shared_risk))

    for event, X_event in inputs.items():
        cutoff = break_even_risk(event)
        ratio = (1 - cutoff) / cutoff  # 부실을 놓친 손해가 정상을 거절한 손해의 몇 배인지
        weight = np.where(y.iloc[train] == 1, ratio, 1.0)
        model = xgb.XGBClassifier(**XGB_PARAMS)
        model.fit(X_event.iloc[train], y.iloc[train], sample_weight=weight / weight.mean())
        weighted = model.predict_proba(X_event.iloc[test])[:, 1]
        fold_risk = weighted / (weighted + (1 - weighted) * ratio)  # 가중치를 빼고 확률로 되돌린다
        event_scores[event].append({**score(y.iloc[test], fold_risk, cutoff),
                                    "profit": mean_profit(y.iloc[test], fold_risk, event),
                                    "shared_profit": mean_profit(y.iloc[test], shared_risk, event)})

        # SHAP 합 + 기준값 = 가중치가 있는 위험도의 로그 오즈. 되돌려도 기준값만 바뀌고 신호별 SHAP은 같다
        explained = shap.TreeExplainer(model)(X_event.iloc[test])
        log_odds = explained.values.sum(axis=1) + explained.base_values
        assert np.allclose(1 / (1 + np.exp(-log_odds)), weighted, atol=1e-3)
        risk[event][test] += fold_risk
        shap_values[event][test] += explained.values
    tested[test] += 1

assert (tested == N_REPEATS).all(), "모든 고객이 반복마다 한 번씩 평가되어야 함"

# 3. 저장
tables = []
for event in EVENTS:
    table = pd.DataFrame(shap_values[event] / N_REPEATS, columns=[f"shap_{c}" for c in FEATURES]).round(4)
    table.insert(0, "loan_id", data["loan_id"])
    table.insert(1, "event", event)
    table.insert(2, "risk", (risk[event] / N_REPEATS).round(4))
    tables.append(table)
pd.concat(tables).to_csv(PROCESSED_DIR / "ai_scores.csv", index=False, encoding="utf-8-sig")

metrics = {"n": len(X), "n_default": int(y.sum()), "base_rate": round(float(y.mean()), 4),
           "cv": f"stratified {N_SPLITS}-fold x {N_REPEATS}", "cutoff": round(CUTOFF, 4)}
metrics.update({name: summarize(rows) for name, rows in fold_scores.items()})
metrics["events"] = {event: {"cutoff": round(break_even_risk(event), 4),
                             "mean_risk": round(float(risk[event].mean() / N_REPEATS), 4), **summarize(rows)}
                     for event, rows in event_scores.items()}
(PROCESSED_DIR / "ai_metrics.json").write_text(
    json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

# 4. 결과 출력
print(f"{metrics['cv']}, 실제 부실률 {y.mean():.3f}")
print(f"{'':10}" + "".join(f"{c:>16}" for c in ("pr_auc", "roc_auc", "recall", "f1", "brier")))
for name in fold_scores:
    print(f"{name:10}" + "".join(f"{v['mean']:>9.3f} ±{v['std']:.3f}" for v in metrics[name].values()))
print("\n이벤트별 모델 (손익은 고객 1명당 만 원, 괄호는 공용 모델)")
for event, m in metrics["events"].items():
    top = pd.Series(np.abs(shap_values[event]).mean(axis=0), index=FEATURES).nlargest(3).index
    print(f"{event:10} 기준 {m['cutoff']:.3f}  PR-AUC {m['pr_auc']['mean']:.3f}  "
          f"손익 {m['profit']['mean']:6.1f} ({m['shared_profit']['mean']:.1f})  SHAP 상위 {', '.join(top)}")
