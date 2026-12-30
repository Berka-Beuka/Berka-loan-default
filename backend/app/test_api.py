"""실행: python -m unittest backend.app.test_api (Berka 데이터 없이 돌아간다)"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import app, get_conn
from backend.core import writer
from backend.db.setup_db import connect, create_tables
from backend.db.test_game_store import ANSWER_KEYS, by_balance, fill_customers


def all_keys(value) -> set:
    """안쪽까지 들어 있는 모든 칸 이름."""
    if isinstance(value, dict):
        return set(value).union(*map(all_keys, value.values()))
    return set().union(*map(all_keys, value)) if isinstance(value, list) else set()


class ApiTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "game.db"
        conn = connect(path, create=True)
        create_tables(conn)
        fill_customers(conn)
        conn.execute("UPDATE customer_answers SET risk = 0.1 + 0.8 * is_default, shap = ?",
                     (json.dumps({"balance_now": 0.5, "monthly_payment": -0.1}),))
        conn.commit()
        conn.close()

        def test_conn():
            own = connect(path)
            try:
                yield own
            finally:
                own.close()

        app.dependency_overrides[get_conn] = test_conn
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)
        self.game = f"/games/{self.client.post('/games', json={'nickname': ' 세영 '}).json()['game_id']}"

    def stamp(self, customer_id, decision="approve", seconds=3, viewed=()):
        return self.client.post(f"{self.game}/decisions", json={
            "customer_id": customer_id, "decision": decision, "seconds": seconds, "viewed": list(viewed)})

    def test_full_game_hides_answers(self):
        for day in (1, 2, 3):
            info = self.client.get(f"{self.game}/days/{day}")
            customers = self.client.get(f"{self.game}/days/{day}/customers")
            self.assertEqual(self.client.get(f"{self.game}/days/{day}/report").status_code, 409)
            self.assertEqual(info.json()["nickname"], "세영")
            self.assertTrue(info.json()["boss_line"].startswith("세영"))
            self.assertEqual(len(customers.json()), 10)
            for response in (info, customers):
                self.assertEqual(response.status_code, 200)
                self.assertFalse(ANSWER_KEYS & all_keys(response.json()))
            for i, c in enumerate(customers.json()):
                saved = self.stamp(c["id"], by_balance(c), i, ["balance_chart"] if i % 2 else [])
                self.assertEqual((saved.status_code, saved.json()["remaining"]), (201, 9 - i))
                self.assertFalse(ANSWER_KEYS & all_keys(saved.json()))
            report = self.client.get(f"{self.game}/days/{day}/report").json()
            self.assertEqual(report["nickname"], "세영")
            # 가짜 고객은 잔액으로도 위험도로도 다 맞으므로 나와 AI의 성적이 같다
            ai = report["ai_comparison"]
            self.assertEqual((ai["my_profit"], ai["agreed"]), (ai["ai_profit"], ai["judged"]))
            self.assertEqual(ai["matrix"], report["confusion_matrix"])
            self.assertEqual(sum(report["confusion_matrix"].values()), 10 * day)
            self.assertEqual(len(report["customer_map"]), 10 * day)
            self.assertEqual(report["behavior"]["judged"], 10 * day)
            self.assertNotIn("loan_id", all_keys(report))
            self.assertEqual(self.client.get(f"{self.game}/report").status_code, 200 if day == 3 else 409)
            added = self.client.post(f"{self.game}/manual-items", json={"day": day, "text": f"{day}일차 문구"})
            self.assertEqual(added.status_code, 201)
        self.assertTrue(report["is_last_day"])
        with patch.object(writer, "settings", return_value=("", "")):  # 키가 없어도 게임은 된다
            for path in ("days/3/report/text", "report/text"):
                self.assertEqual(self.client.get(f"{self.game}/{path}").json(), {"status": "off", "summary": "", "items": {}})
        total = self.client.get(f"{self.game}/report").json()
        self.assertNotIn("loan_id", all_keys(total))
        # 첫날부터 세는 값은 마지막 날 리포트와 같다
        for key in ("rules", "auto_result", "cumulative_profit", "confusion_matrix", "ai_comparison", "customer_map", "behavior"):
            self.assertEqual(total[key], report[key])

    def test_nickname(self):
        self.assertEqual(self.client.post("/games", json={"nickname": "가" * 11}).status_code, 400)
        # 비우면 시작한 순서대로 번호가 붙는다
        started = [self.client.post("/games", json=body).json() for body in ({"nickname": "  "}, {"nickname": "민수"}, {})]
        self.assertEqual([g["nickname"] for g in started], ["사용자1", "민수", "사용자2"])
        info = self.client.get(f"/games/{started[0]['game_id']}/days/1").json()
        self.assertEqual(info["nickname"], "사용자1")
        self.assertTrue(info["boss_line"].startswith("사용자1 신입, "))

    def test_errors(self):
        self.assertEqual(self.client.get("/games/none/days/1").status_code, 404)
        self.assertEqual(self.client.get("/games/none/report").status_code, 404)
        self.assertEqual(self.client.get(f"{self.game}/days/2").status_code, 409)
        first = self.client.get(f"{self.game}/days/1/customers").json()[0]["id"]
        self.assertEqual(self.stamp(first, "승인").status_code, 400)
        self.assertEqual(self.stamp(first).status_code, 201)
        again = self.stamp(first)
        self.assertEqual((again.status_code, again.json()["detail"]), (409, "이미 도장을 찍은 고객입니다"))
        self.assertEqual(self.client.post(f"{self.game}/decisions", json={}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
