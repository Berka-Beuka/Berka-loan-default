# Berka-loan-default: 대출 심사 게임

플레이어가 은행 심사역이 되어 실제 대출 고객을 승인·거절·보류하는 웹 게임입니다. 심사가 끝나면 **플레이어 자신의 판단 규칙**을 찾아 보여 주고, 같은 고객을 심사한 AI와 비교합니다. 고객 데이터는 체코 은행의 실제 대출 기록인 Berka 데이터셋을 씁니다.

지금 브라우저에서 3판 30명을 끝까지 심사할 수 있습니다.

## 실행 방법

Python과 Node.js가 필요합니다. 모든 명령은 레포 맨 위 폴더에서 시작합니다.

### 1. 처음 한 번: 데이터와 화면 준비

Berka 원본 CSV 7개를 `data/raw/`에 넣은 뒤 실행합니다.

```bash
pip install pandas numpy scipy scikit-learn xgboost shap fastapi uvicorn httpx

python notebooks/01.preprocess.py    # 대출 682건 정리
python notebooks/02.features.py      # 위험 신호 계산
python notebooks/03.train.py         # AI 위험도와 SHAP
python -m backend.db.setup_db        # data/processed/game.db 만들기

cd frontend
npm install
npm run build
cd ..
```

`03.train.py`를 건너뛰어도 게임은 되지만, 리포트에서 AI 비교와 복합 조건이 빠집니다.

### 2. 게임 켜기

```bash
python -m uvicorn backend.app.main:app --port 8000
```

- 게임: http://localhost:8000
- API 문서: http://localhost:8000/docs

### 개발할 때

```bash
# 화면 수정: 서버를 켠 채로 다른 터미널에서. 고친 내용이 바로 보임
cd frontend
npm run dev

# 테스트 (Berka 데이터 없이 돌아감)
python -m unittest backend.core.test_events backend.core.test_game backend.core.test_rules backend.core.test_report backend.core.test_compare backend.db.test_db backend.db.test_game_store backend.app.test_api

# 화면 없이 터미널에서 게임하기
python -m backend.demo --days 3 --seed 7
```

## 게임 흐름

한 게임은 **3판, 총 30명**입니다. 한 판에 고객 10명이 나오고, 화면에는 DAY 1~3으로 표시됩니다.

```mermaid
flowchart LR
    A[지점장 호출] --> B[경제 뉴스] --> C[심사 매뉴얼] --> D[고객 10명 심사<br/>승인 / 거절 / 보류] --> E[AI 분석과 리포트<br/>내 규칙, AI와 비교] --> F[매뉴얼 추가]
    E -. 3판을 마치면 .-> G[3일 종합 리포트<br/>30명 전체 결과]
    F -. 다음 판, 총 3판 .-> A
```

| 항목 | 규칙 |
| --- | --- |
| 부실 고객 | 10명 중 2~4명 |
| 도장 | 승인, 거절, 보류(한 판에 2번까지) |
| 점수 (평소) | 정상 승인 +100만 원, 부실 승인 −500만 원, 정상 거절 −30만 원, 부실 거절 0원 |
| 보류 점수 | 정상 고객 −10만 원, 부실 고객 0원 |
| 경제 이벤트 | 금리 인상, 금리 인하, 전쟁, 호황, 코로나. 점수가 달라지고, 금리와 전쟁은 매달 갚을 돈도 바뀜 |
| 결과 공개 | 한 판의 10명을 모두 심사한 뒤 리포트에서 |
| 금액 | 만 원 단위. Berka 금액 1을 50원으로 가정 |

이벤트별 점수와 근거는 [이벤트정리.md](docs/이벤트정리.md)에 있습니다.

## 리포트에서 보여 주는 것

| 화면 | 내용 |
| --- | --- |
| AI 분석 | 도장 기록으로 의사결정나무를 학습해 찾은 내 판단 규칙과, 그 규칙을 심사하지 않은 실제 고객에게 적용한 결과 |
| 결과와 오답노트 | 결과별 손익, 틀린 고객의 AI 위험도와 주요 요인(SHAP) |
| 핵심 항목 | 규칙별 검증 결과, 놓치기 쉬운 복합 조건, 정상 고객을 거절한 기회비용, 판단 편향 |
| AI와 비교 | 같은 고객을 심사한 나와 AI의 혼동 행렬과 손익 |
| 고객 분포도 | 지금 잔액과 상환 부담으로 본 고객들의 실제 결과 |
| 내 심사 습관 | 펼쳐 본 자료와 고민한 시간에 따른 정답률 |

3판을 모두 마치면 같은 내용을 30명 전체로 모은 **3일 종합 리포트**가 나옵니다. DAY별 손익과 맞힌 건수, 3일치 오답노트를 함께 보여 줍니다.

규칙과 습관에는 세 가지 상태를 붙입니다.

- **검증됨**: 우연으로 보기 어려운 차이가 있음
- **유효하지 않음**: 우연과 구분되지 않음
- **표본 부족**: 비교할 건수가 10건 미만이거나 한쪽에 고객이 없음

보류를 뺀 도장이 10건보다 적으면 규칙 대신 경향만 보여 줍니다. 한 게임은 30명뿐이므로 규칙과 습관은 모두 **추정**이고, 한 게임의 손익만으로 나와 AI의 실력을 가릴 수는 없습니다.

## 데이터

[Berka 데이터셋(PKDD'99 Financial)](https://www.kaggle.com/datasets/marceloventura/the-berka-dataset)의 대출 682건을 씁니다.

| 항목 | 값 |
| --- | --- |
| 부실 (status B, D) | 76건 (11.1%) |
| 거래내역 | 대출일 **이전** 거래만 54,694건 (당일 제외) |
| 원본 표 | loan, account, disp, client, district, card, trans |

- status C와 D는 아직 상환 중인 대출이라서 "갚았다"가 아니라 "정상 상환 중", "연체 중"으로 표시합니다.
- 이름, 직업, 대출 사연은 Berka에 없어서 지어낸 값입니다. 게임 첫 화면에서도 알립니다.
- 게임에서는 부실 고객이 10명 중 2~4명으로, 실제 비율(11.1%)보다 많이 나옵니다.

## AI 성능

실제 고객 682명으로 5-fold 교차검증을 5번 반복한 평균입니다. 게임에 쓰는 고객별 위험도와 SHAP은 그 고객을 빼고 학습한 모델에서 얻습니다.

| 모델 | PR-AUC | ROC-AUC | Recall | F1 |
| --- | --- | --- | --- | --- |
| 로지스틱 회귀 | 0.627 | 0.846 | 0.564 | 0.544 |
| XGBoost (게임에 사용) | 0.632 | 0.854 | 0.584 | 0.561 |

- 두 모델의 차이는 fold별 편차보다 작아서 성능은 비슷합니다. 무작위로 고르면 PR-AUC는 약 0.111입니다.
- Recall과 F1은 위험도 0.206 이상을 거절로 보고 계산했습니다. 평소 점수에서 승인과 거절의 기대 손익이 같아지는 값이며, 게임에서는 이벤트 점수에 맞춰 기준이 바뀝니다.

## 시스템 구조

무거운 계산은 게임 전에 한 번만 하고, 게임 중에는 저장된 값을 읽습니다.

| 층 | 기술 | 하는 일 |
| --- | --- | --- |
| 데이터 준비 | pandas, scikit-learn, XGBoost, SHAP | Berka 정리, 위험 신호 계산, AI 학습 |
| 저장소 | SQLite | 고객, 정답, 플레이 기록 보관 |
| 게임 서버 | FastAPI | 고객 내주기, 채점, 규칙 찾기, 리포트 |
| 화면 | React (Vite) | 서버가 준 값을 보여 주기 |

고객 정보와 정답은 서로 다른 표에 저장하고, 정답은 한 판의 심사가 끝난 뒤 리포트에서만 보냅니다.

```
Berka-loan-default/
├── data/                   # raw(원본 CSV), processed(정리된 데이터, game.db). git 제외
├── notebooks/              # 01 정리 → 02 위험 신호 → 03 AI 학습
├── backend/
│   ├── core/               # 고객 뽑기, 이벤트, 채점, 규칙 찾기, 리포트 계산
│   ├── db/                 # 표 만들기, 게임 저장과 조회
│   ├── app/                # FastAPI 서버 (API 7개)
│   └── demo.py             # 터미널 시연
├── frontend/               # React 화면
├── config/                 # 이벤트, 점수, 매뉴얼 문구, 지어낸 이름과 사연
├── docs/                   # 기획, 설계, 리서치 문서
└── loan-default-prediction-main/   # 참고용 기존 프로젝트 (우리 코드 아님)
```

## 역할과 남은 일

| 담당 | 하는 일 |
| --- | --- |
| 개발 | 데이터·AI, 게임 로직, API, 화면 |
| 기획·설계·검증 | 결정 기록, 디자인, 테스트 시나리오, 사용자 테스트 |

- **발표 전에 할 일**: 사용자 테스트, 발표 자료
- **일정이 되면**: 가상 고객과 사기 버튼, 승인한 고객의 이후 거래를 보여 주는 시간차 피드백(논의 중)
- **2단계**: RAG·LLM 퀴즈

## 문서

| 문서 | 내용 |
| --- | --- |
| [backend.md](docs/backend.md) | 처음 정한 범위, DB 표, API, 점수와 이벤트 설계 |
| [화면목록.md](docs/화면목록.md) | 화면별로 서버와 주고받는 값과 응답 예시 |
| [이벤트정리.md](docs/이벤트정리.md) | 경제 이벤트 문구, 점수, 값의 근거 |
| [역할분담.md](docs/역할분담.md) | 초기 역할과 주차별 계획 |
| [화면 예시 HTML](<docs/대출%20심사%20게임%20화면%20예시.html>) | 개발 전에 만든 시안. 새 리포트 항목은 없음 |
| [01.탐색](docs/01.탐색/), [02.리서치](docs/02.리서치/), [03.기획설계](docs/03.기획설계/) | 단계별 기획 문서 |

## 참고

`loan-default-prediction-main/`은 [sorayutmild/loan-default-prediction](https://github.com/sorayutmild/loan-default-prediction)의 Berka 부실 예측 프로젝트입니다. 분석 흐름을 참고하는 용도로만 씁니다.
