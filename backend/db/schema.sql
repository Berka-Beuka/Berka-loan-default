-- 대출 심사 게임 표 8개 (docs/backend.md "DB 표"). 금액은 모두 만 원.
-- 정답은 customer_answers에만 둔다. customers는 그대로 화면에 보내도 되는 값만 담는다.

CREATE TABLE IF NOT EXISTS customers (
    id              TEXT PRIMARY KEY,   -- C001 ~ C682. 원본 loan_id와 상관없는 번호
    is_virtual      INTEGER NOT NULL CHECK (is_virtual IN (0, 1)),
    name            TEXT NOT NULL,      -- 이름, 직업, 사연은 지어낸 값
    job             TEXT NOT NULL,
    reason          TEXT NOT NULL,
    loan_amount     REAL NOT NULL,
    duration_months INTEGER NOT NULL,
    monthly_payment REAL NOT NULL,      -- 이벤트를 반영하기 전 금액
    balance_now     REAL NOT NULL,
    balance_avg_6m  REAL NOT NULL,      -- 대출 전 6개월의 하루 평균 잔액
    monthly_income  REAL NOT NULL,
    balance_series  TEXT NOT NULL,      -- JSON [오래된 달, ..., 지금]. 최대 6개
    transactions    TEXT NOT NULL       -- JSON [{"label", "amount"}, ...]. 최근 거래부터
);

CREATE TABLE IF NOT EXISTS customer_answers (
    customer_id TEXT PRIMARY KEY REFERENCES customers (id),
    loan_id     INTEGER UNIQUE,         -- Berka 원본 번호 (공개 데이터라 정답을 찾을 수 있어 숨긴다). 가상 고객은 NULL
    is_default  INTEGER CHECK (is_default IN (0, 1)),
    status      TEXT CHECK (status IN ('A', 'B', 'C', 'D')),
    risk        REAL,                   -- 평소 모델의 AI 위험도 0~1 (AI 학습 뒤에 채움)
    shap        TEXT,                   -- JSON (AI 학습 뒤에 채움)
    draw_number REAL                    -- 가상 고객 추첨 번호 0~1
);

-- 이벤트마다 따로 학습한 모델의 결과. 정답과 마찬가지로 숨긴다
CREATE TABLE IF NOT EXISTS event_scores (
    customer_id TEXT NOT NULL REFERENCES customers (id),
    event       TEXT NOT NULL,          -- config/events.json의 이름
    risk        REAL NOT NULL,
    shap        TEXT NOT NULL,          -- JSON
    PRIMARY KEY (customer_id, event)
);

CREATE TABLE IF NOT EXISTS games (
    id           TEXT PRIMARY KEY,
    seed         INTEGER NOT NULL,      -- 같은 seed면 같은 고객과 이벤트
    current_day  INTEGER NOT NULL DEFAULT 1,
    total_profit INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    nickname     TEXT NOT NULL DEFAULT ''   -- 첫 화면에서 적은 이름. 비우면 시작한 순서대로 사용자1, 사용자2, ...
);

CREATE TABLE IF NOT EXISTS game_days (
    game_id      TEXT NOT NULL REFERENCES games (id),
    day          INTEGER NOT NULL,
    event        TEXT NOT NULL,         -- config/events.json의 이름 (none, rate_up, ...)
    customer_ids TEXT NOT NULL,         -- JSON ["C001", ...]. 나오는 순서대로
    rules        TEXT,                  -- JSON. find_rules 결과 (심사가 끝난 뒤에 채움)
    PRIMARY KEY (game_id, day)
);

CREATE TABLE IF NOT EXISTS decisions (
    game_id     TEXT NOT NULL,
    day         INTEGER NOT NULL,
    customer_id TEXT NOT NULL REFERENCES customers (id),
    decision    TEXT NOT NULL CHECK (decision IN ('approve', 'hold', 'reject', 'fraud')),
    seconds     REAL NOT NULL CHECK (seconds >= 0),  -- 도장을 찍기까지 걸린 시간
    viewed      TEXT NOT NULL DEFAULT '[]',          -- JSON. 펼쳐 본 자료
    profit      INTEGER NOT NULL,
    PRIMARY KEY (game_id, customer_id),              -- 같은 고객에게 두 번 찍지 못한다
    FOREIGN KEY (game_id, day) REFERENCES game_days (game_id, day)
);

-- LLM이 쓴 리포트 글. 같은 리포트를 다시 열 때 또 만들지 않는다
CREATE TABLE IF NOT EXISTS report_texts (
    game_id TEXT NOT NULL REFERENCES games (id),
    day     INTEGER NOT NULL,           -- 0이면 3일 종합
    source  TEXT NOT NULL,              -- 글의 바탕이 된 사실의 해시. 달라지면 다시 쓴다
    body    TEXT NOT NULL,              -- JSON {"summary", "items"}
    PRIMARY KEY (game_id, day)
);

CREATE TABLE IF NOT EXISTS manual_items (
    id      INTEGER PRIMARY KEY,
    game_id TEXT NOT NULL,
    day     INTEGER NOT NULL,
    text    TEXT NOT NULL,
    FOREIGN KEY (game_id, day) REFERENCES game_days (game_id, day)
);
