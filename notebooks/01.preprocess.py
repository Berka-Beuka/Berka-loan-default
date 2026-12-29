# 세영

from pathlib import Path
import pandas as pd

# 프로젝트 루트 기준 경로 설정
RAW_DIR = Path("data/raw")
PROCESSED_DIR = Path("data/processed")
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)


def order_by_balance(day, start):
    """하루치 거래 [(부호 붙인 금액, 거래 후 잔액), ...]를 잔액이 이어지는 순서로 놓은 번호 목록.

    start는 전날 마감 잔액. 이어지는 순서가 없으면 None.
    """
    stack = [(start, [])]
    while stack:
        balance, done = stack.pop()
        if len(done) == len(day):
            return done
        # 직전 잔액 + 거래액 = 거래 후 잔액인 거래가 다음 차례 (원본 잔액의 반올림 때문에 1까지 허용)
        nexts = [i for i, (amount, after) in enumerate(day)
                 if i not in done and abs(balance + amount - after) <= 1]
        stack += [(day[i][1], done + [i]) for i in reversed(nexts)]
    return None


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

# 같은 날 거래는 trans_id 순서가 실제 순서와 다를 수 있어서, 잔액이 이어지는 순서로 다시 놓는다
signed = trans_before["amount"].where(trans_before["type"] == "PRIJEM", -trans_before["amount"])
pairs = list(zip(signed, trans_before["balance"]))
new_order, account, balance = [], None, 0.0
for (account_id, date), rows in trans_before.groupby(["account_id", "date"]).indices.items():
    if account_id != account:  # 새 계좌는 잔액 0에서 시작
        account, balance = account_id, 0.0
    found = order_by_balance([pairs[i] for i in rows], balance)
    assert found is not None, f"잔액이 이어지지 않음: 계좌 {account_id}, 날짜 {date}"
    new_order += [rows[i] for i in found]
    balance = pairs[new_order[-1]][1]
trans_before = trans_before.iloc[new_order].reset_index(drop=True)
assert len(trans_before) == 54694, f"거래 수 불일치: {len(trans_before)}행"

# 5. 결과 저장
loans_master.to_csv(PROCESSED_DIR / "loans.csv", index=False, encoding="utf-8-sig")
trans_before.to_csv(PROCESSED_DIR / "trans_before_loan.csv", index=False, encoding="utf-8-sig")

print(f"✅ loans.csv 저장 완료: {len(loans_master)}행 (부실 {loans_master['default'].sum()}건)")
print(f"✅ trans_before_loan.csv 저장 완료: {len(trans_before)}행")