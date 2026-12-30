"""LLM 글쓰기 테스트. OpenAI를 실제로 부르지 않는다. 실행: python -m unittest backend.core.test_writer"""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx

from backend.core import writer
from backend.db.game_store import (GameError, get_customers, get_report, get_report_text, get_total_report,
                                   save_decision, start_game)
from backend.db.setup_db import connect, create_tables
from backend.db.test_game_store import fill_customers

KEY = "sk-test-secret"
FACTS = {"overall": {"손익(만 원)": -1110}, "items": [
    {"id": "wrong_notes.0", "근거": "부실 승인 손실 650만 원 / AI 위험도 45.7%"},
    {"id": "wrong_notes.1", "근거": "정상 거절 기회비용 1,560만 원"}]}


def reply(written, status="completed", code=200):
    body = {"status": status, "output": [{"type": "reasoning"}, {"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(written, ensure_ascii=False)}]}]}
    return httpx.Response(code, json=body if code == 200 else {"error": {"code": "invalid_api_key", "message": KEY}})


def echo(url, **request):
    """받은 자리마다 글을 채워 돌려주는 가짜 OpenAI."""
    facts = json.loads(request["json"]["input"])
    return reply({"summary": "총평입니다.", "items": [{"id": i["id"], "text": "설명입니다."} for i in facts["items"]]})


class CheckTest(unittest.TestCase):
    def test_numbers_must_be_in_facts(self):
        written = {"summary": "1,110만 원을 잃었습니다.", "items": [
            {"id": "wrong_notes.0", "text": "위험도 45.7%인 고객을 승인해 650만 원을 잃었습니다."},
            {"id": "wrong_notes.1", "text": "기회비용이 약 1,600만 원입니다."},  # 어림잡은 숫자
            {"id": "없는 자리", "text": "글"}]}
        checked = writer.check(FACTS, written)
        self.assertEqual(checked["summary"], written["summary"])
        self.assertEqual(list(checked["items"]), ["wrong_notes.0"])
        # 다른 항목의 숫자를 가져다 쓴 글, 근거에 없는 숫자가 있는 총평도 버린다
        mixed = writer.check(FACTS, {"summary": "30명", "items": [{"id": "wrong_notes.1", "text": "650만 원"}]})
        self.assertEqual(mixed, {"summary": "", "items": {}})

    def test_direction_words(self):
        self.assertEqual([writer._flow(s) for s in ([3, 99, 176], [9, 5, 5], [1, 5, 2], [4, 4], [4])],
                         ["계속 늘어남", "계속 줄어듦", "오르내림", "변화 없음", "변화 없음"])
        self.assertEqual([writer._versus(n) for n in (-21870, 14400, 0)],
                         ["전부 승인보다 21,870만 원 덜 벎", "전부 승인보다 14,400만 원 더 벎", "전부 승인과 같음"])

    def test_settings(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {}, clear=True):
            path = Path(folder) / ".env"
            with patch.object(writer, "ENV_PATH", path):
                self.assertEqual(writer.settings(), ("", writer.DEFAULT_MODEL))
                path.write_text('\ufeff# 설명\nOPENAI_API_KEY = "abc"\nOPENAI_MODEL=\n', encoding="utf-8")
                self.assertEqual(writer.settings(), ("abc", writer.DEFAULT_MODEL))


@patch.object(writer, "settings", return_value=(KEY, "test-model"))
class WriteTest(unittest.TestCase):
    def test_rewrites_only_rejected_text(self, _):
        good, bad = {"id": "wrong_notes.0", "text": "650만 원을 잃었습니다."}, {"id": "wrong_notes.1", "text": "약 1,600만 원입니다."}
        fixed = {"id": "wrong_notes.1", "text": "좋은 고객을 놓쳤습니다."}
        first = reply({"summary": "총평입니다.", "items": [good, bad]})
        with patch.object(httpx, "post", side_effect=[first, reply({"summary": "", "items": [fixed]})]) as post:
            text = writer.write(FACTS)
        self.assertEqual(text, {"summary": "총평입니다.", "items": {i["id"]: i["text"] for i in (good, fixed)}})
        again = json.loads(post.call_args.kwargs["json"]["input"])
        self.assertEqual([i["id"] for i in again["items"]], ["wrong_notes.1"])
        # 다시 쓰기가 실패하면 처음에 통과한 글은 남기고, 통과한 글이 하나도 없으면 실패로 끝낸다
        with patch.object(httpx, "post", side_effect=[first, httpx.ConnectError("끊김")]), patch("builtins.print"):
            self.assertEqual(list(writer.write(FACTS)["items"]), ["wrong_notes.0"])
        with patch.object(httpx, "post", side_effect=[reply({"summary": "99명", "items": [bad]})] * 2):
            with self.assertRaises(writer.WriterError):
                writer.write(FACTS)

    def test_failures(self, _):
        bad = [reply({}, code=401), reply({"summary": "", "items": []}, status="incomplete"), reply({"summary": "글"}),
               httpx.Response(200, text="글"), httpx.Response(500, text="오류"), httpx.ConnectTimeout("느림")]
        for result in bad:
            with self.subTest(result=result), patch.object(httpx, "post", side_effect=[result]):
                with self.assertRaises(writer.WriterError) as caught:
                    writer.write(FACTS)
                self.assertNotIn(KEY, str(caught.exception))


@patch.object(writer, "settings", return_value=(KEY, "test-model"))
class ReportTextTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "game.db"
        self.conn = connect(self.path, create=True)
        self.addCleanup(self.conn.close)
        create_tables(self.conn)
        fill_customers(self.conn)
        self.game = start_game(self.conn, seed=7, nickname="비밀닉네임")["game_id"]

    def play(self, day):
        for c in get_customers(self.conn, self.game, day):
            save_decision(self.conn, self.game, c["id"], "approve", 1)

    def test_text_is_made_once_and_covers_report(self, _):
        with self.assertRaises(GameError):  # 심사를 마치기 전에는 정답이 새지 않게 막는다
            get_report_text(self.conn, self.game, 1)
        for day in (1, 2, 3):
            self.play(day)
        with patch.object(httpx, "post", side_effect=echo) as post:
            for day, report in ((3, get_report(self.conn, self.game, 3)), (None, get_total_report(self.conn, self.game))):
                text = get_report_text(self.conn, self.game, day)
                self.assertEqual(text["status"], "ready")
                duel = next((i for i in writer.collect(report)["items"] if i["id"] == "duel.0"), None)
                self.assertEqual(duel is not None and "전부 승인과 비교" in duel, bool(report["duel"]))
                slots = [("rule_feedback", report["rule_feedback"]), ("wrong_notes", report["wrong_notes"]),
                         ("blind_spots", report["blind_spots"]), *report["key_items"].items()]
                expected = {f"{name}.{i}" for name, rows in slots for i in range(len(rows))} | {"tree.0", "behavior.0"}
                expected |= {f"{name}.0" for name in ("duel", "focus") if report[name]}
                self.assertEqual(set(text["items"]), expected)
                self.assertEqual(get_report_text(self.conn, self.game, day), text)
            self.assertEqual(post.call_count, 2)
            sent = post.call_args.kwargs["json"]["input"]
            self.assertNotIn("비밀닉네임", sent)
            for w in report["wrong_notes"]:
                self.assertNotIn(w["name"], sent)

    def test_failure_is_not_saved(self, _):
        self.play(1)
        with patch.object(httpx, "post", side_effect=httpx.ConnectError("끊김")), patch("builtins.print"):
            self.assertEqual(get_report_text(self.conn, self.game, 1)["status"], "failed")
        with patch.object(httpx, "post", side_effect=echo):
            self.assertEqual(get_report_text(self.conn, self.game, 1)["status"], "ready")

    def test_simultaneous_requests_call_once(self, _):
        self.play(1)

        def request(_):
            own = connect(self.path)
            try:
                return get_report_text(own, self.game, 1)["status"]
            finally:
                own.close()

        with patch.object(httpx, "post", side_effect=echo) as post, ThreadPoolExecutor(4) as threads:
            self.assertEqual(set(threads.map(request, range(4))), {"ready"})
            self.assertEqual(post.call_count, 1)


if __name__ == "__main__":
    unittest.main()
