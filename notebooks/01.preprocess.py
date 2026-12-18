# 세영

from pathlib import Path
import pandas as pd

# 프로젝트 루트 기준 경로 설정
RAW_DIR = Path("data/raw")
PROCESSED_DIR = Path("data/processed")
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

# 1. 원본 데이터 로드 (세미콜론 줄 나누기)
loan = pd.read_csv(RAW_DIR / "loan.csv", sep=";")
account = pd.read_csv(RAW_DIR / "account.csv", sep=";")
disp = pd.read_csv(RAW_DIR / "disp.csv", sep=";")
client = pd.read_csv(RAW_DIR / "client.csv", sep=";")
district = pd.read_csv(RAW_DIR / "district.csv", sep=";", na_values="?")
card = pd.read_csv(RAW_DIR / "card.csv", sep=";")
trans = pd.read_csv(RAW_DIR / "trans.csv", sep=";", low_memory=False)

# 2. 날짜 파싱 (YYMMDD -> datetime) 및 타깃 정의
loan["loan_date"] = pd.to_datetime(loan["date"].astype(str), format="%y%m%d")
loan["default"] = loan["status"].isin(["B", "D"]).astype(int)

account["account_date"] = pd.to_datetime(account["date"].astype(str), format="%y%m%d")
trans["trans_date"] = pd.to_datetime(trans["date"].astype(str), format="%y%m%d")

# 3. loan 기준 Left Join (행 수 682 유지 검증)
disp_owner = disp[disp["type"] == "OWNER"].copy()

loans_master = (
    loan.drop(columns=["date"])
    .merge(account.drop(columns=["date"]), on="account_id", how="left")
    .merge(disp_owner[["disp_id", "client_id", "account_id"]], on="account_id", how="left")
    .merge(client, on="client_id", how="left", suffixes=("_account", "_client"))
    .merge(district, left_on="district_id_account", right_on="A1", how="left")
    .merge(card[["disp_id", "card_id", "type", "issued"]], on="disp_id", how="left")
)

# 정합성 검증
assert len(loans_master) == 682, f"행 수 불일치: {len(loans_master)}행"
assert loans_master["default"].sum() == 76, f"부실 건수 불일치: {loans_master['default'].sum()}건"

# 4. 거래 표 처리 (대출일 이전 거래만 필터링 - 당일 제외)
trans_before = trans.merge(
    loan[["account_id", "loan_date"]],
    on="account_id",
    how="inner",
)
trans_before = trans_before[trans_before["trans_date"] < trans_before["loan_date"]].copy()
trans_before = trans_before.sort_values(["account_id", "date", "trans_id"]).reset_index(drop=True)

# 5. 결과 저장
loans_master.to_csv(PROCESSED_DIR / "loans.csv", index=False, encoding="utf-8-sig")
trans_before.to_csv(PROCESSED_DIR / "trans_before_loan.csv", index=False, encoding="utf-8-sig")

print(f"✅ loans.csv 저장 완료: {len(loans_master)}행 (부실 {loans_master['default'].sum()}건)")
print(f"✅ trans_before_loan.csv 저장 완료: {len(trans_before)}행")