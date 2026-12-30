"""실행: python -m unittest backend.db.test_db (Berka 데이터 없이 돌아간다)"""
import json
import sqlite3
import tempfile
import threading
import unittest
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from backend.core.events import EVENTS
from backend.db.setup_db import (connect, create_tables, load_ai_scores, load_customers, make_personas,
                                 summarize_account)


def make_trans(account_id, rows, loan_date="2000-07-01"):
    """rows: (날짜, type, operation, k_symbol, 금액, 거래 후 잔액)"""
    df = pd.DataFrame(rows, columns=["trans_date", "type", "operation", "k_symbol", "amount", "balance"])
    df["trans_date"] = pd.to_datetime(df["trans_date"])
    return df.assign(account_id=account_id, loan_date=pd.Timestamp(loan_date))


TRANS = [("2000-05-01", "PRIJEM", "VKLAD", None, 20000, 20000),
         ("2000-06-16", "VYDAJ", "VYBER", " ", 6000, 14000),
         ("2000-06-16", "VYDAJ", "VYBER", "SANKC. UROK", 4000, 10000)]


def make_db():
    features = pd.DataFrame({
        "loan_id": [5001, 5002], "account_id": [1, 2], "loan_amount": [100.0, 200.0],
        "duration_months": [12, 24], "monthly_payment": [9.0, 9.5], "balance_now": [50.0, 50.0],
        "monthly_income": [40.0, 40.0], "default": [0, 1], "status": ["A", "D"],
    })
    trans = pd.concat([make_trans(1, TRANS), make_trans(2, TRANS)])
    conn = connect(":memory:", create=True)
    create_tables(conn)
    load_customers(conn, features, trans)
    return conn, features, trans


class DbTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.features, self.trans = make_db()
        self.addCleanup(self.conn.close)

    def play(self):
        self.conn.execute("INSERT INTO games (id, seed) VALUES ('g1', 7)")
        self.conn.execute("INSERT INTO game_days (game_id, day, event, customer_ids) "
                          "VALUES ('g1', 1, 'none', '[\"C001\", \"C002\"]')")
        self.stamp()

    def stamp(self, customer_id="C001", decision="approve"):
        self.conn.execute("INSERT INTO decisions (game_id, day, customer_id, decision, seconds, profit) "
                          "VALUES ('g1', 1, ?, ?, 5, 100)", (customer_id, decision))

    def test_tables(self):
        tables = {r["name"] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(tables, {"customers", "customer_answers", "games", "game_days",
                                  "decisions", "manual_items", "event_scores", "report_texts"})

    def test_customers_have_no_answer(self):
        # 화면 명세(docs/화면목록.md)에 있는 칸만 있어야 한다. 칸을 늘릴 때 정답이 새지 않는지 확인할 것
        self.assertEqual(set(self.conn.execute("SELECT * FROM customers").fetchone().keys()), {
            "id", "is_virtual", "name", "job", "reason", "loan_amount", "duration_months", "monthly_payment",
            "balance_now", "balance_avg_6m", "monthly_income", "balance_series", "transactions"})

    def test_answer_belongs_to_customer(self):
        rows = self.conn.execute("SELECT loan_amount, loan_id, is_default, status FROM customers "
                                 "JOIN customer_answers ON customer_id = id ORDER BY loan_id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(100.0, 5001, 0, "A"), (200.0, 5002, 1, "D")])

    def test_bad_stamps_are_rejected(self):
        self.play()
        for customer_id, decision in (("C001", "reject"),   # 같은 고객에게 두 번
                                      ("C002", "승인"),      # 없는 도장
                                      ("C999", "approve")):  # 없는 고객
            with self.subTest(customer_id=customer_id), self.assertRaises(sqlite3.IntegrityError):
                self.stamp(customer_id, decision)

    def test_reload_keeps_records(self):
        self.play()
        self.conn.execute("UPDATE customer_answers SET risk = 0.3 WHERE customer_id = 'C001'")
        before = [tuple(r) for r in self.conn.execute("SELECT * FROM customers")]
        create_tables(self.conn)
        load_customers(self.conn, self.features.iloc[::-1], self.trans)  # 입력 순서가 달라도 같은 고객
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT * FROM customers")], before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], 1)
        self.assertEqual(self.conn.execute(
            "SELECT risk FROM customer_answers WHERE customer_id = 'C001'").fetchone()[0], 0.3)

    def test_ai_scores_go_to_the_right_loan(self):
        self.play()
        scores = pd.DataFrame({"loan_id": [5002, 5001], "risk": [0.7, 0.1],
                               "shap_balance_now": [0.9, -0.4], "shap_bal_min": [0.2, 0.0]})
        by_event = [scores.assign(event=e, risk=scores["risk"] + 0.01 * i) for i, e in enumerate(EVENTS)]
        load_ai_scores(self.conn, pd.concat(by_event))
        for i, event in enumerate(EVENTS):
            rows = self.conn.execute("SELECT loan_id, s.risk FROM event_scores s JOIN customer_answers USING (customer_id) "
                                     "WHERE event = ? ORDER BY loan_id", (event,)).fetchall()
            self.assertEqual([(r[0], round(r[1], 2)) for r in rows],
                             [(5001, round(0.1 + 0.01 * i, 2)), (5002, round(0.7 + 0.01 * i, 2))])
        rows = self.conn.execute("SELECT loan_id, risk, shap FROM customer_answers ORDER BY loan_id").fetchall()
        self.assertEqual([(r["loan_id"], r["risk"], json.loads(r["shap"])) for r in rows], [
            (5001, 0.1, {"balance_now": -0.4, "bal_min": 0.0}),
            (5002, 0.7, {"balance_now": 0.9, "bal_min": 0.2})])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], 1)

    def test_ai_scores_for_other_customers_are_rejected(self):
        for loan_ids in ([5001], [5001, 9999], [5001, 5001]):
            scores = pd.concat([pd.DataFrame({"loan_id": loan_ids, "event": e, "risk": 0.5, "shap_balance_now": 0.1})
                                for e in EVENTS])
            with self.subTest(loan_ids=loan_ids), self.assertRaises(ValueError):
                load_ai_scores(self.conn, scores)
        one_event = pd.DataFrame({"loan_id": [5001, 5002], "event": "none", "risk": 0.5, "shap_balance_now": 0.1})
        for scores in (one_event, one_event.drop(columns="event")):  # 이벤트가 빠진 파일, 예전 형식의 파일
            with self.assertRaises(ValueError):
                load_ai_scores(self.conn, scores)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM customer_answers WHERE risk IS NOT NULL").fetchone()[0], 0)


class ConnectTest(unittest.TestCase):
    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "game.db"
            with self.assertRaisesRegex(FileNotFoundError, "setup_db"):
                connect(path)
            self.assertFalse(path.exists())  # 빈 DB를 만들어 두지 않는다

    def test_other_thread(self):
        conn = connect(":memory:", create=True)
        self.addCleanup(conn.close)
        result = []
        thread = threading.Thread(target=lambda: result.append(conn.execute("SELECT 1").fetchone()[0]))
        thread.start()
        thread.join()
        self.assertEqual(result, [1])


class PersonaTest(unittest.TestCase):
    def test_job_is_not_a_hint(self):
        # Berka와 같은 구성. 정상·부실 어느 쪽이든 직업별 인원 차이는 1명까지
        is_default = np.random.default_rng(0).permutation([1] * 76 + [0] * 606)
        people = make_personas(is_default, np.random.default_rng(1))
        self.assertEqual(len({p["name"] for p in people}), 682)
        jobs = {p["job"] for p in people}
        for group in (0, 1):
            count = Counter(p["job"] for p, bad in zip(people, is_default) if bad == group)
            sizes = [count[job] for job in jobs]
            self.assertLessEqual(max(sizes) - min(sizes), 1)


class SummaryTest(unittest.TestCase):
    def test_summary(self):
        summary = summarize_account(make_trans(1, TRANS))
        # 5/30은 100만 원, 6/30은 50만 원. 계좌를 만들기 전인 달은 없다
        self.assertEqual(summary["balance_series"], [100.0, 50.0])
        # 5/1~6/15 46일은 100만 원, 6/16~6/30 15일은 50만 원
        self.assertEqual(summary["balance_avg_6m"], round((46 * 100 + 15 * 50) / 61, 2))
        # 최근 거래부터, 나간 돈은 음수
        self.assertEqual(summary["transactions"], [
            {"label": "연체 이자", "amount": -20.0}, {"label": "현금 출금", "amount": -30.0},
            {"label": "현금 입금", "amount": 100.0}])
        json.dumps(summary)


if __name__ == "__main__":
    unittest.main()
