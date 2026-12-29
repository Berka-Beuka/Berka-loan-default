"""터미널에서 한 판을 해 보는 시연용 스크립트. 레포 맨 위 폴더에서 실행한다.

    python -m backend.demo                      하루 10명
    python -m backend.demo --days 3 --seed 7    3일 30명, 다른 고객과 이벤트

먼저 notebooks/01.preprocess.py, 02.features.py를 실행해 data/processed/features.csv가 있어야 한다.
"""
import argparse
from pathlib import Path

import pandas as pd

from backend.core.daily_events import get_news, pick_events
from backend.core.events import apply_event
from backend.core.rules import evaluate_rules, find_rules
from backend.core.sampler import N_DAYS, PER_DAY, sample_customers
from backend.core.scoring import CONFIG, allowed_decisions, score

FEATURES_CSV = Path(__file__).parents[1] / "data" / "processed" / "features.csv"
STAMPS = {"1": "approve", "2": "reject", "3": "hold", "4": "fraud"}
KOREAN = {"approve": "승인", "reject": "거절", "hold": "보류", "fraud": "사기"}
# C, D는 아직 상환 중인 대출이라 "갚았다"고 쓰지 않는다
OUTCOME = {"A": "상환 완료", "B": "만기가 지나도 못 갚음", "C": "정상 상환 중", "D": "연체 중"}


def title(text):
    print(f"\n{'=' * 60}\n{text}\n{'=' * 60}")


def show_customer(number, customer, base_payment):
    payment = f"{customer['monthly_payment']:,.2f}만 원"
    if customer["monthly_payment"] != base_payment:
        payment = f"{base_payment:,.2f} -> {payment} (오늘 뉴스 반영)"
    print(f"\n고객 {number}/{PER_DAY}")
    print(f"  빌릴 돈       {customer['loan_amount']:,.2f}만 원 / {customer['duration_months']}개월")
    print(f"  매달 갚을 돈  {payment}")
    print(f"  지금 잔액     {customer['balance_now']:,.2f}만 원")
    print(f"  한 달 입금액  {customer['monthly_income']:,.2f}만 원")


def ask_stamp(today):
    """누를 수 있는 도장만 보여 주고, 맞는 번호를 누를 때까지 다시 묻는다."""
    allowed = allowed_decisions(today)
    choices = {key: stamp for key, stamp in STAMPS.items() if stamp in allowed}
    menu = " / ".join(f"{key} {KOREAN[stamp]}" for key, stamp in choices.items())
    if "hold" in allowed:
        menu += f"({CONFIG['max_hold_per_day'] - today.count('hold')}번 남음)"
    while True:
        key = input(f"도장 [{menu}]: ").strip()
        if key in choices:
            return choices[key]
        print("  표시된 번호 중에서 골라 주세요.")


def play_day(day, event, customers):
    """하루 심사. 찍은 도장마다 고객 정보, 도장, 손익을 담아 돌려준다."""
    news = get_news(event)
    title(f"{day}일차 뉴스: {news['head']}")
    print(f"{news['body']}\n오늘의 심사 포인트: {news['tip']}")

    records = []
    for original in customers:
        customer = apply_event(original, event)
        show_customer(original["order"], customer, original["monthly_payment"])
        decision = ask_stamp([r["decision"] for r in records])
        profit = score(decision, bool(original["default"]), event)
        records.append({**customer, "decision": decision, "profit": profit})
    return records


def show_report(day, today, history):
    """today는 오늘 찍은 도장, history는 첫날부터 찍은 도장 전부."""
    title(f"{day}일차 리포트")
    print("[결과]")
    table = pd.DataFrame(today).groupby(["decision", "default"])["profit"].agg(["count", "sum"])
    for (decision, default), row in table.iterrows():
        customer = "부실 고객" if default else "정상 고객"
        print(f"  {customer} {KOREAN[decision]}  {row['count']}건  {row['sum']:+,}만 원")
    print(f"  오늘 손익 {sum(r['profit'] for r in today):+,}만 원")
    if day > 1:
        print(f"  누적 손익 {sum(r['profit'] for r in history):+,}만 원")

    rules = find_rules(history)
    result = evaluate_rules(rules, played_ids=[r["loan_id"] for r in history])
    print(f"\n[내 판단 규칙 - 추정, 보류를 뺀 도장 {rules['n_used']}건 기준]")
    for i, rule in enumerate(rules["rules"]):
        print(f"  - {rule}" + (f"  ({result['verdicts'][i]})" if result else ""))
    if result:
        print(f"  심사하지 않은 실제 고객 {result['customers']}명에게 이 규칙을 적용하면")
        if result["default_rate"] is not None:
            print(f"    승인한 고객의 부실률 {result['default_rate']:.1%} (전체 {result['base_rate']:.1%})")
        print(f"    하루 {PER_DAY}명을 심사할 때 예상 손익 {result['profit']:+,}만 원")

    print("\n[오답노트]")
    wrong = [r for r in today if r["decision"] == ("approve" if r["default"] else "reject")]
    for r in wrong:
        print(f"  고객 {r['order']}: {KOREAN[r['decision']]}했지만 실제로는 {OUTCOME[r['status']]}"
              f" (지금 잔액 {r['balance_now']:,.2f}만 원, 매달 갚을 돈 {r['monthly_payment']:,.2f}만 원)")
    if not wrong:
        print("  틀린 고객이 없습니다.")


def main():
    parser = argparse.ArgumentParser(description="대출 심사 게임 터미널 시연")
    parser.add_argument("--days", type=int, default=1, choices=range(1, N_DAYS + 1), help="심사할 날 수")
    parser.add_argument("--seed", type=int, default=42, help="같은 번호면 같은 고객과 이벤트")
    args = parser.parse_args()
    if not FEATURES_CSV.exists():
        parser.exit(1, "features.csv가 없습니다. notebooks/01.preprocess.py, 02.features.py를 먼저 실행하세요.\n")

    game = sample_customers(pd.read_csv(FEATURES_CSV), args.seed)
    events = pick_events(args.seed)
    title("대출 심사 게임")
    print("체코 은행의 실제 대출 기록(Berka)입니다. 금액은 원본 1을 50원으로 바꿔 보여 줍니다.")

    history = []
    for day in range(1, args.days + 1):
        today = play_day(day, events[day - 1], game[game["round"] == day].to_dict("records"))
        history += today
        show_report(day, today, history)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n게임을 그만둡니다.")
