"""data_manipulation.ipynb 가 읽는 data/*.csv 를 원본 공개 MySQL DB 에서 받아 저장한다.

노트북 2번 셀(주석 처리된 MysqlIO 코드)과 같은 쿼리. 서버 주소/비밀번호가 바뀌어서
(relational.fit.cvut.cz -> relational.fel.cvut.cz) 여기서는 새 주소와 pymysql 을 쓴다.

../data/raw 의 원본 CSV 는 DB 와 값이 다르므로(금액 소수점, 지역 실업률 등) 쓰지 않는다.
그걸로 만들면 transformed_data/final_transformed_data.csv 와 결과가 달라짐.

실행: python prepare_raw_data.py   (loan-default-prediction-main 폴더에서)
"""
from pathlib import Path

import pandas as pd
import pymysql

OUT = Path(__file__).parent / 'data'

QUERIES = {
    'loan': 'SELECT * FROM loan',
    'order': 'SELECT * FROM `order`',
    'trans': 'SELECT * FROM trans WHERE account_id IN (SELECT account_id FROM loan)',
    'disp': 'SELECT * FROM disp',
    'account': 'SELECT * FROM account',
    'client': 'SELECT * FROM client',
    'card': 'SELECT * FROM card',
    'district': 'SELECT * FROM district',
}


def main():
    OUT.mkdir(exist_ok=True)
    conn = pymysql.connect(host='relational.fel.cvut.cz', user='guest',
                           password='ctu-relational', database='financial')
    with conn.cursor() as cur:
        for name, query in QUERIES.items():
            cur.execute(query)
            df = pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description])
            df.to_csv(OUT / f'{name}.csv', index=False)
            print(f'{name:8s} {df.shape}')
    conn.close()


if __name__ == '__main__':
    main()
