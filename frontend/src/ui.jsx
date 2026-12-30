import sprites from './sprites.json';

/** day가 없으면 3일 전체를 다루는 화면 */
export function Header({ day, title, right }) {
  return <header className="header"><span className="day">{day ? `DAY ${day}` : '3일 전체'}</span><span>{title}</span><span className="right">{right}</span></header>;
}

/** 도트 그림. sprites.json은 화면 예시 HTML의 그림을 [x, y, 너비, 높이, 색]으로 옮긴 것 */
export function Sprite({ name, label, width }) {
  const { box, rects } = sprites[name];
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${box.join(' ')}`} width={width} height={width * box[1] / box[0]} shapeRendering="crispEdges">
      {rects.map(([x, y, w, h, fill], i) => <rect key={i} x={x} y={y} width={w} height={h} fill={fill} />)}
    </svg>
  );
}

export function Row({ label, children }) {
  return <div className="row"><span>{label}</span><b>{children}</b></div>;
}

const STATUS = { valid: '검증됨', reversed: '반대 방향', insignificant: '유효하지 않음', insufficient_sample: '표본 부족' };
export function Status({ value }) {
  return <span className={`status ${value}`}>{STATUS[value]}</span>;
}
