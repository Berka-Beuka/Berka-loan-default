import { useCallback, useEffect, useRef, useState } from 'react';
import { getCustomers, getDay, saveDecision } from './api.js';
import { DECISION, money } from './format.js';
import { Header, Row, Sprite } from './ui.jsx';

const FACES = ['customer1', 'customer2', 'customer3'];

export default function Review({ game, day, onDone, onError }) {
  const [customers, setCustomers] = useState(null);
  const [progress, setProgress] = useState(null); // allowed_decisions, hold_left
  const [index, setIndex] = useState(0);
  const [stamp, setStamp] = useState(null);
  const [viewed, setViewed] = useState([]);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false); // 고객을 불러오지 못함
  const openedAt = useRef(0);

  // 이미 찍은 고객은 건너뛰고 이어서 한다
  const load = useCallback(async () => {
    setFailed(false);
    try {
      const [list, info] = await Promise.all([getCustomers(game, day), getDay(game, day)]);
      const next = list.findIndex((c) => !c.decision);
      if (next < 0) { onDone(); return; }
      setCustomers(list);
      setProgress(info);
      setIndex(next);
      setStamp(null);
      setViewed([]);
    } catch (e) {
      setFailed(true);
      onError(e);
    }
  }, [game, day]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [load]);
  useEffect(() => { openedAt.current = performance.now(); }, [customers, index]);

  if (!customers) {
    return <div className="screen loading">{failed ? <button className="btn dark" onClick={load}>고객 다시 불러오기</button> : '불러오는 중…'}</div>;
  }

  const c = customers[index];
  const last = index === customers.length - 1;
  const decide = async (decision) => {
    if (busy) return;
    setBusy(true);
    const seconds = Math.round((performance.now() - openedAt.current) / 100) / 10;
    try {
      setProgress(await saveDecision(game, { customer_id: c.id, decision, seconds, viewed }));
      setStamp(decision);
    } catch (e) {
      onError(e);
      if (e.status === 409) await load(); // 다른 창에서 이미 찍었으면 서버 상태에 맞춘다
    }
    setBusy(false);
  };
  const next = () => { setIndex(index + 1); setStamp(null); setViewed([]); };
  const open = (name) => setViewed([...viewed, name]);
  const can = (decision) => progress.allowed_decisions.includes(decision);
  const changed = c.monthly_payment !== c.base_monthly_payment;

  return (
    <div className="screen">
      <Header day={day} title="창구 심사" right={`고객 ${index + 1} / ${customers.length}`} />
      <div className="desk">
        <div className="side">
          <section className="card">
            <h2>대출 신청</h2>
            <Row label="빌릴 돈">{money(c.loan_amount)}만 원</Row>
            <Row label="기간">{c.duration_months}개월</Row>
            <Row label="매달 갚을 돈">
              {changed ? <><s>{money(c.base_monthly_payment)}</s> → <span className="minus">{money(c.monthly_payment)}만 원</span></> : `${money(c.monthly_payment)}만 원`}
            </Row>
          </section>
          <section className="card">
            <h2>통장 요약</h2>
            <Row label="지금 잔액">{money(c.balance_now)}만 원</Row>
            <Row label="6개월 평균 잔액">{money(c.balance_avg_6m)}만 원</Row>
            <Row label="한 달 입금액">{money(c.monthly_income)}만 원</Row>
          </section>
        </div>
        <div className="customer">
          <h2>{c.name} · {c.job}{c.is_virtual && <span className="virtual">가상 고객</span>}</h2>
          <div className="card say">“{c.reason}”</div>
          <Sprite name={FACES[index % 3]} label="창구에 온 고객" width={264} />
          {stamp && <div className={`stamp ${stamp}`}>{DECISION[stamp]}</div>}
        </div>
        <div className="side">
          <section className="card">
            <h2>6개월 잔액</h2>
            {viewed.includes('balance_chart') ? <BalanceChart series={c.balance_series} />
              : <button className="peek" onClick={() => open('balance_chart')} disabled={!!stamp}>눌러서 그래프 보기</button>}
          </section>
          <section className="card grow">
            <h2>최근 거래</h2>
            {viewed.includes('transactions') ? (
              <div className="scroll">{c.transactions.map((t, i) => <Row key={i} label={t.label}>{t.amount < 0 ? '−' : '+'}{money(Math.abs(t.amount))}만</Row>)}</div>
            ) : <button className="peek" onClick={() => open('transactions')} disabled={!!stamp}>눌러서 거래 보기</button>}
          </section>
        </div>
      </div>
      <div className="stamps">
        {stamp ? (
          <button className="btn dark" onClick={last ? onDone : next}>{last ? '심사 마치고 분석 보기' : '다음 고객'}</button>
        ) : (
          <>
            <button className="btn green" disabled={busy || !can('approve')} onClick={() => decide('approve')}>승인</button>
            <button className="btn yellow" disabled={busy || !can('hold')} onClick={() => decide('hold')}>보류 ({progress.hold_left}번 남음)</button>
            <button className="btn" disabled={busy || !can('reject')} onClick={() => decide('reject')}>거절</button>
            {can('fraud') && <button className="btn dark" disabled={busy} onClick={() => decide('fraud')}>사기</button>}
          </>
        )}
      </div>
    </div>
  );
}

function BalanceChart({ series }) {
  // 가장 큰 값이 위, 0(또는 마이너스 최저)이 아래
  const low = Math.min(0, ...series);
  const span = Math.max(...series, 0) - low || 1;
  const x = (i) => 12 + (series.length > 1 ? i * 276 / (series.length - 1) : 138);
  const y = (v) => 112 - (v - low) / span * 100;
  return (
    <>
      <svg role="img" aria-label={`잔액 변화: ${series.map(money).join(', ')}만 원`} viewBox="0 0 300 124" width="302" height="125">
        <line x1="10" y1={y(0)} x2="290" y2={y(0)} stroke="#12302B" strokeWidth="2" />
        <polyline points={series.map((v, i) => `${x(i)},${y(v)}`).join(' ')} fill="none" stroke="#B93C0B" strokeWidth="4" />
        {series.map((v, i) => <circle key={i} cx={x(i)} cy={y(v)} r="5" fill="#B93C0B" stroke="#fff" strokeWidth="2"><title>{money(v)}만 원</title></circle>)}
      </svg>
      <div className="axis"><span>{series.length > 1 ? `${series.length - 1}개월 전` : ''}</span><span>지금</span></div>
    </>
  );
}
