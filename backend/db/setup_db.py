"""표 8개를 만들고 실제 고객 682명을 넣는다. 레포 맨 위 폴더에서 실행한다.

    python -m backend.db.setup_db

먼저 notebooks/01.preprocess.py, 02.features.py를 실행해야 한다.
03.train.py까지 실행했으면 AI 위험도와 SHAP도 넣는다. 안 했으면 그 칸은 건드리지 않는다.
다시 실행하면 고객 정보와 AI 결과만 새로 고치고 플레이 기록은 남긴다.
표 구조(schema.sql)를 바꿨을 때는 data/processed/game.db를 지우고 다시 실행한다.
"""
import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from backend.core.events import EVENTS

ROOT = Path(__file__).resolve().parents[2]
PROCESSED_DIR = ROOT / "data" / "processed"
DB_PATH = PROCESSED_DIR / "game.db"
SEED = 42  # 고객 번호와 이름을 정하는 번호. 바꾸면 이미 저장된 플레이 기록과 어긋난다
WON_PER_CZK = 50  # notebooks/02.features.py와 같은 값
N_MONTHS = 6  # 잔액 그래프와 평균에 쓰는 기간
N_TRANSACTIONS = 10  # 화면에 보일 최근 거래 수

# 거래 이름: 용도(k_symbol)가 있으면 용도, 없으면 거래 방법(operation)으로 정한다
BY_PURPOSE = {"UROK": "예금 이자", "SANKC. UROK": "연체 이자", "SIPO": "생활비 자동이체",
              "SLUZBY": "계좌 수수료", "POJISTNE": "보험료"}
BY_METHOD = {"VKLAD": "현금 입금", "PREVOD Z UCTU": "계좌 입금", "VYBER": "현금 출금",
             "PREVOD NA UCET": "계좌 이체", "VYBER KARTOU": "카드 출금"}


def connect(path=DB_PATH, create=False) -> sqlite3.Connection:
    """DB 연결. 결과는 row["name"]처럼 칸 이름으로 꺼낸다.

    서버에서는 요청마다 새로 연결하고 끝나면 닫는다. 연결 하나를 여러 요청이 같이 쓰면 저장이 섞인다.
    create: 파일이 없을 때 새로 만들지. 기본은 만들지 않고 오류를 낸다.
    """
    if not create and not Path(path).exists():
        raise FileNotFoundError(f"{path}가 없습니다. python -m backend.db.setup_db를 먼저 실행하세요.")
    # FastAPI는 요청 하나를 여러 스레드에서 나눠 처리할 수 있어서 스레드 검사를 끈다
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite는 연결할 때마다 켜야 한다
    return conn


def create_tables(conn):
    conn.executescript((Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))
    # 닉네임 칸이 없던 때 만든 DB는 플레이 기록을 남긴 채 칸을 더하고, 시작한 순서대로 사용자1, 사용자2를 붙인다
    if "nickname" not in {row[1] for row in conn.execute("PRAGMA table_info(games)")}:
        conn.execute("ALTER TABLE games ADD COLUMN nickname TEXT NOT NULL DEFAULT ''")
        games = conn.execute("SELECT id FROM games ORDER BY created_at, rowid").fetchall()
        conn.executemany("UPDATE games SET nickname = ? WHERE id = ?",
                         [(f"사용자{i}", game[0]) for i, game in enumerate(games, 1)])
        conn.commit()


def transaction_label(purpose, method) -> str:
    # 원본에는 용도가 빈 값이거나 공백 한 칸(" ")인 거래가 있다
    has_purpose = isinstance(purpose, str) and purpose.strip()
    return BY_PURPOSE[purpose] if has_purpose else BY_METHOD[method]


def to_manwon(czk) -> float:
    # 02.features.py(pandas)와 반올림이 같도록 round 대신 np.round를 쓴다
    return float(np.round(czk * WON_PER_CZK / 10_000, 2))


def summarize_account(trans: pd.DataFrame) -> dict:
    """한 계좌의 대출 전 거래(시간 순서)로 잔액 그래프, 6개월 평균 잔액, 최근 거래를 만든다."""
    # 거래가 없는 날은 전날 잔액이 이어진다. 마지막 날은 대출 하루 전
    last_day = trans["loan_date"].iloc[0] - pd.Timedelta(days=1)
    daily = trans.groupby("trans_date")["balance"].last()
    daily = daily.reindex(pd.date_range(daily.index[0], last_day)).ffill()

    # 한 달 간격 잔액. 계좌를 만들기 전인 달은 뺀다
    points = [last_day - pd.DateOffset(months=k) for k in range(N_MONTHS - 1, -1, -1)]
    recent = daily[daily.index > last_day - pd.DateOffset(months=N_MONTHS)]

    rows = trans.tail(N_TRANSACTIONS).iloc[::-1]
    return {
        "balance_avg_6m": to_manwon(recent.mean()),
        "balance_series": [to_manwon(daily[p]) for p in points if p in daily.index],
        "transactions": [
            {"label": transaction_label(r.k_symbol, r.operation),
             "amount": to_manwon(r.amount if r.type == "PRIJEM" else -r.amount)}
            for r in rows.itertuples()
        ],
    }


def spread_jobs(is_default, jobs: list[str], rng) -> list[str]:
    """직업이 정답 힌트가 되지 않게, 정상 고객과 부실 고객에게 직업을 각각 고르게 나눈다."""
    # 부실 여부로 줄을 세우고(같은 쪽끼리는 무작위) 직업을 차례로 돌려 가며 붙인다
    order = np.lexsort((rng.random(len(is_default)), is_default))
    jobs = rng.permutation(jobs)
    result = [""] * len(is_default)
    for turn, i in enumerate(order):
        result[i] = str(jobs[turn % len(jobs)])
    return result


def make_personas(is_default, rng) -> list[dict]:
    """고객 순서대로 지어낸 이름(겹치지 않음), 직업, 사연. is_default는 직업을 고르게 나누는 데만 쓴다."""
    config = json.loads((ROOT / "config" / "personas.json").read_text(encoding="utf-8"))
    names = [last + first for last in config["last_names"] for first in config["first_names"]]
    names = rng.choice(names, len(is_default), replace=False)
    personas = []
    for name, job in zip(names, spread_jobs(is_default, list(config["jobs"]), rng)):
        reasons = config["jobs"][job] + config["common_reasons"]
        personas.append({"name": str(name), "job": job, "reason": reasons[rng.integers(len(reasons))]})
    return personas


def build_customers(features: pd.DataFrame, trans: pd.DataFrame) -> tuple[list[dict], list[dict]]:
    """(customers 표에 넣을 값, customer_answers 표에 넣을 값)."""
    rng = np.random.default_rng(SEED)
    # 번호로 원본 대출을 짐작하지 못하게 섞는다. 정렬부터 해서 입력 순서가 달라도 결과가 같다
    features = features.sort_values("loan_id").iloc[rng.permutation(len(features))]
    accounts = dict(list(trans.groupby("account_id")))

    customers, answers = [], []
    personas = make_personas(features["default"].to_numpy(), rng)
    for number, (row, persona) in enumerate(zip(features.to_dict("records"), personas), 1):
        customer_id = f"C{number:03d}"
        summary = summarize_account(accounts[row["account_id"]])
        customers.append({
            "id": customer_id, "is_virtual": 0, **persona,
            **{key: row[key] for key in ("loan_amount", "duration_months", "monthly_payment",
                                         "balance_now", "monthly_income")},
            "balance_avg_6m": summary["balance_avg_6m"],
            "balance_series": json.dumps(summary["balance_series"]),
            "transactions": json.dumps(summary["transactions"], ensure_ascii=False),
        })
        answers.append({"customer_id": customer_id, "loan_id": row["loan_id"],
                        "is_default": row["default"], "status": row["status"]})
    return customers, answers


def upsert(conn, table: str, key: str, rows: list[dict]):
    """없으면 넣고, 있으면 rows에 있는 칸만 고친다."""
    cols = list(rows[0])
    values = ", ".join(f":{c}" for c in cols)
    updates = ", ".join(f"{c} = excluded.{c}" for c in cols if c != key)
    conn.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({values}) "
                     f"ON CONFLICT ({key}) DO UPDATE SET {updates}", rows)


def load_customers(conn, features: pd.DataFrame, trans: pd.DataFrame):
    customers, answers = build_customers(features, trans)
    with conn:  # 중간에 실패하면 전부 되돌린다
        upsert(conn, "customers", "id", customers)
        upsert(conn, "customer_answers", "customer_id", answers)


def load_ai_scores(conn, scores: pd.DataFrame):
    """03.train.py 결과를 이벤트별로 event_scores에 넣는다. 평소("none") 값은 customer_answers에도 넣는다.

    shap은 {"balance_now": -0.34, ...}. 양수면 위험을 높인 신호, 음수면 낮춘 신호 (로그 오즈).
    """
    in_db = {r[0] for r in conn.execute("SELECT loan_id FROM customer_answers WHERE loan_id IS NOT NULL")}
    if "event" not in scores or any(len(rows) != len(in_db) or set(rows["loan_id"]) != in_db
                                    for _, rows in scores.groupby("event")) or set(scores["event"]) != set(EVENTS):
        raise ValueError("ai_scores.csv의 고객이나 이벤트가 DB와 다릅니다. notebooks/03.train.py를 다시 실행하세요.")
    signals = [c for c in scores.columns if c.startswith("shap_")]
    rows = [(row["risk"], json.dumps({c.removeprefix("shap_"): row[c] for c in signals}), row["loan_id"], row["event"])
            for row in scores.to_dict("records")]
    with conn:
        conn.executemany("INSERT OR REPLACE INTO event_scores (risk, shap, customer_id, event) "
                         "SELECT ?, ?, customer_id, ?4 FROM customer_answers WHERE loan_id = ?3", rows)
        conn.executemany("UPDATE customer_answers SET risk = ?, shap = ? WHERE loan_id = ?",
                         [r[:3] for r in rows if r[3] == "none"])


def main():
    features = pd.read_csv(PROCESSED_DIR / "features.csv")
    trans = pd.read_csv(PROCESSED_DIR / "trans_before_loan.csv",
                        parse_dates=["trans_date", "loan_date"], low_memory=False)
    conn = connect(create=True)
    try:
        create_tables(conn)
        load_customers(conn, features, trans)
        scores_path = PROCESSED_DIR / "ai_scores.csv"
        if scores_path.exists():
            load_ai_scores(conn, pd.read_csv(scores_path))
        else:
            print("ai_scores.csv가 없어 AI 위험도는 넣지 않았습니다. (notebooks/03.train.py)")
        n, bad = conn.execute("SELECT COUNT(*), SUM(is_default) FROM customers "
                              "JOIN customer_answers ON customer_id = id WHERE is_virtual = 0").fetchone()
        assert (n, bad) == (682, 76), f"고객 {n}명, 부실 {bad}명 (682명, 76명이어야 함)"
        n_ai = conn.execute("SELECT COUNT(*) FROM customer_answers "
                            "WHERE risk IS NOT NULL AND shap IS NOT NULL").fetchone()[0]
        print(f"저장 완료: {DB_PATH} (고객 {n}명, 부실 {bad}명, AI 위험도 {n_ai}명)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
