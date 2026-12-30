import { useCallback, useEffect, useRef, useState } from 'react';
import * as api from './api.js';
import { Boss, End, Main, Manual, ManualAdd, News } from './screens.jsx';
import Review from './Review.jsx';
import { Analysis, Report, TotalReport } from './Report.jsx';

const SAVE_KEY = 'berka-game';
// 화면마다 서버에서 받아야 하는 것
const NEEDS = {
  boss: api.getDay, news: api.getDay, manual: api.getDay, review: null,
  analysis: api.getReport, report: api.getReport, manualAdd: api.getReport,
  totalReport: api.getTotalReport, end: api.getTotalReport,
};

function loadSave() {
  try {
    const save = JSON.parse(localStorage.getItem(SAVE_KEY));
    return save?.game && save.screen in NEEDS ? save : null;
  } catch {
    return null;
  }
}

export default function App() {
  const [place, setPlace] = useState({ screen: 'main' }); // { game, day, screen }
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [scale, setScale] = useState(1);
  const [tries, setTries] = useState(0);
  const starting = useRef(false); // 시작을 두 번 눌러도 게임은 하나만
  const { game, day, screen } = place;

  useEffect(() => {
    const fit = () => setScale(Math.min(innerWidth / 1280, innerHeight / 720));
    fit();
    addEventListener('resize', fit);
    return () => removeEventListener('resize', fit);
  }, []);

  // 화면을 옮기면 저장해 두고(새로고침해도 이어서), 그 화면에 필요한 값을 받는다
  const go = useCallback((next) => {
    setData(null);
    setError(null);
    setPlace((now) => {
      const moved = { ...now, ...next };
      if (moved.screen !== 'main') localStorage.setItem(SAVE_KEY, JSON.stringify(moved));
      return moved;
    });
  }, []);

  useEffect(() => {
    const load = NEEDS[screen];
    if (!load) return undefined;
    let ignore = false;
    load(game, day).then((d) => !ignore && setData(d), (e) => !ignore && setError(e));
    return () => { ignore = true; };
  }, [game, day, screen, tries]);

  // 리포트 글은 몇 초 걸려서, 앞 화면에서 미리 만들어 둔다. 실패하면 리포트 화면에서 다시 부른다
  const isLastDay = data?.is_last_day;
  useEffect(() => {
    if (screen === 'analysis') api.getReportText(game, day).catch(() => {});
    if (screen === 'report' && isLastDay) api.getReportText(game).catch(() => {});
  }, [game, day, screen, isLastDay]);

  const start = async (nickname) => {
    if (starting.current) return;
    starting.current = true;
    setError(null);
    try {
      const started = await api.startGame(nickname); // 비우면 서버가 사용자1, 사용자2를 붙인다
      go({ game: started.game_id, nickname: started.nickname, day: 1, screen: 'boss' });
    } catch (e) {
      setError(e);
    }
    starting.current = false;
  };
  const home = () => { localStorage.removeItem(SAVE_KEY); go({ screen: 'main' }); };
  const to = (name) => () => go({ screen: name });

  const canRetry = NEEDS[screen] && !data; // 화면에 필요한 값을 못 받았을 때

  let view;
  if (screen === 'main') {
    const save = loadSave();
    view = <Main onStart={start} onResume={save && save.screen !== 'end' ? () => go(save) : null} lastPlayer={save?.nickname} />;
  } else if (screen === 'review') {
    view = <Review key={`${game}-${day}`} game={game} day={day} onDone={to('analysis')} onError={setError} />;
  } else if (!data) {
    view = <div className="screen loading">{error ? '' : '불러오는 중…'}</div>;
  } else {
    view = {
      boss: () => <Boss day={day} line={data.boss_line} onNext={to('news')} />,
      news: () => <News day={day} event={data.event} onNext={to('manual')} />,
      manual: () => <Manual day={day} manual={data.manual} added={data.added_manual} onNext={to('review')} />,
      analysis: () => <Analysis report={data} onNext={to('report')} />,
      report: () => <Report game={game} report={data} onNext={to(data.is_last_day ? 'totalReport' : 'manualAdd')} />,
      manualAdd: () => <ManualAdd game={game} day={day} options={data.manual_options} onError={setError}
        onNext={() => go({ day: day + 1, screen: 'boss' })} />,
      totalReport: () => <TotalReport game={game} report={data} onNext={to('end')} />,
      end: () => <End report={data} onNext={home} />,
    }[screen]();
  }

  return (
    <div id="stage" style={{ transform: `scale(${scale}) translate(-50%, -50%)` }}>
      {view}
      {error && (
        <div className="error" role="alert">
          <p>{error.message}</p>
          <div>
            {screen !== 'main' && error.status === 404 && <button className="btn dark" onClick={home}>처음으로</button>}
            <button className="btn" onClick={() => { setError(null); if (canRetry) setTries(tries + 1); }}>
              {canRetry ? '다시 시도' : '닫기'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
