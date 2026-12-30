import { useEffect, useState } from 'react';
import { getReportText } from './api.js';
import { DECISION, money, percent, profitClass, profitText } from './format.js';
import { BlindSpots, Facts, MyRules, Prose, RuleTree, Versus, WrongAnalysis } from './Insight.jsx';
import { Header, Row, Status } from './ui.jsx';

export function Analysis({ report, onNext }) {
  const { rules, auto_result: r } = report;
  return (
    <div className="screen">
      <Header day={report.day} title="AI 분석" />
      <div className="analysis">
        <h1>도장 {rules.n_used}건에서 AI가 추정한 내 판단 규칙 <span className="model">의사결정나무</span></h1>
        <RuleTree tree={rules.tree} />
        {!rules.tree && <p className="card">{rules.items[0]}</p>}
        {r && (
          <div className="card strip">
            <h2>심사하지 않은 실제 고객 {r.customers}명에게 쓰면</h2>
            <Facts facts={[
              { label: '승인', value: `${r.approved}명` }, { label: '거절', value: `${r.rejected}명` },
              { label: '승인한 고객의 부실률', value: r.default_rate === null ? '승인 없음' : percent(r.default_rate) },
              { label: '전체 고객의 부실률', value: percent(r.base_rate) },
              { label: '하루 10명 예상 손익', value: profitText(r.profit) }]} />
          </div>
        )}
      </div>
      <div className="foot"><button className="btn" onClick={onNext}>리포트 보기</button></div>
    </div>
  );
}

// 탭 이름, 내용, 쓰인 모델
const TABS = [
  ['결과와 총평', Results, 'LLM'],
  ['숨은 신호', BlindSpots, '의사결정나무 + 조건 탐색 + Fisher 검정'],
  ['오답 분석', WrongAnalysis, 'XGBoost + SHAP'],
  ['나 vs AI', CompareTab, 'XGBoost'],
  ['내 규칙', MyRules, '의사결정나무 + Fisher 검정'],
  ['판단 편향', Bias, 'Fisher 검정'],
  ['고객 분포도', CustomerMap, null],
  ['심사 습관', Behavior, 'Fisher 검정'],
];

// 3일 종합 리포트의 탭. 첫 탭만 다르고 나머지는 하루 리포트와 같다
const TOTAL_TABS = [['3일 결과', TotalResults, null], ['AI 총평', Summary, 'LLM'], ...TABS.slice(1)];

export function Report({ game, report, onNext }) {
  return (
    <Tabs game={game} tabs={TABS} report={report} title={`${report.nickname}님의 리포트`}
      button={report.is_last_day ? '3일 전체 리포트 보기' : '매뉴얼에 추가하기'} onNext={onNext} />
  );
}

export function TotalReport({ game, report, onNext }) {
  return <Tabs game={game} tabs={TOTAL_TABS} report={report} title={`${report.nickname}님의 3일 종합 리포트`} button="심사 마감" onNext={onNext} />;
}

const WRITING = { status: 'writing', summary: '', items: {} };
const TEXT_STATUS = { writing: 'AI가 글을 쓰는 중…', ready: '해설: AI(LLM)가 이 분석을 읽고 씀', failed: 'AI가 해설을 쓰지 못했습니다', off: 'AI 해설이 꺼져 있습니다 (API 키 없음)' };

function Tabs({ game, tabs, report, title, button, onNext }) {
  const [tab, setTab] = useState(0);
  const [text, setText] = useState(WRITING); // LLM이 쓴 글. 없으면 수치와 그림만 보여 준다
  const [tries, setTries] = useState(0);
  useEffect(() => {
    let ignore = false;
    setText(WRITING);
    getReportText(game, report.day).then((t) => !ignore && setText(t), () => !ignore && setText({ ...WRITING, status: 'failed' }));
    return () => { ignore = true; };
  }, [game, report.day, tries]);
  const [, Body, model] = tabs[tab];
  return (
    <div className="screen">
      <Header day={report.day} title={title} />
      <nav className="tabs">
        {tabs.map(([name], i) => <button key={name} aria-pressed={i === tab} onClick={() => setTab(i)}>{name}</button>)}
      </nav>
      <div className="report">
        <div className="guide">
          {model && <span className="model">{model}</span>}
          {Body !== CustomerMap && Body !== TotalResults && <span className="writer" role="status">{TEXT_STATUS[text.status]}</span>}
          {text.status === 'failed' && <button className="toggle" onClick={() => setTries(tries + 1)}>다시 쓰기</button>}
        </div>
        <Body report={report} text={text} />
      </div>
      <div className="foot"><button className="btn" onClick={onNext}>{button}</button></div>
    </div>
  );
}

function Summary({ text }) {
  const empty = { writing: 'AI가 분석 결과를 읽고 총평을 쓰고 있습니다. 다른 탭을 먼저 보셔도 됩니다.', off: 'AI 총평을 켜려면 서버의 .env에 OPENAI_API_KEY가 필요합니다.' };
  return <p className={`card summary scroll ${text.summary ? '' : 'waiting'}`}>{text.summary || empty[text.status] || '이번에는 AI 총평을 받지 못했습니다.'}</p>;
}

function Results({ report, text }) {
  const count = report.results.reduce((n, r) => n + r.count, 0);
  return (
    <div className="columns">
      <section className="wide">
        <h2>{report.nickname}님의 결과: {count}건 심사</h2>
        <ResultTable report={report} count={count} label="오늘 손익" />
        {report.day > 1 && <p className="sum">첫날부터 누적 손익 <b>{profitText(report.cumulative_profit)}</b></p>}
      </section>
      <section>
        <h2>AI 코치 총평</h2>
        <Summary text={text} />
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

function Bias({ report, text }) {
  const { opportunity_cost: cost, judgment_shift: shift } = report.key_items;
  const items = [...shift.map((s, i) => [`judgment_shift.${i}`, s]), ...cost.map((s, i) => [`opportunity_cost.${i}`, s])];
  return (
    <div className="scroll slots">{items.map(([id, s]) => (
      <article key={id} className="card">
        <div className="slot-head"><Status value={s.status} /><b>{s.rule_text}</b></div>
        <Prose text={text} id={id} />
        <Facts facts={s.facts} />
      </article>
    ))}</div>
  );
}

function CompareTab({ report, text }) {
  return <Versus report={report} text={text}><Compare report={report} /></Versus>;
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
        <p className="small">보류를 뺀 도장 {ai.judged}건 중 AI와 같은 판단 <b>{ai.agreed}건</b>. AI는 그 고객을 빼고 학습한 모델로 판단합니다.</p>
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

function Behavior({ report, text }) {
  const { items, judged, median_seconds: seconds } = report.behavior;
  return (
    <div className="behavior">
      <Facts facts={[{ label: '보류를 뺀 도장', value: `${judged}건` }, { label: '고민한 시간의 중앙값', value: `${seconds}초` }]} />
      <Prose text={text} id="behavior.0" />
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
