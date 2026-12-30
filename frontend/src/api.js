// 서버 요청. 실패하면 서버가 준 안내 문구로 오류를 낸다. error.status는 HTTP 번호, 연결이 안 되면 0
async function request(path, body) {
  let response;
  try {
    response = await fetch(path, body === undefined ? undefined : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
  } catch {
    throw Object.assign(new Error('서버에 연결할 수 없습니다. 서버가 켜져 있는지 확인하세요.'), { status: 0 });
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const message = typeof data?.detail === 'string' ? data.detail : `서버 오류 (${response.status})`;
    throw Object.assign(new Error(message), { status: response.status });
  }
  return data;
}

export const startGame = (nickname) => request('/games', { nickname });
export const getDay = (game, day) => request(`/games/${game}/days/${day}`);
export const getCustomers = (game, day) => request(`/games/${game}/days/${day}/customers`);
export const saveDecision = (game, body) => request(`/games/${game}/decisions`, body);
export const getReport = (game, day) => request(`/games/${game}/days/${day}/report`);
export const getTotalReport = (game) => request(`/games/${game}/report`);
// LLM이 쓴 리포트 글. day가 없으면 3일 종합
export const getReportText = (game, day) => request(day ? `/games/${game}/days/${day}/report/text` : `/games/${game}/report/text`);
export const addManualItem = (game, day, text) => request(`/games/${game}/manual-items`, { day, text });
