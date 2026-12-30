"""게임 서버. 레포 맨 위 폴더에서 실행한다.

    python -m uvicorn backend.app.main:app --port 8000

API 하나가 backend/db/game_store.py의 함수 하나를 부른다. API 문서는 /docs.
frontend/dist가 있으면(npm run build) 화면도 같은 주소에서 보여 준다.
"""
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.db import game_store
from backend.db.setup_db import connect

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

app = FastAPI(title="대출 심사 게임")


class NewGame(BaseModel):
    nickname: str = ""  # 10자까지. 비우면 사용자1, 사용자2, ...


class Decision(BaseModel):
    customer_id: str
    decision: str  # approve | hold | reject | fraud
    seconds: float
    viewed: list[str] = []  # balance_chart, transactions


class ManualItem(BaseModel):
    day: int
    text: str


def get_conn():
    """요청마다 새로 연결하고 끝나면 닫는다."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[object, Depends(get_conn)]


@app.exception_handler(game_store.GameError)
def game_error(request: Request, error: game_store.GameError):
    return JSONResponse({"detail": str(error)}, status_code=error.status)


@app.exception_handler(FileNotFoundError)
def no_database(request: Request, error: FileNotFoundError):
    return JSONResponse({"detail": "게임 DB가 없습니다. python -m backend.db.setup_db를 먼저 실행하세요."}, status_code=503)


@app.post("/games", status_code=201)
def start_game(conn: Conn, body: NewGame = NewGame()):
    return game_store.start_game(conn, nickname=body.nickname)


@app.get("/games/{game_id}/days/{day}")
def get_day(game_id: str, day: int, conn: Conn):
    return game_store.get_day(conn, game_id, day)


@app.get("/games/{game_id}/days/{day}/customers")
def get_customers(game_id: str, day: int, conn: Conn):
    return game_store.get_customers(conn, game_id, day)


@app.post("/games/{game_id}/decisions", status_code=201)
def save_decision(game_id: str, body: Decision, conn: Conn):
    return game_store.save_decision(conn, game_id, body.customer_id, body.decision, body.seconds, body.viewed)


@app.get("/games/{game_id}/days/{day}/report")
def get_report(game_id: str, day: int, conn: Conn):
    return game_store.get_report(conn, game_id, day)


@app.get("/games/{game_id}/report")
def get_total_report(game_id: str, conn: Conn):
    return game_store.get_total_report(conn, game_id)


@app.get("/games/{game_id}/days/{day}/report/text")
def get_report_text(game_id: str, day: int, conn: Conn):
    return game_store.get_report_text(conn, game_id, day)


@app.get("/games/{game_id}/report/text")
def get_total_report_text(game_id: str, conn: Conn):
    return game_store.get_report_text(conn, game_id)


@app.post("/games/{game_id}/manual-items", status_code=201)
def add_manual_item(game_id: str, body: ManualItem, conn: Conn):
    return game_store.add_manual_item(conn, game_id, body.day, body.text)


if DIST.exists():  # API보다 뒤에 둬야 API 주소를 가리지 않는다
    app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
