"""부실 예측 AI 학습 + 고객별 위험도와 SHAP. 02.features.py 다음에 실행.

로지스틱 회귀와 XGBoost를 같은 5-fold x 5회로 비교하고, 게임에는 XGBoost 결과를 저장한다.
고객별 위험도와 SHAP은 그 고객을 빼고 학습한 모델 5개의 평균이다.

출력 (data/processed/)
    ai_scores.csv    682명의 위험도(risk)와 신호별 SHAP (숨길 것)
    ai_metrics.json  교차검증 점수
SHAP 단위는 로그 오즈: 양수면 위험을 높인 신호, 음수면 낮춘 신호.
"""
import json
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

PROCESSED_DIR = Path("data/processed")
SEED = 42
N_SPLITS, N_REPEATS = 5, 5
# 승인과 거절의 기대 손익이 같아지는 위험도 (약 0.206). 평소 금액은 config/events.json과 같다
# 승인 100(1-p) - 500p = 거절 -30(1-p)  →  p = 130 / 630
CUTOFF = 130 / 630

# 정답(default, status), 번호(loan_id, account_id), 대출일은 넣지 않는다.
# n_trans는 n_months와, net_month_mean은 월 입금-출금과, no_income_ratio는 months_no_income과 겹쳐서 뺐다
FEATURES = [
    "loan_amount", "duration_months", "monthly_payment", "payment_burden",
    "bal_mean", "bal_min", "bal_max", "balance_now", "bal_slope_30d", "neg_balance_cnt",
    "monthly_income", "out_month_mean", "in_out_ratio",
    "months_no_income", "n_months", "sanction_cnt",
]
# 부실이 76건뿐이라 나무를 얕게 잡는다. 점수를 보고 고른 값이 아니라 처음부터 정한 값.
# 위험도를 확률로 쓰므로 SMOTE나 scale_pos_weight로 부실 비중을 부풀리지 않는다
XGB_PARAMS = {"n_estimators": 150, "max_depth": 3, "learning_rate": 0.05, "min_child_weight": 3,
              "subsample": 0.8, "colsample_bytree": 0.8, "reg_lambda": 5.0,
              "random_state": SEED, "n_jobs": 1}


def score(y, risk):
    """한 fold의 점수. recall과 f1은 CUTOFF 이상을 부실로 볼 때의 값."""
    guess = risk >= CUTOFF
    return {"pr_auc": average_precision_score(y, risk), "roc_auc": roc_auc_score(y, risk),
            "recall": recall_score(y, guess), "f1": f1_score(y, guess, zero_division=0),
            "brier": brier_score_loss(y, risk)}


# 1. 데이터 읽기 (정렬해서 입력 순서가 달라도 결과가 같게)
data = pd.read_csv(PROCESSED_DIR / "features.csv").sort_values("loan_id").reset_index(drop=True)
assert len(data) == 682 and data["default"].sum() == 76
X, y = data[FEATURES], data["default"]

# 2. 교차검증: 두 모델이 똑같은 분할을 쓴다
risk = np.zeros(len(X))
shap_values = np.zeros((len(X), len(FEATURES)))
tested = np.zeros(len(X), dtype=int)
fold_scores = {"logistic": [], "xgboost": []}

for train, test in RepeatedStratifiedKFold(n_splits=N_SPLITS, n_repeats=N_REPEATS,
                                           random_state=SEED).split(X, y):
    logistic = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
    logistic.fit(X.iloc[train], y.iloc[train])
    fold_scores["logistic"].append(score(y.iloc[test], logistic.predict_proba(X.iloc[test])[:, 1]))

    model = xgb.XGBClassifier(**XGB_PARAMS)
    model.fit(X.iloc[train], y.iloc[train])
    fold_risk = model.predict_proba(X.iloc[test])[:, 1]
    fold_scores["xgboost"].append(score(y.iloc[test], fold_risk))

    # SHAP 합 + 기준값 = 위험도의 로그 오즈
    explained = shap.TreeExplainer(model)(X.iloc[test])
    log_odds = explained.values.sum(axis=1) + explained.base_values
    assert np.allclose(1 / (1 + np.exp(-log_odds)), fold_risk, atol=1e-3)
    risk[test] += fold_risk
    shap_values[test] += explained.values
    tested[test] += 1

assert (tested == N_REPEATS).all(), "모든 고객이 반복마다 한 번씩 평가되어야 함"
risk /= N_REPEATS
shap_values /= N_REPEATS

# 3. 저장
scores = pd.DataFrame(shap_values, columns=[f"shap_{c}" for c in FEATURES]).round(4)
scores.insert(0, "loan_id", data["loan_id"])
scores.insert(1, "risk", risk.round(4))
scores.to_csv(PROCESSED_DIR / "ai_scores.csv", index=False, encoding="utf-8-sig")

metrics = {"n": len(X), "n_default": int(y.sum()), "base_rate": round(float(y.mean()), 4),
           "cv": f"stratified {N_SPLITS}-fold x {N_REPEATS}", "cutoff": round(CUTOFF, 4),
           "mean_risk": round(float(risk.mean()), 4)}
for name, rows in fold_scores.items():
    table = pd.DataFrame(rows)
    metrics[name] = {c: {"mean": round(float(table[c].mean()), 4), "std": round(float(table[c].std()), 4)}
                     for c in table}
(PROCESSED_DIR / "ai_metrics.json").write_text(
    json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

# 4. 결과 출력
print(f"{metrics['cv']}, 실제 부실률 {y.mean():.3f}, XGBoost 평균 위험도 {risk.mean():.3f}")
print(f"{'':10}" + "".join(f"{c:>16}" for c in ("pr_auc", "roc_auc", "recall", "f1", "brier")))
for name in fold_scores:
    print(f"{name:10}" + "".join(f"{v['mean']:>9.3f} ±{v['std']:.3f}" for v in metrics[name].values()))
importance = pd.Series(np.abs(shap_values).mean(axis=0), index=FEATURES).sort_values(ascending=False)
print("\n평균 |SHAP| 상위 5개\n" + importance.head(5).round(3).to_string())
