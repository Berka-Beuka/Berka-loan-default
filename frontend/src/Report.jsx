import { useState } from 'react';
import { DECISION, money, percent, profitClass, profitText } from './format.js';
import { Header, Row, Status } from './ui.jsx';

export function Analysis({ report, onNext }) {
  const { rules, auto_result: r } = report;
  return (
    <div className="screen">
      <Header day={report.day} title="AI 분석" />
      <div className="analysis">
        <div>
          <h1>AI가 찾은 내 판단 규칙 (추정)</h1>
          <p>보류를 뺀 도장 {rules.n_used}건으로 추정했습니다. {rules.kind === 'rules' && `내 선택과 ${Math.round(rules.match_rate * 100)}% 일치합니다.`}</p>
          <ul className="scroll">{rules.items.map((t) => <li key={t} className="card">{t}</li>)}</ul>
        </div>
        <div>
          <h1>같은 규칙을 새 고객에게 쓰면</h1>
          {r ? (
            <>
              <p>심사하지 않은 실제 고객 {r.customers}명을 내 규칙대로 심사했습니다.</p>
              <div className="split"><div className="green">승인 {r.approved}명</div><div className="red">거절 {r.rejected}명</div></div>
              <div className="card big-rows">
                <Row label="승인한 고객의 부실률">{r.default_rate === null ? '승인 없음' : percent(r.default_rate)}</Row>
                <Row label="전체 고객의 부실률">{percent(r.base_rate)}</Row>
                <Row label="하루 10명 심사 예상 손익"><span className={profitClass(r.profit)}>{profitText(r.profit)}</span></Row>
              </div>
              <p className="small">승인한 고객의 부실률이 전체보다 낮아야 잘 고른 규칙입니다.</p>
            </>
          ) : <p className="card">아직 새 고객에게 쓸 규칙이 없습니다. 보류를 뺀 도장이 10건 이상 모이고, 고르는 기준이 뚜렷해야 규칙을 찾을 수 있습니다.</p>}
        </div>
      </div>
      <div className="foot"><button className="btn" onClick={onNext}>리포트 보기</button></div>
    </div>
  );
}

// 탭 이름, 내용, 한 줄 안내
const TABS = [
  ['결과와 오답노트', Results, '오늘 심사한 10명의 손익과, 잘못 판단한 고객의 이유입니다.'],
  ['핵심 항목', KeyItems, '내 규칙이 다른 고객에게도 통하는지, 어떤 판단에서 돈을 잃었는지 보여 줍니다.'],
  ['AI와 비교', Compare, '첫날부터 심사한 고객을 AI도 똑같이 심사했다면 어땠을지 비교합니다.'],
  ['고객 분포도', CustomerMap, '첫날부터 심사한 고객입니다. 점 하나가 한 명이고, 왼쪽 위일수록 잔액이 적고 갚을 돈이 벅찹니다.'],
  ['내 심사 습관', Behavior, '첫날부터 자료를 열어 봤을 때와 오래 고민했을 때 정답률이 달랐는지 비교합니다.'],
];

// 3일 종합 리포트의 탭. 앞의 두 개만 다르고 나머지는 하루 리포트와 같다
const TOTAL_TABS = [
  ['3일 결과', TotalResults, '3일 동안 심사한 30명의 손익을 DAY별, 고객 결과별로 모았습니다.'],
  ['오답노트', TotalNotes, '3일 동안 잘못 판단한 고객과 그 이유입니다.'],
  ...TABS.slice(1),
];

export function Report({ report, onNext }) {
  return (
    <Tabs tabs={TABS} report={report} title={`${report.nickname}님의 리포트`}
      button={report.is_last_day ? '3일 전체 리포트 보기' : '매뉴얼에 추가하기'} onNext={onNext} />
  );
}

export function TotalReport({ report, onNext }) {
  return <Tabs tabs={TOTAL_TABS} report={report} title={`${report.nickname}님의 3일 종합 리포트`} button="심사 마감" onNext={onNext} />;
}

function Tabs({ tabs, report, title, button, onNext }) {
  const [tab, setTab] = useState(0);
  const [, Body, guide] = tabs[tab];
  return (
    <div className="screen">
      <Header day={report.day} title={title} />
      <nav className="tabs">
        {tabs.map(([name], i) => <button key={name} aria-pressed={i === tab} onClick={() => setTab(i)}>{name}</button>)}
      </nav>
      <div className="report"><p className="guide">{guide}</p><Body report={report} /></div>
      <div className="foot"><button className="btn" onClick={onNext}>{button}</button></div>
    </div>
  );
}

function Results({ report }) {
  const count = report.results.reduce((n, r) => n + r.count, 0);
  return (
    <div className="columns">
      <section className="wide">
        <h2>{report.nickname}님의 결과: {count}건 심사</h2>
        <ResultTable report={report} count={count} label="오늘 손익" />
        {report.day > 1 && <p className="sum">첫날부터 누적 손익 <b>{profitText(report.cumulative_profit)}</b></p>}
      </section>
      <section>
        <h2>오답노트 {report.wrong_notes.length}건</h2>
        <WrongNotes notes={report.wrong_notes} />
      </section>
    </div>
  );
}

function ResultTable({ report, count, label }) {
  return (
    <table>
      <thead><tr><th>고객 결과</th><th>건수</th><th>손익</th></tr></thead>
      <tbody>{report.results.map((r) => (
        <tr key={r.label}><th scope="row">{r.label}</th><td>{r.count}건</td><td className={profitClass(r.profit)}>{profitText(r.profit)}</td></tr>
      ))}</tbody>
      <tfoot><tr><th scope="row">{label}</th><td>{count}건</td><td className={profitClass(report.total_profit)}>{profitText(report.total_profit)}</td></tr></tfoot>
    </table>
  );
}

function WrongNotes({ notes, showDay }) {
  return (
    <div className="scroll list">
      {notes.map((w) => (
        <div key={w.name} className="card"><b>{showDay && `DAY ${w.day} · `}{w.name} 고객, {DECISION[w.decision]}했지만 {w.outcome}</b><br />{w.note}</div>
      ))}
      {!notes.length && <p className="card">틀린 고객이 없습니다.</p>}
    </div>
  );
}

function TotalResults({ report }) {
  const { days } = report;
  const sum = (key) => days.reduce((n, d) => n + d[key], 0);
  return (
    <div className="columns">
      <section>
        <h2>DAY별 결과</h2>
        <table>
          <thead><tr><th>날짜</th><th>맞힘</th><th>손익</th></tr></thead>
          <tbody>{days.map((d) => (
            <tr key={d.day}><th scope="row">DAY {d.day} · {d.event}</th><td>{d.correct}/{d.judged}건</td><td className={profitClass(d.profit)}>{profitText(d.profit)}</td></tr>
          ))}</tbody>
          <tfoot><tr><th scope="row">3일 손익</th><td>{sum('correct')}/{sum('judged')}건</td><td className={profitClass(report.total_profit)}>{profitText(report.total_profit)}</td></tr></tfoot>
        </table>
        <p className="small">맞힘은 정상 고객 승인과 부실 고객 거절입니다. 보류는 뺐습니다.</p>
      </section>
      <section>
        <h2>고객 결과별 손익</h2>
        <ResultTable report={report} count={report.results.reduce((n, r) => n + r.count, 0)} label="3일 손익" />
      </section>
    </div>
  );
}

function TotalNotes({ report }) {
  return (
    <div className="columns"><section>
      <h2>오답노트 {report.wrong_notes.length}건</h2>
      <WrongNotes notes={report.wrong_notes} showDay />
    </section></div>
  );
}

function KeyItems({ report }) {
  const { hidden_combos: combos, opportunity_cost: cost, judgment_shift: shift } = report.key_items;
  const groups = [['내 규칙', report.rule_feedback], ['놓치기 쉬운 복합 조건', combos], ['기회비용', cost], ['판단 편향과 이벤트 방어', shift]];
  return (
    <div className="scroll key-items">
      {groups.map(([title, items]) => items.length > 0 && (
        <section key={title}>
          <h2>{title}</h2>
          <div className="slots">{items.map((s) => (
            <article key={s.rule_text} className="card">
              <div className="slot-head"><Status value={s.status} /><b>{s.rule_text}</b></div>
              <p>{s.stat_line}</p><p>{s.cost_or_action}</p><p className="next">다음에 볼 것: {s.next_check}</p>
            </article>
          ))}</div>
        </section>
      ))}
      <section>
        <h2>기본 체크리스트</h2>
        <div className="slots">{report.basic_checklist.map((b) => (
          <p key={b.label} className="card">{b.label}: {report.days ? '3일 동안' : '오늘'} {b.count}명, 그중 {b.approved}명 승인</p>
        ))}</div>
      </section>
    </div>
  );
}

function Compare({ report }) {
  const ai = report.ai_comparison;
  return (
    <div className="compare">
      <div className="matrices">
        <Matrix title="나" matrix={report.confusion_matrix} profit={report.cumulative_profit} />
        {ai ? <Matrix title="AI" matrix={ai.matrix} profit={ai.ai_profit} />
          : <p className="card">AI 학습 결과가 없어 비교할 수 없습니다. (notebooks/03.train.py)</p>}
      </div>
      {ai && (
        <p>보류를 뺀 도장 {ai.judged}건 중 <b>{ai.agreed}건</b>이 AI와 같았습니다.
          AI는 그 고객을 빼고 학습한 모델로 위험도를 구하고, 거절이 이득인 기준을 넘으면 거절합니다.</p>
      )}
    </div>
  );
}

function Matrix({ title, matrix: m, profit }) {
  const cell = (n, name, good) => <td className={good ? 'right-cell' : 'wrong-cell'}><b>{n}명</b><span>{good ? '○' : '✕'} {name}</span></td>;
  return (
    <section>
      <h2>{title} <span className={profitClass(profit)}>{profitText(profit)}</span></h2>
      <table className="matrix">
        <thead><tr><td /><th scope="col">정상 고객</th><th scope="col">부실 고객</th></tr></thead>
        <tbody>
          <tr><th scope="row">승인</th>{cell(m.approve_normal, '이자 수익', true)}{cell(m.approve_default, '부실 손실', false)}</tr>
          <tr><th scope="row">거절</th>{cell(m.reject_normal, '기회비용', false)}{cell(m.reject_default, '손실 방어', true)}</tr>
        </tbody>
      </table>
      <p className="small">{m.other > 0 ? `보류 ${m.other}명은 표에서 뺐습니다.` : ' '}</p>
    </section>
  );
}

const COLOR = { false: '#2a78d6', true: '#B93C0B' };
/** 도장은 모양으로: 승인 ●, 거절 ■, 보류 ▲ */
function Mark({ x, y, decision, color }) {
  const style = { fill: color, stroke: '#fff', strokeWidth: 2 };
  if (decision === 'approve') return <circle cx={x} cy={y} r="8" {...style} />;
  if (decision === 'reject') return <rect x={x - 7} y={y - 7} width="14" height="14" {...style} />;
  return <path d={`M${x} ${y - 9}L${x + 9} ${y + 7}H${x - 9}Z`} {...style} />;
}

function ticks(low, high) {
  const rough = (high - low) / 5 || 1;
  const unit = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].find((k) => k * unit >= rough) * unit;
  const start = Math.floor(low / step);
  const end = Math.max(Math.ceil(high / step), start + 1);
  return Array.from({ length: end - start + 1 }, (_, i) => (start + i) * step);
}

const LOG_TICKS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000];

function CustomerMap({ report }) {
  const [hover, setHover] = useState(null);
  const [table, setTable] = useState(false);
  const points = report.customer_map.filter((p) => p.payment_burden !== null);
  const missing = report.customer_map.length - points.length;
  const xs = ticks(Math.min(0, ...points.map((p) => p.balance_now)), Math.max(1, ...points.map((p) => p.balance_now)));
  // 상환 부담은 5~20%에 몰려 있고 몇 명만 100%를 넘어서 로그 눈금을 쓴다
  const burdens = points.map((p) => p.payment_burden);
  const from = LOG_TICKS.findLastIndex((t) => t <= Math.min(...burdens, 5));
  const to = LOG_TICKS.findIndex((t) => t >= Math.max(...burdens, 20));
  const ys = LOG_TICKS.slice(Math.max(from, 0), to < 0 ? undefined : to + 1);
  const x = (v) => 60 + (v - xs[0]) / (xs.at(-1) - xs[0]) * 1030;
  const y = (v) => 330 - Math.log(Math.min(Math.max(v, ys[0]), ys.at(-1)) / ys[0]) / Math.log(ys.at(-1) / ys[0]) * 300;
  const result = (p) => (p.is_default ? '부실' : '정상');
  return (
    <div className="map">
      <div className="map-head">
        <div className="legend">
          <span><svg width="18" height="18"><circle cx="9" cy="9" r="7" fill={COLOR.false} /></svg>정상</span>
          <span><svg width="18" height="18"><circle cx="9" cy="9" r="7" fill={COLOR.true} /></svg>부실</span>
          <i />
          {['approve', 'reject', 'hold'].map((d) => <span key={d}><svg width="20" height="20"><Mark x={10} y={10} decision={d} color="#5F6F6A" /></svg>{DECISION[d]}</span>)}
        </div>
        <button className="toggle" onClick={() => setTable(!table)}>{table ? '그래프로 보기' : '표로 보기'}</button>
      </div>
      {table ? (
        <div className="scroll card"><table>
          <thead><tr><th>고객</th><th>도장</th><th>결과</th><th>지금 잔액</th><th>상환 부담</th></tr></thead>
          <tbody>{report.customer_map.map((p) => (
            <tr key={p.name}><th scope="row">{p.name} (DAY {p.day})</th><td>{DECISION[p.decision]}</td><td>{result(p)}</td><td>{money(p.balance_now)}만 원</td><td>{p.payment_burden === null ? '입금 없음' : `${p.payment_burden}%`}</td></tr>
          ))}</tbody>
        </table></div>
      ) : (
        <div className="card plot">
          <svg viewBox="0 0 1130 390" role="img" aria-label="첫날부터 심사한 고객의 지금 잔액과 상환 부담 분포">
            {ys.map((t) => <g key={t}><line x1="60" x2="1090" y1={y(t)} y2={y(t)} className="grid" /><text x="52" y={y(t) + 5} textAnchor="end">{t}%</text></g>)}
            {xs.map((t) => <text key={t} x={x(t)} y="352" textAnchor="middle">{t.toLocaleString('en-US')}</text>)}
            <line x1="60" x2="1090" y1="330" y2="330" stroke="#12302B" />
            <text x="575" y="380" textAnchor="middle">지금 잔액 (만 원)</text>
            <text x="8" y="14">한 달 입금액 대비 매달 갚을 돈 (로그 눈금)</text>
            {points.map((p) => (
              <g key={p.name} tabIndex="0" aria-label={`${p.name}, ${DECISION[p.decision]}, ${result(p)}`} onMouseEnter={() => setHover(p)} onMouseLeave={() => setHover(null)}
                onFocus={() => setHover(p)} onBlur={() => setHover(null)}>
                <circle cx={x(p.balance_now)} cy={y(p.payment_burden)} r="15" fill="transparent" />
                <Mark x={x(p.balance_now)} y={y(p.payment_burden)} decision={p.decision} color={COLOR[p.is_default]} />
              </g>
            ))}
          </svg>
          {hover && (
            <div className="tooltip" style={{ left: `${x(hover.balance_now) / 11.3}%`, top: `${y(hover.payment_burden) / 3.9}%`,
              transform: `translate(${x(hover.balance_now) > 750 ? 'calc(-100% - 16px)' : '16px'}, ${y(hover.payment_burden) > 200 ? '-100%' : '0'})` }}>
              <b>{hover.name}</b> (DAY {hover.day})<br />{DECISION[hover.decision]}, 실제로 {result(hover)}<br />잔액 {money(hover.balance_now)}만 원<br />상환 부담 {hover.payment_burden}%
            </div>
          )}
        </div>
      )}
      {missing > 0 && !table && <p className="small">한 달 입금액이 없는 고객 {missing}명은 그래프에서 뺐습니다.</p>}
    </div>
  );
}

function Behavior({ report }) {
  const { items, judged, median_seconds: seconds } = report.behavior;
  return (
    <div className="behavior">
      <p>보류를 뺀 도장 {judged}건을 셌습니다. 고민한 시간의 중앙값은 <b>{seconds}초</b>입니다.</p>
      <div className="habits">{items.map((item) => (
        <section key={item.groups[0].label} className="card">
          <Status value={item.status} />
          {item.groups.map((g) => (
            <div key={g.label} className="habit">
              <Row label={g.label}>{g.count ? `${percent(g.correct / g.count)} (${g.correct}/${g.count}건)` : '0건'}</Row>
              <div className="bar"><div style={{ width: `${g.count ? g.correct / g.count * 100 : 0}%` }} /></div>
            </div>
          ))}
        </section>
      ))}</div>
      <p className="small">막대는 정답률(정상 승인, 부실 거절)입니다. 어려운 고객일수록 오래 볼 수 있어서 원인이 아니라 경향(추정)으로만 읽어 주세요.</p>
    </div>
  );
}
