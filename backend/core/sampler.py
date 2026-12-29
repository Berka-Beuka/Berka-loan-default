"""게임용 고객 뽑기: 3일 동안 하루 10명씩, 부실 고객은 하루 2~4명."""
import numpy as np
import pandas as pd

N_DAYS, PER_DAY = 3, 10
MIN_BAD, MAX_BAD = 2, 4  # 하루에 나오는 부실 고객 수 범위


def sample_customers(df: pd.DataFrame, seed: int) -> pd.DataFrame:
    """features 표에서 30명을 중복 없이 뽑아 round(날), order(순서)를 붙인다.

    같은 seed면 항상 같은 결과. 정답(default, status)도 들어 있으니 화면에 보내기 전에 뺄 것.
    """
    df = df.sort_values("loan_id")  # CSV든 DB든 읽은 순서와 상관없이 같은 고객이 나오게 한다
    rng = np.random.default_rng(seed)
    n_bad = rng.integers(MIN_BAD, MAX_BAD + 1, size=N_DAYS)  # 날마다 부실 인원
    n_good = PER_DAY - n_bad
    bad = rng.choice(df.loc[df["default"] == 1, "loan_id"], n_bad.sum(), replace=False)
    good = rng.choice(df.loc[df["default"] == 0, "loan_id"], n_good.sum(), replace=False)

    rows = []
    for day in range(N_DAYS):
        # 앞에서부터 그날 인원만큼 꺼내 섞는다
        ids = np.concatenate([bad[:n_bad[day]], good[:n_good[day]]])
        bad, good = bad[n_bad[day]:], good[n_good[day]:]
        rng.shuffle(ids)
        rows += [{"loan_id": i, "round": day + 1, "order": k} for k, i in enumerate(ids, 1)]
    return pd.DataFrame(rows).merge(df, on="loan_id", how="left")
