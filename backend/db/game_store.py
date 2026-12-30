"""게임 진행을 DB에 저장하고 읽는 함수. API 하나가 함수 하나를 부른다.

    POST /games                           start_game(conn, nickname=nickname)
    GET  /games/{id}/days/{day}           get_day(conn, game_id, day)
    GET  /games/{id}/days/{day}/customers get_customers(conn, game_id, day)
    POST /games/{id}/decisions            save_decision(conn, game_id, customer_id, decision, seconds, viewed)
    GET  /games/{id}/days/{day}/report    get_report(conn, game_id, day)
    GET  /games/{id}/report               get_total_report(conn, game_id)
    GET  /games/{id}/days/{day}/report/text  get_report_text(conn, game_id, day)
    GET  /games/{id}/report/text          get_report_text(conn, game_id)
    POST /games/{id}/manual-items         add_manual_item(conn, game_id, day, text)

conn은 setup_db.connect()로 요청마다 새로 만들고, 끝나면 닫는다.
잘못된 요청은 GameError를 낸다. e.status가 HTTP 번호, str(e)가 안내 문구.
돌려주는 값은 그대로 JSON으로 보내도 된다. 정답은 하루 심사를 마친 뒤 리포트에서만 나온다.
"""
import hashlib
import json
import math
import re
import secrets
import threading
from contextlib import contextmanager

import pandas as pd

from backend.core import writer
from backend.core.blindspot import find_blind_spots
from backend.core.compare import behavior, compare_ai, confusion_matrix, customer_map, duel, focus
from backend.core.daily_events import MANUAL, get_news, pick_events
from backend.core.events import EVENTS, apply_event
from backend.core.report import describe_rules, explain_wrong, key_items
from backend.core.rules import evaluate_rules, find_rules, matched_rules
from backend.core.sampler import N_DAYS, PER_DAY, sample_customers
from backend.core.scoring import CONFIG, allowed_decisions, score

KOREAN = {"approve": "승인", "hold": "보류", "reject": "거절", "fraud": "사기"}
VIEWS = {"balance_chart", "transactions"}
MAX_MANUAL_LENGTH = 200
MAX_NICKNAME_LENGTH = 10
# C, D는 아직 상환 중인 대출이라 "갚았다"고 쓰지 않는다
OUTCOME = {"A": "상환 완료", "B": "만기가 지나도 못 갚음", "C": "정상 상환 중", "D": "연체 중"}
# 리포트 결과표의 줄: (이름, 도장, status)
RESULT_ROWS = [
    ("만기가 지나도 못 갚음", "approve", "B"), ("갚는 도중 연체", "approve", "D"), ("정상 상환", "approve", "AC"),
    ("정상 고객을 거절함", "reject", "AC"), ("부실 고객을 거절함", "reject", "BD"),
    ("판단을 보류함", "hold", "ABCD"), ("사기로 신고함", "fraud", "ABCD"),
]


_text_locks = {}  # {(게임, 날짜): 자물쇠}. 같은 리포트의 글을 동시에 두 번 만들지 않는다


class GameError(Exception):
    """400 잘못된 값, 404 없는 게임이나 고객, 409 지금은 할 수 없는 요청."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@contextmanager
def _writing(conn):
    """확인부터 저장까지 다른 요청이 끼어들지 못하게 한다. 오류가 나면 전부 되돌린다."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        yield


def start_game(conn, seed: int | None = None, nickname: str = "") -> dict:
    """새 게임. 3일치 고객 30명과 이벤트를 미리 정해 저장한다. seed를 안 넣으면 매번 다른 게임.

    닉네임을 비우면 시작한 순서대로 사용자1, 사용자2, ...를 붙인다.
    """
    nickname = " ".join(nickname.split())
    if len(nickname) > MAX_NICKNAME_LENGTH:
        raise GameError(400, f"닉네임은 {MAX_NICKNAME_LENGTH}자까지 쓸 수 있습니다")
    seed = secrets.randbelow(2**31) if seed is None else seed
    game_id = f"g_{secrets.token_hex(8)}"
    pool = pd.read_sql_query(
        'SELECT customer_id, loan_id, is_default AS "default" FROM customer_answers '
        "JOIN customers ON id = customer_id WHERE is_virtual = 0", conn)
    picked = sample_customers(pool, seed)
    with _writing(conn):
        nickname = nickname or _guest_name(conn)
        conn.execute("INSERT INTO games (id, seed, nickname) VALUES (?, ?, ?)", (game_id, seed, nickname))
        for day, event in enumerate(pick_events(seed), 1):
            ids = picked.loc[picked["round"] == day, "customer_id"].tolist()
            conn.execute("INSERT INTO game_days (game_id, day, event, customer_ids) VALUES (?, ?, ?, ?)",
                         (game_id, day, event, json.dumps(ids)))
    return {"game_id": game_id, "nickname": nickname}


def get_day(conn, game_id: str, day: int) -> dict:
    """지점장, 뉴스, 매뉴얼 화면에 필요한 값과 지금 누를 수 있는 도장."""
    row = _open_day(conn, game_id, day)
    added = conn.execute("SELECT text FROM manual_items WHERE game_id = ? AND day < ? ORDER BY id", (game_id, day))
    return {
        "day": day,
        "nickname": _game(conn, game_id)["nickname"],
        "boss_line": _boss_line(conn, game_id, day),
        "event": get_news(row["event"]),
        "manual": MANUAL,  # 기본 매뉴얼 (config/manual.json)
        "added_manual": [r["text"] for r in added],  # 전날까지 플레이어가 추가한 문구
        **_progress(conn, game_id, day),
    }


def get_customers(conn, game_id: str, day: int) -> list[dict]:
    """오늘의 고객 (정답 없음). decision은 이미 찍은 도장, 아직이면 None (새로고침해도 이어서 하도록)."""
    row = _open_day(conn, game_id, day)
    stamps = _stamps(conn, game_id, day)
    customers = []
    for customer_id in json.loads(row["customer_ids"]):
        original = dict(conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone())
        customers.append({
            **apply_event(original, row["event"]),
            "is_virtual": bool(original["is_virtual"]),
            "base_monthly_payment": original["monthly_payment"],
            "balance_series": json.loads(original["balance_series"]),
            "transactions": json.loads(original["transactions"]),
            "decision": stamps.get(customer_id),
        })
    return customers


def save_decision(conn, game_id: str, customer_id: str, decision: str, seconds: float, viewed=()) -> dict:
    """도장 하나를 채점해 저장한다. 손익은 리포트 전까지 알려 주지 않는다."""
    if decision not in KOREAN:
        raise GameError(400, f"없는 도장입니다: {decision}")
    if not (math.isfinite(seconds) and seconds >= 0):
        raise GameError(400, "걸린 시간은 0 이상이어야 합니다")
    if not set(viewed) <= VIEWS:
        raise GameError(400, f"본 자료는 {sorted(VIEWS)} 중에서만 고를 수 있습니다")

    with _writing(conn):
        day = _game(conn, game_id)["current_day"]
        if conn.execute("SELECT 1 FROM decisions WHERE game_id = ? AND customer_id = ?",
                        (game_id, customer_id)).fetchone():
            raise GameError(409, "이미 도장을 찍은 고객입니다")
        row = _open_day(conn, game_id, day)
        if customer_id not in json.loads(row["customer_ids"]):
            raise GameError(404, "오늘 심사할 고객이 아닙니다")
        if decision not in allowed_decisions(list(_stamps(conn, game_id, day).values())):
            raise GameError(409, f"지금은 {KOREAN[decision]} 도장을 찍을 수 없습니다")

        is_default = conn.execute("SELECT is_default FROM customer_answers WHERE customer_id = ?",
                                  (customer_id,)).fetchone()["is_default"]
        profit = score(decision, bool(is_default), row["event"])
        conn.execute("INSERT INTO decisions (game_id, day, customer_id, decision, seconds, viewed, profit) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (game_id, day, customer_id, decision, seconds, json.dumps(sorted(set(viewed))), profit))
        progress = _progress(conn, game_id, day)
        # 하루를 마치면 다음 날이 열린다. 마지막 날은 그대로 둔다
        next_day = min(day + 1, N_DAYS) if progress["remaining"] == 0 else day
        conn.execute("UPDATE games SET total_profit = total_profit + ?, current_day = ? WHERE id = ?",
                     (profit, next_day, game_id))
    return {"saved": True, **progress}


def get_report(conn, game_id: str, day: int) -> dict:
    """하루 심사를 마친 뒤의 분석과 리포트. 규칙은 첫날부터 그날까지 찍은 도장으로 찾는다."""
    history, rules, rule_items, report = _build_report(conn, game_id, day)
    today = [h for h in history if h["day"] == day]
    return {
        "day": day,
        **report,
        "manual_options": _manual_options(conn, game_id, rules, rule_items, report["blind_spots"], today),
        "is_last_day": day == N_DAYS,
    }


def get_total_report(conn, game_id: str) -> dict:
    """3일 심사를 모두 마친 뒤의 종합 리포트. 하루 리포트와 같은 칸을 30명 전체로 계산하고, days를 더한다."""
    history, _, _, report = _build_report(conn, game_id, N_DAYS, total=True)
    days = []
    for day in range(1, N_DAYS + 1):
        rows = [h for h in history if h["day"] == day]
        judged = [h for h in rows if h["decision"] in ("approve", "reject")]
        days.append({"day": day, "event": EVENTS[rows[0]["event"]]["name"], "judged": len(judged),
                     "correct": len(judged) - sum(map(_is_wrong, judged)), "profit": sum(h["profit"] for h in rows)})
    return {**report, "days": days}


def get_report_text(conn, game_id: str, day: int | None = None) -> dict:
    """리포트의 글을 LLM으로 쓴다. day가 없으면 3일 종합. 몇 초 걸리므로 리포트와 따로 부른다.

    status  ready(글이 있음) / off(API 키가 없음) / failed(실패. 다시 부르면 다시 시도)
    items   {자리: 글}. 예: {"wrong_notes.0": "..."}. 근거와 맞지 않아 버린 글은 빠진다
    """
    report = get_total_report(conn, game_id) if day is None else get_report(conn, game_id, day)
    key, model = writer.settings()
    if not key:
        return {"status": "off", "summary": "", "items": {}}
    facts, slot = writer.collect(report), (game_id, day or 0)
    source = hashlib.sha256(json.dumps([model, writer.PROMPT, facts], ensure_ascii=False).encode()).hexdigest()
    with _text_locks.setdefault(slot, threading.Lock()):
        row = conn.execute("SELECT body FROM report_texts WHERE game_id = ? AND day = ? AND source = ?",
                           (*slot, source)).fetchone()
        if row:
            return {"status": "ready", **json.loads(row["body"])}
        try:
            body = writer.write(facts)
        except writer.WriterError as e:
            print(f"[리포트 글] {e}")
            return {"status": "failed", "summary": "", "items": {}}
        with _writing(conn):
            conn.execute("INSERT OR REPLACE INTO report_texts (game_id, day, source, body) VALUES (?, ?, ?, ?)",
                         (*slot, source, json.dumps(body, ensure_ascii=False)))
    return {"status": "ready", **body}


def add_manual_item(conn, game_id: str, day: int, text: str) -> dict:
    """그날 심사를 마친 뒤 매뉴얼에 문구를 추가한다. 다음 날 매뉴얼 화면부터 보인다."""
    text = text.strip()
    if not 0 < len(text) <= MAX_MANUAL_LENGTH:
        raise GameError(400, f"문구는 1~{MAX_MANUAL_LENGTH}자여야 합니다")
    with _writing(conn):
        _finished_day(conn, game_id, day)
        if text in _manual_texts(conn, game_id):
            raise GameError(409, "이미 추가한 문구입니다")
        item_id = conn.execute("INSERT INTO manual_items (game_id, day, text) VALUES (?, ?, ?)",
                               (game_id, day, text)).lastrowid
    return {"id": item_id, "day": day, "text": text}


# ----- 아래는 이 파일 안에서만 쓰는 함수 -----

def _game(conn, game_id):
    game = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if game is None:
        raise GameError(404, "없는 게임입니다")
    return game


def _build_report(conn, game_id, day, total=False):
    """두 리포트가 함께 쓰는 계산. total이면 그날 10명이 아니라 첫날부터의 고객 전체를 센다."""
    row = _finished_day(conn, game_id, day)
    history = _history(conn, game_id, day)
    today = history if total else [h for h in history if h["day"] == day]

    rules = json.loads(row["rules"]) if row["rules"] else None
    if rules is None or "tree" not in rules:  # 나무 그림이 없던 때 저장한 규칙은 다시 찾는다
        rules = find_rules(history)
        with _writing(conn):
            conn.execute("UPDATE game_days SET rules = ? WHERE game_id = ? AND day = ?",
                         (json.dumps(rules, ensure_ascii=False), game_id, day))
    pool = _rule_pool(conn)
    played = [h["loan_id"] for h in history]
    result = evaluate_rules(rules, played, pool)
    rule_items = describe_rules(rules, result, history)
    core = key_items(history, None if total else day)

    rule_of = matched_rules(rules, history)

    rows = [(label, [h["profit"] for h in today if h["decision"] == decision and h["status"] in statuses])
            for label, decision, statuses in RESULT_ROWS]
    return history, rules, rule_items, {
        "nickname": _game(conn, game_id)["nickname"],
        "rules": {"kind": rules["kind"], "estimated": rules["estimated"], "n_used": rules["n_used"],
                  "match_rate": rules["match_rate"], "items": rules["rules"], "tree": rules["tree"]},
        # 규칙마다 status, rule_text, facts (backend/core/report.py)
        "rule_feedback": rule_items,
        # 핵심 항목 opportunity_cost, judgment_shift. 칸은 위와 같다
        "key_items": core,
        # 내 규칙이 놓친 숨은 신호 (backend/core/blindspot.py)
        "blind_spots": find_blind_spots(rules, history, pool, _upcoming(conn, game_id, day)),
        # 심사하지 않은 실제 고객에게 규칙을 적용한 결과. 경향만 있으면 None
        "auto_result": result and {
            "customers": result["customers"], "approved": result["approved"],
            "rejected": result["customers"] - result["approved"], "default_rate": result["default_rate"],
            "base_rate": result["base_rate"], "profit": result["profit"]},
        "results": [{"label": label, "count": len(p), "profit": sum(p)} for label, p in rows if p],
        "total_profit": sum(h["profit"] for h in today),
        "cumulative_profit": sum(h["profit"] for h in history),
        "wrong_notes": [{
            "day": h["day"], "name": h["name"], "decision": h["decision"], "outcome": OUTCOME[h["status"]],
            "seconds": h["seconds"], "viewed": h["viewed"], "my_rule": rule, **explain_wrong(h),
        } for h, rule in zip(history, rule_of) if (total or h["day"] == day) and _is_wrong(h)],
        # 첫날부터 그날까지의 비교 자료 (backend/core/compare.py)
        "confusion_matrix": confusion_matrix((h["decision"], h["is_default"]) for h in history),
        "ai_comparison": compare_ai(history),  # AI 학습 전이면 None
        "duel": duel(rules, played, pool),  # 심사하지 않은 실제 고객 전원을 나와 AI가 심사한 결과
        "focus": focus(rules, history),  # 나와 AI가 무엇을 보고 판단했는지
        "customer_map": customer_map(history),
        "behavior": behavior(history),
    }


def _is_wrong(h) -> bool:
    """부실을 승인했거나 정상을 거절함."""
    return h["decision"] == ("approve" if h["is_default"] else "reject")


def _guest_name(conn) -> str:
    """지금까지 쓴 가장 큰 번호 다음의 사용자N."""
    names = [re.fullmatch(r"사용자(\d+)", r["nickname"]) for r in conn.execute("SELECT nickname FROM games")]
    return f"사용자{max((int(m[1]) for m in names if m), default=0) + 1}"


def _open_day(conn, game_id, day):
    """game_days의 한 줄. 앞날 심사를 마치지 않았으면 열리지 않는다."""
    game = _game(conn, game_id)
    row = conn.execute("SELECT * FROM game_days WHERE game_id = ? AND day = ?", (game_id, day)).fetchone()
    if row is None:
        raise GameError(404, f"없는 날짜입니다: {day}")
    if day > game["current_day"]:
        raise GameError(409, "앞날 심사를 먼저 마쳐야 합니다")
    return row


def _finished_day(conn, game_id, day):
    row = _open_day(conn, game_id, day)
    if _progress(conn, game_id, day)["remaining"]:
        raise GameError(409, "그날 심사를 모두 마쳐야 합니다")
    return row


def _stamps(conn, game_id, day) -> dict:
    """그날 찍은 도장 {고객 id: 도장}."""
    rows = conn.execute("SELECT customer_id, decision FROM decisions WHERE game_id = ? AND day = ?", (game_id, day))
    return {r["customer_id"]: r["decision"] for r in rows}


def _progress(conn, game_id, day) -> dict:
    stamps = list(_stamps(conn, game_id, day).values())
    remaining = PER_DAY - len(stamps)
    return {"remaining": remaining,
            "allowed_decisions": allowed_decisions(stamps) if remaining else [],
            "hold_left": CONFIG["max_hold_per_day"] - stamps.count("hold")}


def _history(conn, game_id, day) -> list[dict]:
    """첫날부터 day까지 찍은 도장. 고객 값은 심사할 때 본 그대로(이벤트 반영), 정답도 들어 있다."""
    rows = conn.execute(
        "SELECT c.*, a.loan_id, a.is_default, a.status, "
        # 그날 이벤트로 학습한 모델의 값. 없으면 평소 값
        "COALESCE(s.risk, a.risk) AS risk, COALESCE(s.shap, a.shap) AS shap, d.day, d.decision, d.profit, "
        "d.seconds, d.viewed, g.event "
        "FROM decisions d JOIN customers c ON c.id = d.customer_id "
        "JOIN customer_answers a ON a.customer_id = d.customer_id "
        "JOIN game_days g ON g.game_id = d.game_id AND g.day = d.day "
        "LEFT JOIN event_scores s ON s.customer_id = d.customer_id AND s.event = g.event "
        "WHERE d.game_id = ? AND d.day <= ? ORDER BY d.rowid", (game_id, day))
    return [apply_event(_parse(dict(r)), r["event"]) for r in rows]


def _parse(row: dict) -> dict:
    """JSON으로 저장한 칸을 풀어 준다. AI 학습 전이면 shap은 None."""
    return {**row, **{k: json.loads(row[k]) for k in ("balance_series", "transactions", "shap", "viewed") if row.get(k)}}


def _rule_pool(conn) -> pd.DataFrame:
    """규칙과 숨은 신호를 평가할 실제 고객 전체."""
    pool = pd.read_sql_query(
        "SELECT a.loan_id, a.is_default AS \"default\", c.balance_now, c.monthly_income, c.monthly_payment, "
        "c.loan_amount, c.duration_months, c.balance_avg_6m, c.balance_series, c.transactions, a.risk, a.shap "
        "FROM customers c JOIN customer_answers a ON a.customer_id = c.id WHERE c.is_virtual = 0", conn)
    pool["balance_series"] = pool["balance_series"].map(json.loads)
    pool["transactions"] = pool["transactions"].map(json.loads)
    pool["shap"] = pool["shap"].map(json.loads, na_action="ignore")
    return pool


def _upcoming(conn, game_id, day) -> list[int]:
    """앞날에 나올 고객의 loan_id. 리포트의 예시로 정답이 새지 않게 뺀다."""
    rows = conn.execute("SELECT customer_ids FROM game_days WHERE game_id = ? AND day > ?", (game_id, day))
    ids = [i for r in rows for i in json.loads(r["customer_ids"])]
    marks = ", ".join("?" * len(ids))
    return [r["loan_id"] for r in conn.execute(f"SELECT loan_id FROM customer_answers WHERE customer_id IN ({marks})", ids)]


def _boss_line(conn, game_id, day) -> str:
    """지점장 대사. 닉네임을 불러 준다."""
    name = _game(conn, game_id)["nickname"]
    if day == 1:
        return f"{name} 신입, 첫날부터 부실 내면 곤란해. 오늘 창구는 네가 책임지고 봐."
    profit = conn.execute("SELECT SUM(profit) FROM decisions WHERE game_id = ? AND day = ?",
                          (game_id, day - 1)).fetchone()[0]
    if profit < 0:
        return f"{name}, 어제 하루에 {-profit:,}만 원을 날렸어. 오늘은 매뉴얼부터 다시 읽고 시작해."
    return f"{name}, 어제는 {profit:,}만 원 벌었더군. 방심하지 말고 오늘도 꼼꼼히 봐."


def _manual_texts(conn, game_id) -> list[str]:
    return [r["text"] for r in conn.execute("SELECT text FROM manual_items WHERE game_id = ?", (game_id,))]


def _manual_options(conn, game_id, rules, rule_items, spots, today) -> list[str]:
    """매뉴얼 추가 화면에서 고를 문구. 수치 기준이 있는 문구만 넣고, 이미 추가한 문구는 뺀다."""
    options = [r["rule_text"] for r in rule_items if rules["kind"] == "rules" and r["status"] == "valid"][:2]
    options += [f"승인 전 확인: {s['text']}" for s in spots if s["status"] == "valid" and s["kind"] == "trap"]
    options += [f"거절 전 확인: {s['text']}" for s in spots if s["status"] == "valid" and s["kind"] == "missed"]
    event = today[0]["event"]
    ratio = -score("approve", True, event) / score("approve", False, event)
    options.append(f"{EVENTS[event]['name']}: 부실 1명 승인 손실 = 정상 {ratio:.1f}명 승인 수익")
    base = dict(conn.execute("SELECT id, monthly_payment FROM customers").fetchall())
    changes = [h["monthly_payment"] / base[h["id"]] - 1 for h in today]
    if any(abs(c) >= 0.001 for c in changes):
        options.append(f"{EVENTS[event]['name']}: 매달 갚을 돈이 평균 {sum(changes) / len(changes):+.1%} 바뀐 금액")
    added = _manual_texts(conn, game_id)
    return [o for o in options if o not in added]
