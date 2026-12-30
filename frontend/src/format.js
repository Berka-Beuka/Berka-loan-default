export const DECISION = { approve: '승인', hold: '보류', reject: '거절', fraud: '사기' };
export const money = (v) => v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const profitText = (v) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toLocaleString('en-US')}만 원`;
export const profitClass = (v) => (v < 0 ? 'minus' : v > 0 ? 'plus' : '');
export const percent = (v) => `${(v * 100).toFixed(1)}%`;
