"""위험 신호 계산 + 시연용 고객 30명 뽑기. 01.preprocess.py 다음에 실행.

출력 (data/processed/)
    features.csv       682건 전체, 정답 포함 (학습용)
    customers_30.csv   시연용 30명, 정답 없음 (화면용)
    answers_30.csv     시연용 30명의 정답 (숨길 것)
금액 단위는 모두 만 원 (소수 둘째 자리 = 100원)
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.core.sampler import sample_customers  # noqa: E402

PROCESSED_DIR = Path("data/processed")
SEED = 42
WON_PER_CZK = 50  # Berka 금액 1 = 50원으로 가정
RENAME = {"amount": "loan_amount", "duration": "duration_months", "payments": "monthly_payment",
          "bal_last": "balance_now", "in_month_mean": "monthly_income"}
MONEY_COLS = ["loan_amount", "monthly_payment", "bal_mean", "bal_min", "bal_max", "balance_now",
              "bal_slope_30d", "monthly_income", "out_month_mean", "net_month_mean"]


def balance_slope(g):
    """잔액 추세 (30일당 변화량). 거래일이 하루뿐이면 0."""
    days = (g["trans_date"] - g["trans_date"].min()).dt.days
    return np.polyfit(days, g["balance"], 1)[0] * 30 if days.nunique() > 1 else 0.0


def save(df, name):
    df.to_csv(PROCESSED_DIR / name, index=False, encoding="utf-8-sig")


# 1. 데이터 읽기
loans = pd.read_csv(PROCESSED_DIR / "loans.csv", parse_dates=["loan_date"])
trans = pd.read_csv(PROCESSED_DIR / "trans_before_loan.csv", parse_dates=["trans_date"], low_memory=False)
is_income = trans["type"] == "PRIJEM"
trans["in_amt"] = trans["amount"].where(is_income, 0.0)
trans["out_amt"] = trans["amount"].where(~is_income, 0.0)
trans["month"] = trans["trans_date"].dt.year * 12 + trans["trans_date"].dt.month
trans["is_negative"] = trans["balance"] < 0
trans["is_sanction"] = trans["k_symbol"] == "SANKC. UROK"  # 연체이자

# 2. 계좌별 위험 신호
g = trans.groupby("account_id")
feat = g.agg(
    bal_mean=("balance", "mean"), bal_min=("balance", "min"),
    bal_max=("balance", "max"), bal_last=("balance", "last"),
    neg_balance_cnt=("is_negative", "sum"),
)
feat["bal_slope_30d"] = g[["trans_date", "balance"]].apply(balance_slope)
feat["n_trans"] = g.size()

# 월평균 입출금 (거래가 없는 달도 0원으로 쳐서 나눈다)
feat["n_months"] = g["month"].max() - g["month"].min() + 1
feat["in_month_mean"] = g["in_amt"].sum() / feat["n_months"]
feat["out_month_mean"] = g["out_amt"].sum() / feat["n_months"]
income_months = trans[trans["in_amt"] > 0].groupby("account_id")["month"].nunique()
feat["months_no_income"] = feat["n_months"] - income_months
feat["net_month_mean"] = feat["in_month_mean"] - feat["out_month_mean"]
feat["in_out_ratio"] = (feat["in_month_mean"] / feat["out_month_mean"]).replace(np.inf, 1.0)  # 출금 0이면 1
feat["no_income_ratio"] = feat["months_no_income"] / feat["n_months"]
feat["sanction_cnt"] = g["is_sanction"].sum()

# 3. 대출 표에 합치기
loan_cols = ["loan_id", "account_id", "amount", "duration", "payments",
             "status", "default", "loan_date", "frequency"]
features = loans[loan_cols].merge(feat, on="account_id", how="left")
features["payment_burden"] = features["payments"] / features["in_month_mean"]

# 이름은 화면·이벤트 함수와 맞추고 (docs/화면목록.md), 금액은 만 원으로 환산 (비율 계산이 끝난 뒤에)
features = features.rename(columns=RENAME)
features[MONEY_COLS] = (features[MONEY_COLS] * WON_PER_CZK / 10_000).round(2)
features["is_virtual"] = False  # Berka 실제 고객

# 4. 검사: 행 수, 부실 수, 빈 값과 무한대
assert len(features) == 682 and features["default"].sum() == 76
assert np.isfinite(features.select_dtypes("number")).all().all(), "빈 값 또는 무한대 있음"

# 5. 저장
picked = sample_customers(features, SEED)
save(features, "features.csv")
save(picked.drop(columns=["default", "status"]), "customers_30.csv")
save(picked[["loan_id", "round", "order", "default", "status"]], "answers_30.csv")
print(f"저장 완료: {len(features)}건, 시연용 {len(picked)}명, "
      f"날짜별 부실 {picked.groupby('round')['default'].sum().tolist()}")
