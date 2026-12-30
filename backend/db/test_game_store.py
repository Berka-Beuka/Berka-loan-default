"""실행: python -m unittest backend.db.test_game_store (Berka 데이터 없이 돌아간다)"""
import json
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.core.events import EVENTS
from backend.core.scoring import score
from backend.db.game_store import (GameError, add_manual_item, get_customers, get_day, get_report,
                                   get_total_report, save_decision, start_game)
from backend.db.setup_db import connect, create_tables

ANSWER_KEYS = {"loan_id", "is_default", "default", "status", "risk", "shap", "draw_number", "profit"}


def fill_customers(conn, n=200, n_bad=40):
    """잔액이 100만 원 미만인 고객만 부실인 가짜 고객."""
    for i in range(n):
        bad = i < n_bad
        conn.execute("INSERT INTO customers VALUES (?, 0, ?, '회사원', '이사', ?, 24, ?, ?, 200, 150, '[1, 2]', '[]')",
                     (f"C{i:03d}", f"고객{i}", 300 + i, 10 + i % 7, 50 + i % 40 if bad else 150 + i))
        conn.execute("INSERT INTO customer_answers (customer_id, loan_id, is_default, status) VALUES (?, ?, ?, ?)",
                     (f"C{i:03d}", 5000 + i, int(bad), "BD"[i % 2] if bad else "AC"[i % 2]))
    conn.commit()


def by_balance(customer):
    return "approve" if customer["balance_now"] > 120 else "reject"


class GameStoreTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:", create=True)
        self.addCleanup(self.conn.close)
        create_tables(self.conn)
        fill_customers(self.conn)
        self.game = start_game(self.conn, seed=7)["game_id"]

    def play_day(self, day, choose=by_balance):
        for c in get_customers(self.conn, self.game, day):
            last = save_decision(self.conn, self.game, c["id"], choose(c), 3.5, ["transactions"])
        return last

    def assertFails(self, status, func, *args):
        with self.assertRaises(GameError) as caught:
            func(self.conn, *args)
        self.assertEqual(caught.exception.status, status, str(caught.exception))

    def answers(self):
        return dict(self.conn.execute("SELECT customer_id, is_default FROM customer_answers").fetchall())

    def test_full_game(self):
        answers, total = self.answers(), 0
        for day in (1, 2, 3):
            info = get_day(self.conn, self.game, day)
            self.assertEqual((info["remaining"], info["hold_left"]), (10, 2))
            event = self.conn.execute("SELECT event FROM game_days WHERE game_id = ? AND day = ?",
                                      (self.game, day)).fetchone()[0]
            self.assertEqual(info["event"]["name"], EVENTS[event]["name"])
            customers = get_customers(self.conn, self.game, day)
            expected = sum(score(by_balance(c), bool(answers[c["id"]]), event) for c in customers)
            total += expected

            self.assertEqual(self.play_day(day)["remaining"], 0)
            report = get_report(self.conn, self.game, day)
            json.dumps([info, customers, report], allow_nan=False)
            self.assertEqual((report["total_profit"], report["cumulative_profit"]), (expected, total))
            self.assertEqual(sum(r["count"] for r in report["results"]), 10)
            self.assertEqual(sum(r["profit"] for r in report["results"]), expected)
            self.assertEqual(report["wrong_notes"], [])  # 잔액만 보면 다 맞는 가짜 고객
            self.assertEqual(report["auto_result"]["customers"], 200 - 10 * day)
            self.assertEqual({f["status"] for f in report["rule_feedback"]}, {"valid"})
        self.assertTrue(report["is_last_day"])
        self.assertEqual(tuple(self.conn.execute("SELECT current_day, total_profit FROM games").fetchone()), (3, total))

    def test_answers_stay_hidden(self):
        for c in get_customers(self.conn, self.game, 1):
            self.assertFalse(ANSWER_KEYS & set(c))
        self.assertFalse(ANSWER_KEYS & set(get_day(self.conn, self.game, 1)))
        saved = save_decision(self.conn, self.game, get_customers(self.conn, self.game, 1)[0]["id"], "approve", 1)
        self.assertEqual(set(saved), {"saved", "remaining", "allowed_decisions", "hold_left"})

    def test_event_changes_payment(self):
        self.conn.execute("UPDATE game_days SET event = 'war' WHERE day = 1")
        for c in get_customers(self.conn, self.game, 1):
            self.assertEqual(c["monthly_payment"], round(c["base_monthly_payment"] * 1.08, 2))

    def test_order_of_play(self):
        for func in (get_day, get_customers, get_report):
            self.assertFails(409, func, self.game, 2)  # 1일차를 마치기 전
            self.assertFails(404, func, self.game, 4)
            self.assertFails(404, func, "없는 게임", 1)
        self.assertFails(409, get_report, self.game, 1)
        self.assertFails(409, add_manual_item, self.game, 1, "문구")
        self.play_day(1)
        self.assertEqual(get_day(self.conn, self.game, 2)["day"], 2)

    def test_bad_decisions(self):
        first, second, *_ = [c["id"] for c in get_customers(self.conn, self.game, 1)]
        tomorrow = json.loads(self.conn.execute("SELECT customer_ids FROM game_days WHERE day = 2").fetchone()[0])[0]
        save_decision(self.conn, self.game, first, "approve", 1)
        for status, args in ((409, (first, "reject", 1)), (404, (tomorrow, "approve", 1)),
                             (404, ("C999", "approve", 1)), (400, (second, "승인", 1)),
                             (409, (second, "fraud", 1)), (400, (second, "approve", -1)),
                             (400, (second, "approve", float("nan"))), (400, (second, "approve", 1, ["answers"]))):
            with self.subTest(args=args):
                self.assertFails(status, save_decision, self.game, *args)
        # 거절된 요청은 아무것도 남기지 않는다
        self.assertEqual(get_day(self.conn, self.game, 1)["remaining"], 9)
        self.assertEqual([c["decision"] for c in get_customers(self.conn, self.game, 1)][:2], ["approve", None])

    def test_hold_limit(self):
        ids = [c["id"] for c in get_customers(self.conn, self.game, 1)]
        save_decision(self.conn, self.game, ids[0], "hold", 1)
        self.assertEqual(save_decision(self.conn, self.game, ids[1], "hold", 1)["allowed_decisions"],
                         ["approve", "reject"])
        self.assertFails(409, save_decision, self.game, ids[2], "hold", 1)

    def test_wrong_notes(self):
        answers = self.answers()
        self.play_day(1, lambda c: "approve" if answers[c["id"]] else "reject")  # 전부 틀리기
        report = get_report(self.conn, self.game, 1)
        self.assertEqual(len(report["wrong_notes"]), 10)
        self.assertLessEqual({r["label"] for r in report["results"]},
                             {"만기가 지나도 못 갚음", "갚는 도중 연체", "정상 고객을 거절함"})

    def test_total_report(self):
        """3일 종합은 하루 리포트 세 개를 더한 것과 같다."""
        answers, reports = self.answers(), []
        choices = [by_balance, lambda c: "approve" if answers[c["id"]] else "reject", lambda c: "approve"]
        for day, choose in enumerate(choices, 1):
            self.assertFails(409, get_total_report, self.game)
            self.play_day(day, choose)
            reports.append(get_report(self.conn, self.game, day))
        total = get_total_report(self.conn, self.game)
        json.dumps(total, allow_nan=False)
        self.assertEqual([d["profit"] for d in total["days"]], [r["total_profit"] for r in reports])
        self.assertEqual([d["correct"] for d in total["days"]], [10 - len(r["wrong_notes"]) for r in reports])
        self.assertEqual(total["total_profit"], total["cumulative_profit"])
        self.assertEqual(total["total_profit"], sum(r["total_profit"] for r in reports))
        # my_rule만 다르다: 하루 리포트는 그날까지, 종합은 3일 전체로 찾은 규칙
        strip = lambda notes: [{k: v for k, v in w.items() if k != "my_rule"} for w in notes]
        self.assertEqual(strip(total["wrong_notes"]), strip(w for r in reports for w in r["wrong_notes"]))
        self.assertEqual(sum(r["count"] for r in total["results"]), 30)
        self.assertEqual(total["key_items"]["judgment_shift"][1]["facts"][0]["label"], "막은 부실 고객")
        self.assertEqual(get_report(self.conn, self.game, 3), reports[2])  # 하루 리포트는 그대로

    def test_ai_result_in_report(self):
        shap = {"balance_now": 0.9, "monthly_payment": 0.4, "sanction_cnt": 2.0}
        self.conn.execute("UPDATE customer_answers SET risk = 0.6, shap = ? WHERE is_default = 1", (json.dumps(shap),))
        self.conn.commit()
        self.play_day(1, lambda c: "approve")
        report = get_report(self.conn, self.game, 1)
        self.assertEqual(set(report["key_items"]), {"opportunity_cost", "judgment_shift"})
        self.assertTrue(report["wrong_notes"])
        for note in report["wrong_notes"]:
            self.assertEqual((note["risk"], note["ai_decision"]), (0.6, "reject"))
            self.assertEqual([f["label"] for f in note["factors"]], ["연체 이자 기록", "지금 잔액", "매달 갚을 돈"])

    def test_risk_follows_event_of_the_day(self):
        """오답노트의 위험도는 그날 이벤트로 학습한 모델에서 나온다."""
        self.conn.execute("UPDATE customer_answers SET risk = 0.01, shap = '{}'")
        self.conn.execute("UPDATE game_days SET event = 'war' WHERE day = 1")
        for event, risk in (("war", 0.77), ("boom", 0.33)):
            self.conn.execute("INSERT INTO event_scores SELECT customer_id, ?, ?, ? FROM customer_answers",
                              (event, risk, json.dumps({"balance_now": 0.9})))
        self.conn.commit()
        self.play_day(1, lambda c: "approve")
        for note in get_report(self.conn, self.game, 1)["wrong_notes"]:
            self.assertEqual(note["risk"], 0.77)

    def test_same_stamp_and_tendency(self):
        self.play_day(1, lambda c: "approve")
        self.assertEqual(get_report(self.conn, self.game, 1)["rules"]["kind"], "all_same")
        holds = iter(["hold", "hold", "approve"] + ["reject"] * 7)
        self.game = start_game(self.conn, seed=8)["game_id"]
        self.play_day(1, lambda c: next(holds))
        report = get_report(self.conn, self.game, 1)
        self.assertEqual((report["rules"]["kind"], report["auto_result"]), ("tendency", None))
        self.assertEqual(report["rule_feedback"][0]["status"], "insufficient_sample")  # 보류를 빼면 8건

    def test_old_report_does_not_change(self):
        self.play_day(1)
        before = get_report(self.conn, self.game, 1)
        self.play_day(2, lambda c: "reject")
        self.assertEqual(get_report(self.conn, self.game, 1), before)

    def test_rules_saved_before_tree_are_found_again(self):
        self.play_day(1)
        before = get_report(self.conn, self.game, 1)
        old = json.loads(self.conn.execute("SELECT rules FROM game_days WHERE day = 1").fetchone()[0])
        del old["tree"]
        self.conn.execute("UPDATE game_days SET rules = ? WHERE day = 1", (json.dumps(old),))
        self.conn.commit()
        self.assertEqual(get_report(self.conn, self.game, 1), before)

    def test_manual(self):
        self.play_day(1)
        text = get_report(self.conn, self.game, 1)["manual_options"][0]
        add_manual_item(self.conn, self.game, 1, f" {text} ")
        self.assertEqual(get_day(self.conn, self.game, 2)["added_manual"], [text])
        self.assertEqual(get_day(self.conn, self.game, 1)["added_manual"], [])
        for day in (1, 2):  # 기본 매뉴얼은 추가한 문구와 섞이지 않는다
            manual = get_day(self.conn, self.game, day)["manual"]
            self.assertTrue(manual)
            for item in manual:
                self.assertEqual(list(item), ["title", "desc"])
                self.assertTrue(item["title"] and item["desc"])
        self.assertNotIn(text, get_report(self.conn, self.game, 1)["manual_options"])
        self.assertFails(409, add_manual_item, self.game, 1, text)
        self.assertFails(400, add_manual_item, self.game, 1, "  ")

    def test_old_database_gets_nickname(self):
        """닉네임 칸이 없던 DB에 칸을 더해도 플레이 기록이 남는다."""
        self.play_day(1)
        self.conn.execute("ALTER TABLE games DROP COLUMN nickname")
        create_tables(self.conn)
        create_tables(self.conn)  # 두 번 실행해도 괜찮다
        self.assertEqual(get_report(self.conn, self.game, 1)["nickname"], "사용자1")
        self.assertEqual(start_game(self.conn)["nickname"], "사용자2")

    def test_same_seed_same_customers(self):
        other = start_game(self.conn, seed=7)["game_id"]
        self.assertNotEqual(other, self.game)
        self.assertEqual(get_customers(self.conn, other, 1), get_customers(self.conn, self.game, 1))


class DoubleClickTest(unittest.TestCase):
    def test_simultaneous_requests(self):
        """같은 고객에게 동시에 8번 눌러도 한 번만, 보류를 동시에 10번 눌러도 2번만 저장된다."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "game.db"
            conn = connect(path, create=True)
            create_tables(conn)
            fill_customers(conn)

            def request(args):
                own = connect(path)  # 서버처럼 요청마다 새 연결
                try:
                    save_decision(own, *args)
                    return "저장"
                except GameError as e:
                    return e.status
                finally:
                    own.close()

            with ThreadPoolExecutor(8) as threads:
                game = start_game(conn, seed=1)["game_id"]
                customer = get_customers(conn, game, 1)[0]["id"]
                self.assertEqual(Counter(threads.map(request, [(game, customer, "approve", 1)] * 8)),
                                 {"저장": 1, 409: 7})
                game = start_game(conn, seed=2)["game_id"]
                holds = [(game, c["id"], "hold", 1) for c in get_customers(conn, game, 1)]
                self.assertEqual(Counter(threads.map(request, holds)), {"저장": 2, 409: 8})
            conn.close()


if __name__ == "__main__":
    unittest.main()
