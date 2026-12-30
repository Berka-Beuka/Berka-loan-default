// AI 분석 화면: 숨은 신호, 규칙 나무, 나와 AI의 대결, SHAP. 설명 글은 LLM이 쓰고(Prose) 여기서는 그림과 수치만 그린다
import { useState } from 'react';
import { DECISION, money, percent, profitClass, profitText } from './format.js';
import { Row, Status } from './ui.jsx';

const ME = '#1B8A69', AI = '#5B4BC4', BASE = '#8A9893';
const RISKY = '#B93C0B', SAFE = '#2a78d6'; // 고객 분포도의 부실, 정상과 같은 색

/** LLM이 쓴 글. 글이 없으면 미리 써 둔 문장으로 채우지 않고 자리를 비운다 */
export function Prose({ text, id }) {
  if (text.items[id]) return <p className="prose">{text.items[id]}</p>;
  return text.status === 'writing' ? <p className="prose waiting">AI가 읽고 있습니다…</p> : null;
}

export function Facts({ facts }) {
  return <dl className="facts">{facts.map((f) => <div key={f.label}><dt>{f.label}</dt><dd>{f.value}</dd></div>)}</dl>;
}

function Bar({ label, value, max, color, text }) {
  return (
    <div className="hbar" title={`${label}: ${text}`}>
      <span>{label}</span>
      <div><i style={{ width: `${max ? Math.max(value, 0) / max * 100 : 0}%`, background: color }} /></div>
      <b>{text}</b>
    </div>
  );
}

function Pick({ options, value, onChange }) {
  return <div className="pick">{options.map((name, i) => <button key={name} className="toggle" aria-pressed={i === value} onClick={() => onChange(i)}>{name}</button>)}</div>;
}

// ----- 숨은 신호 -----
const SPOT = { trap: '안전해 보였던 함정', missed: '놓친 좋은 고객' };

export function BlindSpots({ report, text }) {
  const [at, setAt] = useState(0);
  const spots = report.blind_spots;
  if (!spots.length) return <p className="card">보류를 뺀 도장이 10건 이상 모이고 승인과 거절의 기준이 잡혀야 찾을 수 있습니다. (지금 {report.rules.n_used}건)</p>;
  const s = spots[at];
  const rate = (g) => (g.customers ? g.defaults / g.customers : 0);
  const max = Math.max(rate(s.matched), rate(s.others), 0.01);
  return (
    <div className="insight">
      <Pick options={spots.map((p) => SPOT[p.kind])} value={at} onChange={setAt} />
      <div className="columns">
        <section className="scroll">
          <div className="slot-head"><Status value={s.status} /><h2>{s.text}</h2></div>
          <div className="card">
            <p className="small">{s.kind === 'trap' ? '내 규칙이 승인하는' : '내 규칙이 거절하는'} 새 고객의 실제 부실률</p>
            <Bar label={`이 조건에 맞음 (${s.matched.customers}명)`} value={rate(s.matched)} max={max} color={s.kind === 'trap' ? RISKY : SAFE} text={percent(rate(s.matched))} />
            <Bar label={`맞지 않음 (${s.others.customers}명)`} value={rate(s.others)} max={max} color={BASE} text={percent(rate(s.others))} />
          </div>
          <Prose text={text} id={`blind_spots.${at}`} />
          <Facts facts={[
            { label: `내가 ${s.kind === 'trap' ? '승인' : '거절'}한 해당 고객`, value: `${s.mine.count}명` },
            { label: '그중 틀림', value: `${s.mine.wrong}명` }, { label: '손익', value: profitText(s.mine.profit) },
            ...(s.ai_rejected === null ? [] : [{ label: '해당 고객 중 AI가 거절', value: `${s.ai_rejected}/${s.matched.customers}명` }]),
          ]} />
        </section>
        {s.twins.length > 0 && (
          <section>
            <h2>비슷해 보이는 두 고객</h2>
            <Twins twins={s.twins} base={s.base} signal={s.signal} />
          </section>
        )}
      </div>
    </div>
  );
}

function Twins({ twins, base, signal }) {
  const all = twins.flatMap((t) => t.balance_series);
  const low = Math.min(0, ...all), high = Math.max(...all, 1);
  const y = (v) => 100 - (v - low) / (high - low) * 84;
  const same = [['지금 잔액', 'balance_now'], ['한 달 입금액', 'monthly_income'], ['매달 갚을 돈', 'monthly_payment']];
  return (
    <div className="twins">{twins.map((t) => {
      const n = t.balance_series.length, x = (i) => (n > 1 ? 10 + i * 230 / (n - 1) : 125);
      const at = t.balance_series.indexOf(Math.min(...t.balance_series)), color = t.is_default ? RISKY : SAFE;
      return (
        <div key={t.is_default} className="card">
          <b className="twin-head" style={{ background: color }}>실제: {t.is_default ? '부실' : '정상'}</b>
          {same.map(([label, key]) => <Row key={key} label={label}>{money(t[key])}만 원</Row>)}
          <svg viewBox="0 0 250 112" role="img" aria-label={`최근 잔액 ${t.balance_series.map((v) => `${money(v)}만 원`).join(', ')}`}>
            <line x1="0" x2="250" y1={y(0)} y2={y(0)} stroke="#C9D3CB" />
            <polyline points={t.balance_series.map((v, i) => `${x(i)},${y(v)}`).join(' ')} fill="none" stroke={color} strokeWidth="3" />
            {t.balance_series.map((v, i) => (
              <circle key={i} cx={x(i)} cy={y(v)} r={i === at ? 7 : 4} fill={color} stroke="#fff" strokeWidth="2"><title>{money(v)}만 원</title></circle>
            ))}
          </svg>
          <p className="small">{signal}: <b>{base}의 {t.ratio}배</b></p>
        </div>
      );
    })}</div>
  );
}

// ----- 내 규칙 나무 -----
export function RuleTree({ tree }) {
  if (!tree) return <p className="card">아직 나무를 그릴 만큼 기준이 드러나지 않았습니다. 보류를 뺀 도장이 10건 이상 필요합니다.</p>;
  const boxes = [], lines = [];
  let leaves = 0, depth = 0;
  // 끝 갈래에 차례로 자리를 주고, 위 갈래는 아래 둘의 가운데에 놓는다
  const place = (node, level) => {
    depth = Math.max(depth, level);
    if (node.decision) {
      const box = { node, level, slot: leaves++ + 0.5 };
      boxes.push(box);
      return box;
    }
    const no = place(node.no, level + 1), yes = place(node.yes, level + 1);
    const box = { node, level, slot: (no.slot + yes.slot) / 2 };
    boxes.push(box);
    lines.push([box, no, '아니오'], [box, yes, '예']);
    return box;
  };
  place(tree, 0);
  const x = (b) => b.slot * 1160 / leaves, y = (b) => 4 + b.level * 88;
  return (
    <svg className="tree" viewBox={`0 0 1160 ${depth * 88 + 62}`} style={{ height: depth * 88 + 62 }} role="img" aria-label="도장 기록으로 추정한 내 판단 규칙 나무">
      {lines.map(([a, b, label]) => {
        const mx = (x(a) + x(b)) / 2, my = (y(a) + 54 + y(b)) / 2;
        return <g key={`${x(b)}-${b.level}`}><line x1={x(a)} y1={y(a) + 54} x2={x(b)} y2={y(b)} stroke="#12302B" strokeWidth="2" />
          <rect x={mx - 24} y={my - 11} width="48" height="22" fill="#F1F4EE" /><text x={mx} y={my + 5} textAnchor="middle" fontSize="15">{label}</text></g>;
      })}
      {boxes.map((b) => {
        const { node } = b, w = node.decision ? 140 : 250;
        const color = node.decision ? (node.decision === 'approve' ? '#2F7A68' : '#B93C0B') : '#fff';
        return (
          <g key={`${x(b)}-${b.level}`} transform={`translate(${x(b) - w / 2}, ${y(b)})`} fill={node.decision ? '#fff' : '#12302B'} textAnchor="middle">
            <rect width={w} height="54" fill={color} stroke="#12302B" strokeWidth="3" />
            <text x={w / 2} y="22" fontSize="16">{node.decision ? `규칙 ${node.rule + 1}: ${DECISION[node.decision]}` : node.label}</text>
            <text x={w / 2} y="43" fontSize={node.decision ? 14 : 17} fontWeight="700">{node.decision ? `승인 ${node.approve} · 거절 ${node.reject}` : `${node.cut} 초과?`}</text>
          </g>
        );
      })}
    </svg>
  );
}

export function MyRules({ report, text }) {
  const { rules } = report;
  return (
    <div className="scroll insight">
      <p className="small"><b>{rules.n_used < 20 ? '초기 추정' : '추정'}</b> · 보류를 뺀 도장 {rules.n_used}건{rules.match_rate !== null && ` · 실제 선택과 일치 ${Math.round(rules.match_rate * 100)}%`}</p>
      <RuleTree tree={rules.tree} />
      <Prose text={text} id="tree.0" />
      <div className="slots">{report.rule_feedback.map((r, i) => (
        <article key={r.rule_text} className="card">
          <div className="slot-head"><Status value={r.status} /><b>{rules.tree && `규칙 ${i + 1}. `}{r.rule_text}</b></div>
          <Prose text={text} id={`rule_feedback.${i}`} />
          <Facts facts={r.facts} />
        </article>
      ))}</div>
    </div>
  );
}

// ----- 나 vs AI -----
const WHO = { me: ['내 규칙', ME], ai: ['AI (XGBoost)', AI], all: ['전부 승인 (기준선)', BASE] };
const MEASURES = [['손익', 'profit', profitText], ['승인해 버린 부실 고객', 'missed_defaults', (v) => `${v}명`], ['거절해 버린 정상 고객', 'rejected_normals', (v) => `${v}명`]];

export function Versus({ report, text, children }) {
  const { duel, focus } = report;
  const views = [duel && [`새 고객 ${duel.customers}명 대결`, <Duel key="d" duel={duel} text={text} />], focus && ['무엇을 보고 판단했나', <Focus key="f" focus={focus} text={text} />],
    ['내가 심사한 고객', children]].filter(Boolean);
  const [at, setAt] = useState(0);
  return (
    <div className="insight">
      <Pick options={views.map(([name]) => name)} value={at} onChange={setAt} />
      {views[at][1]}
    </div>
  );
}

function Duel({ duel, text }) {
  return (
    <>
      <div className="measures">{MEASURES.map(([name, key, format]) => {
        const max = Math.max(...duel.sides.map((s) => s[key]));
        return <section key={key} className="card"><h2>{name}</h2>{duel.sides.map((s) => <Bar key={s.who} label={WHO[s.who][0]} value={s[key]} max={max} color={WHO[s.who][1]} text={format(s[key])} />)}</section>;
      })}</div>
      <Prose text={text} id="duel.0" />
      <Facts facts={[{ label: '새 고객 중 부실', value: `${duel.defaults}/${duel.customers}명` }, { label: '나와 AI의 판단이 갈린 고객', value: `${duel.differ}명` },
        { label: '그중 AI가 맞음', value: `${duel.ai_right}명` }, { label: '그중 내 규칙이 맞음', value: `${duel.differ - duel.ai_right}명` }]} />
      <p className="small">평소 점수로 계산했습니다. 실제 부실 비율 그대로라 전부 승인해도 이익이 납니다.</p>
    </>
  );
}

function Focus({ focus, text }) {
  const max = Math.max(...focus.flatMap((f) => [f.me, f.ai]));
  return (
    <div className="columns">
      <section className="wide card focus">
        <div className="legend"><span><i className="key" style={{ background: ME }} />나 (의사결정나무)</span><span><i className="key" style={{ background: AI }} />AI (SHAP)</span></div>
        {focus.map((f) => (
          <div key={f.label} className="focus-row"><span>{f.label}</span><div>
            <Bar label="" value={f.me} max={max} color={ME} text={percent(f.me)} /><Bar label="" value={f.ai} max={max} color={AI} text={percent(f.ai)} />
          </div></div>
        ))}
      </section>
      <section><Prose text={text} id="focus.0" /></section>
    </div>
  );
}

// ----- 오답 분석 -----
export function WrongAnalysis({ report, text }) {
  const [at, setAt] = useState(0);
  const notes = report.wrong_notes, w = notes[at];
  if (!w) return <p className="card">틀린 고객이 없습니다.</p>;
  return (
    <div className="columns wrong">
      <div className="scroll picks">{notes.map((n, i) => (
        <button key={`${n.day}-${n.name}`} aria-pressed={i === at} onClick={() => setAt(i)}>
          <b>{report.days && `DAY ${n.day} · `}{n.name}</b><span>{DECISION[n.decision]} → {n.outcome}</span>
        </button>
      ))}</div>
      <section className="scroll">
        <div className="wrong-head"><h2>{DECISION[w.decision]}했지만 {w.outcome}</h2><b className={profitClass(w.profit)}>{profitText(w.profit)}</b>
          {w.missed > 0 && <span className="small">승인했다면 +{w.missed.toLocaleString('en-US')}만 원 더</span>}</div>
        <Prose text={text} id={`wrong_notes.${at}`} />
        {w.risk !== null && <><Gauge note={w} /><Shap note={w} /></>}
      </section>
    </div>
  );
}

function Gauge({ note: w }) {
  return (
    <div className="card gauge">
      <Row label={<>XGBoost 예측 부실 위험도 <b>{percent(w.risk)}</b></>}>AI 판단: {DECISION[w.ai_decision]}{w.ai_decision === w.decision && ' (AI도 틀림)'}</Row>
      <div className="track"><i style={{ width: `${w.risk * 100}%`, background: w.risk >= w.cutoff ? RISKY : SAFE }} /><u style={{ left: `${w.cutoff * 100}%` }} /></div>
      <span className="small" style={{ marginLeft: `${Math.min(w.cutoff * 100, 70)}%` }}>▲ 거절 기준 {percent(w.cutoff)}</span>
    </div>
  );
}

function Shap({ note: w }) {
  const rows = [...w.factors, { label: '나머지 신호의 합', effect: w.rest, value: null }];
  const max = Math.max(...rows.map((f) => Math.abs(f.effect)), 0.01);
  return (
    <div className="card shap">
      <div className="shap-row head"><span>SHAP 분석</span><div><em>← 위험을 낮춤</em><em>위험을 높임 →</em></div></div>
      {rows.map((f) => {
        const width = Math.abs(f.effect) / max * 40, up = f.effect > 0;
        return (
          <div key={f.label} className="shap-row" title={`${f.label}: SHAP ${f.effect}`}>
            <span>{f.label}{f.value && <small> {f.value}</small>}</span>
            <div><i style={{ width: `${width}%`, left: up ? '50%' : `${50 - width}%`, background: up ? RISKY : SAFE }} />
              <b style={up ? { left: `${50 + width + 1}%` } : { right: `${50 + width + 1}%` }}>{up ? '+' : '−'}{Math.abs(f.effect).toFixed(2)}</b></div>
          </div>
        );
      })}
    </div>
  );
}
