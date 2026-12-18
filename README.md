# Berka-loan-default: 대출 심사 게임

플레이어가 은행 심사역이 되어 실제 대출 고객을 승인하거나 거절하고, 게임이 끝나면 **플레이어 자신의 판단 규칙**을 찾아 AI와 비교해 보여 주는 게임입니다. 고객 데이터는 체코 은행의 실제 대출 기록인 Berka 데이터셋을 씁니다.

## 게임 흐름

하루는 다음 순서로 진행됩니다.

```mermaid
flowchart LR
    A[지점장 지시] --> B[경제 뉴스] --> C[심사 매뉴얼] --> D[고객 심사<br/>승인 / 거절] --> E[하루 리포트<br/>내 규칙 vs AI] --> F[매뉴얼 추가]
    F -. 다음 날 .-> A
```

- **심사**: 고객 정보, 잔액 그래프, 거래내역을 보고 도장을 찍습니다.
- **채점**: 정상 고객을 승인하면 이자 수익, 부실 고객을 승인하면 큰 손실이 납니다.
- **리포트**: 플레이어의 선택으로 의사결정나무를 학습해 "평균 잔액이 200만 원을 넘으면 승인" 같은 규칙으로 보여 줍니다. 같은 고객을 AI가 판단했을 때의 손익과 비교합니다.
- **경제 이벤트**: 금리 인상, 금리 인하, 전쟁, 호황에 따라 손익과 상환 부담이 달라집니다.

## 데이터

[Berka 데이터셋(PKDD'99 Financial)](https://relational.fit.cvut.cz/dataset/Financial)의 대출 682건을 씁니다.

| 항목 | 값 |
| --- | --- |
| 대출 건수 | 682건 |
| 부실(status B, D) | 76건 (11.1%) |
| 사용하는 거래 | 대출일 **이전** 거래만 (당일 제외), 54,694건 |
| 원본 표 | loan, account, disp, client, district, card, trans |

- status C와 D는 아직 상환 중인 대출이라서, 결과는 "갚았다"가 아니라 "정상 상환 중", "연체 중"으로 표시합니다.
- 이름과 직업은 Berka에 없으므로 지어낸 값을 붙이고, 게임 안내에 그 사실을 밝힙니다.

## 시스템 구조

무거운 계산은 게임 전에 한 번만 하고, 게임 중에는 저장된 값을 읽습니다.

| 층 | 기술 | 하는 일 |
| --- | --- | --- |
| 데이터 준비 | Python, pandas, scikit-learn, XGBoost, SHAP | Berka 정리, AI 학습, 가상 고객 생성 |
| 저장소 | SQLite | 고객, 정답, 플레이 기록 보관 |
| 게임 서버 | FastAPI | 고객 내주기, 채점, 규칙 찾기, 리포트 |
| 화면 | React | 서버가 준 값을 보여 주기 |

고객 정보와 정답은 서로 다른 표에 저장해서, 정답이 화면으로 새지 않게 합니다. 자세한 설계는 [docs/backend.md](docs/backend.md)에 있습니다.

## 폴더 구조

```
Berka-loan-default/
├── data/
│   ├── raw/                  # Berka 원본 CSV (git 제외, 각자 받기)
│   └── processed/            # 정리된 데이터 (git 제외)
├── notebooks/                # 데이터 정리, 위험 신호, AI 학습
│   └── 01.preprocess.py
├── backend/                  # (예정)
│   ├── core/                 #   채점, 이벤트, 규칙 찾기 함수
│   ├── db/                   #   표 만들기, 고객 넣기 스크립트
│   └── app/                  #   FastAPI 라우트
├── frontend/                 # (예정) React 화면
├── config/                   # (예정) 점수, 이벤트 설정값
├── docs/                     # 기획, 설계, 리서치 문서
├── sql/
├── reports/
└── loan-default-prediction-main/   # 참고용 기존 프로젝트 (새 코드는 쓰지 않음)
```

## 시작하기

1. 저장소를 받고 내 브랜치를 만듭니다.

    ```bash
    git clone https://github.com/Berka-Beuka/Berka-loan-default.git
    cd Berka-loan-default
    git switch -c feature/<이름>
    git push -u origin feature/<이름>
    ```

2. Python 패키지를 설치합니다.

    ```bash
    pip install pandas scikit-learn xgboost shap fastapi uvicorn pymysql
    ```

3. Berka 원본 CSV 7개(`loan`, `account`, `disp`, `client`, `district`, `card`, `trans`)를 `data/raw/`에 넣습니다. 데이터는 git에 올리지 않습니다.

4. 저장소 최상위 폴더에서 전처리를 실행합니다.

    ```bash
    python notebooks/01.preprocess.py
    ```

    `data/processed/loans.csv`(682행, 부실 76건)와 `data/processed/trans_before_loan.csv`(54,694행)가 만들어지면 성공입니다.

## 역할 분담

| 담당 | 하는 일 | 기술 |
| --- | --- | --- |
| A. 데이터·AI + 백엔드 로직 | 고객과 정답 만들기, 채점·규칙 찾기·이벤트 계산 | Python |
| B. 프론트 + API | 플레이어 화면 전체와 서버 API | React, FastAPI |
| C. 기획·설계·검증 | 결정 기록, 데이터·API 명세, 테스트 시나리오 | 문서 |

주차별 할 일과 서로 주고받는 것은 [docs/역할분담.md](docs/역할분담.md)에 있습니다.

## 일정

| 주차 | 목표 |
| --- | --- |
| 1 | Berka 정리와 첫 고객 20명, 화면 시안, 데이터·API 명세 |
| 2 | DB와 채점 함수, 심사 화면과 첫 API |
| 3 | 규칙 찾기와 리포트. **한 판이 처음부터 끝까지 돌아가기** |
| 4 | AI·SHAP, 경제 이벤트, 실제 서버 연결 |
| 5 | 가상 고객, 사용자 테스트, 발표 준비 |

일정이 밀리면 가상 고객 → 전쟁·호황 이벤트 → AI 비교 화면 순서로 1탄에서 뺍니다.

## 협업 규칙

- 각자 `feature/<이름>` 브랜치에서 작업하고, `main`에는 Pull Request로만 합칩니다. `main`에 직접 push하지 않습니다.
- 작업을 시작할 때 `git pull origin main`으로 최신 `main`을 내 브랜치에 받습니다.
- 컬럼 이름, API 응답, 함수 입출력을 바꿀 때는 C에게 먼저 알리고 문서부터 고칩니다.
- 데이터 파일, `.env`, API 키는 올리지 않습니다.

## 문서

| 문서 | 내용 |
| --- | --- |
| [docs/backend.md](docs/backend.md) | 1탄 범위, 백엔드 구조, DB 표, API, 점수와 이벤트 |
| [docs/역할분담.md](docs/역할분담.md) | 담당별 주차 할 일, 함수 약속, 일정 |
| [docs/대출 심사 게임 화면 예시.html](docs/대출%20심사%20게임%20화면%20예시.html) | 화면 시안 (내려받아 브라우저로 열기) |
| [docs/01.탐색/](docs/01.탐색/) | 아이디어 도출, 사례 분석, Lean Canvas, 과제 정의, KPI, 기술 스택 |
| [docs/02.리서치/](docs/02.리서치/) | 사용자 리서치, 페르소나, 로그 설계, EDA, 회의록 |

## 참고

`loan-default-prediction-main/`은 [sorayutmild/loan-default-prediction](https://github.com/sorayutmild/loan-default-prediction)의 Berka 부실 예측 프로젝트(XGBoost, SMOTE)를 가져온 것입니다. 분석 흐름을 참고하는 용도로만 쓰고, 이 프로젝트의 새 코드는 위 폴더 구조를 따릅니다.
