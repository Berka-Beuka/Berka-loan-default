import { useState } from 'react';
import { addManualItem } from './api.js';
import { profitText } from './format.js';
import { Header, Sprite } from './ui.jsx';

export function Main({ onStart, onResume, lastPlayer }) {
  const [nickname, setNickname] = useState('');
  return (
    <div className="screen main">
      <div className="main-body">
        <div className="main-text">
          <h1>대출 심사 게임</h1>
          <p className="lead">통장을 읽고, 빌려줄지 말지 결정하세요.</p>
          <p className="notice">고객의 통장과 대출은 체코 은행의 실제 기록(Berka)입니다. 금액은 원본 1을 50원으로 바꿨고, 이름·직업·사연은 지어낸 값입니다.</p>
          <form onSubmit={(e) => { e.preventDefault(); onStart(nickname); }}>
            <label>닉네임
              <input value={nickname} onChange={(e) => setNickname(e.target.value)} maxLength={10} placeholder="비우면 사용자1, 2…" autoComplete="off" />
            </label>
            <button className="btn yellow big">{onResume ? '새로 시작' : '시작'}</button>
          </form>
          {onResume && <button className="btn green" onClick={onResume}>{lastPlayer ? `${lastPlayer} 이어하기` : '이어하기'}</button>}
        </div>
        <Sprite name="bank" label="은행 건물" width={520} />
      </div>
      <div className="ground" />
    </div>
  );
}

export function Boss({ day, title = '지점장 호출', line, button = '네, 알겠습니다', onNext }) {
  return (
    <div className="screen">
      <Header day={day} title={title} />
      <div className="boss-room"><Sprite name="boss" label="화난 지점장" width={400} /></div>
      <div className="talk">
        <div><h2>지점장</h2><p>“{line}”</p></div>
        <button className="btn" onClick={onNext}>{button}</button>
      </div>
    </div>
  );
}

export function End({ report, onNext }) {
  const total = report.cumulative_profit;
  const ai = report.ai_comparison;
  const people = Object.values(report.confusion_matrix).reduce((a, b) => a + b, 0);
  const line = `${report.nickname}, 3일 동안 ${people}명을 심사해서 ${profitText(total)}이야. `
    + (ai ? `AI였다면 ${profitText(ai.ai_profit)}. ` : '')
    + (total < 0 ? '매뉴얼부터 다시 외워 와.' : '이 정도면 창구를 맡겨도 되겠어.');
  return <Boss day={report.day} title="3일 심사 마감" line={line} button="처음으로" onNext={onNext} />;
}

export function News({ day, event, onNext }) {
  return (
    <div className="screen">
      <Header day={day} title="아침 뉴스" />
      <div className="news-room">
        <div className="tv">
          <div className="banner">{event.name === '평소' ? '오늘의 경제 소식' : '긴급 경제 속보'}</div>
          <div className="tv-body">
            <div><h1>{event.head}</h1><p>{event.body}</p></div>
            <svg role="img" aria-label="경제 변화 그림" viewBox="0 0 12 10" width="240" height="200" shapeRendering="crispEdges">
              {event.bars.map((v, i) => <rect key={i} x={i * 3 + 0.5} y={10 - v} width="2" height={v} fill={i === 3 ? '#B93C0B' : '#7FB5A5'} />)}
            </svg>
          </div>
          <div className="tip">오늘 심사 포인트: {event.tip}</div>
        </div>
        <button className="btn" onClick={onNext}>은행으로 출근</button>
      </div>
    </div>
  );
}

export function Manual({ day, manual, added, onNext }) {
  return (
    <div className="screen">
      <Header day={day} title="은행 오픈" />
      <div className="manual">
        <div className="bank-side">
          <Sprite name="bank" label="은행 건물" width={380} />
          <div className="sign">영업 중</div>
          {added.length > 0 && (
            <div className="card added"><b>내가 추가한 매뉴얼</b><ul>{added.map((m) => <li key={m}>{m}</li>)}</ul></div>
          )}
        </div>
        <div className="manual-text">
          <h1>매뉴얼: 대출 부실 전조</h1>
          <p>부실은 만기까지 못 갚았거나, 갚는 도중 연체된 대출입니다.</p>
          <ol>{manual.map((m, i) => <li key={m.title}><span className="no">{i + 1}</span><div><b>{m.title}</b><br />{m.desc}</div></li>)}</ol>
          <button className="btn" onClick={onNext}>고객 받기</button>
        </div>
      </div>
    </div>
  );
}

export function ManualAdd({ game, day, options, onNext, onError }) {
  const [picked, setPicked] = useState([]);
  const [busy, setBusy] = useState(false);
  const toggle = (text) => setPicked(picked.includes(text) ? picked.filter((p) => p !== text) : [...picked, text]);
  const save = async () => {
    setBusy(true);
    try {
      for (const text of picked) {
        // 409는 이미 추가한 문구라서 넘어간다 (중간에 끊겨 다시 누른 경우)
        await addManualItem(game, day, text).catch((e) => { if (e.status !== 409) throw e; });
      }
      onNext();
    } catch (e) {
      onError(e);
      setBusy(false);
    }
  };
  return (
    <div className="screen">
      <Header day={day} title="하루 마감" />
      <div className="manual-add">
        <h1>매뉴얼 추가</h1>
        <p>오늘 배운 것 중 내일 매뉴얼에 넣을 항목을 고르세요.</p>
        {options.map((text) => (
          <label key={text} className="card"><input type="checkbox" checked={picked.includes(text)} onChange={() => toggle(text)} />{text}</label>
        ))}
        {!options.length && <p className="card">오늘 새로 추가할 항목이 없습니다.</p>}
        <button className="btn" disabled={busy} onClick={save}>DAY {day + 1} 시작</button>
      </div>
    </div>
  );
}
