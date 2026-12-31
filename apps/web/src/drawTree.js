/** 把本轮对阵收成签表枝：半区 → 1/4 区 → 两场会师。 */

function drawCompId(matchId) {
  const s = String(matchId || '');
  const qiu = /-qiu-.+-(Q\d+|R\d+|QF|SF|F)-(\d+)$/.exec(s);
  if (qiu) return Number(qiu[2]) || 0;
  return 0;
}

function nextRoundLabel(round) {
  const r = String(round || '')
    .trim()
    .replace(/^资格赛\s*/i, '')
    .toUpperCase();
  const map = {
    Q1: 'Q2',
    Q2: 'Q3',
    Q3: '正赛',
    R128: 'R64',
    R64: 'R32',
    R32: 'R16',
    R16: '八强',
    QF: '半决赛',
    SF: '决赛',
    F: '冠军',
    十六强: '八强',
    八强: '半决赛',
    半决赛: '决赛',
  };
  return map[r] || '下一轮';
}

export function sortByDraw(matches) {
  return (matches || []).slice().sort((a, b) => {
    const ca = drawCompId(a.id);
    const cb = drawCompId(b.id);
    if (ca !== cb) return ca - cb;
    return String(a.id).localeCompare(String(b.id), undefined, { numeric: true });
  });
}

export function groupDrawTree(matches, roundLabel) {
  const list = sortByDraw(matches);
  if (!list.length) return [];
  const n = list.length;
  const next = nextRoundLabel(roundLabel);
  const pairSize = n >= 2 ? 2 : 1;
  const quarters = [];
  const qTotal = Math.ceil(n / pairSize);
  for (let i = 0; i < n; i += pairSize) {
    const pair = list.slice(i, i + pairSize);
    const qIndex = Math.floor(i / pairSize);
    let title = `1/4区 ${qIndex + 1}`;
    if (qTotal <= 2) title = qIndex === 0 ? '上半区' : '下半区';
    if (n <= 2) title = roundLabel || '本轮';
    quarters.push({
      id: `q-${qIndex}`,
      title,
      nextHint: pair.length > 1 ? `胜者会师${next}` : '',
      nextLabel: pair.length > 1 ? next : '',
      matches: pair,
    });
  }
  if (quarters.length <= 2) {
    return [{ id: 'all', title: roundLabel || '本轮签表', quarters }];
  }
  const mid = Math.ceil(quarters.length / 2);
  return [
    { id: 'up', title: '上半区', quarters: quarters.slice(0, mid) },
    { id: 'dn', title: '下半区', quarters: quarters.slice(mid) },
  ];
}
