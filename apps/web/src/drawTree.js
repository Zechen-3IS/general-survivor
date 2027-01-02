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

export function isSplitSegmentLabel(text) {
  return /上半区|下半区|第[1-3一二三]段/.test(String(text || ''));
}

function fullRoundMatchCount(roundLabel) {
  const text = String(roundLabel || '');
  const upper = text.toUpperCase();
  if (/\bR128\b/.test(upper)) return 64;
  if (/\bR64\b/.test(upper)) return 32;
  if (/\bR32\b/.test(upper)) return 16;
  if (/\bR16\b/.test(upper)) return 8;
  if (/\bQF\b/.test(upper) || /八强|四分之一/.test(text)) return 4;
  if (/\bSF\b/.test(upper) || /半决赛/.test(text)) return 2;
  if ((/\bF\b/.test(upper) || /决赛/.test(text)) && !/半决赛|四分之一/.test(text)) return 1;
  return 0;
}

export function isSplitSegmentView(matches, roundLabel, extraLabels = []) {
  const labels = [roundLabel, ...(extraLabels || [])].map((x) => String(x || '')).join(' ');
  if (isSplitSegmentLabel(labels)) return true;
  const expected = fullRoundMatchCount(labels) || fullRoundMatchCount(roundLabel);
  const n = (matches || []).length;
  return expected > 0 && n > 0 && n < expected && n <= Math.ceil(expected / 2);
}

export function groupDrawTree(matches, roundLabel, opts = {}) {
  const list = sortByDraw(matches);
  if (!list.length) return [];
  const n = list.length;
  const next = nextRoundLabel(roundLabel);
  const splitSegment = !!opts.splitSegment || isSplitSegmentView(list, roundLabel, opts.labels);
  const pairSize = n >= 2 ? 2 : 1;
  const quarters = [];
  const qTotal = Math.ceil(n / pairSize);
  for (let i = 0; i < n; i += pairSize) {
    const pair = list.slice(i, i + pairSize);
    const qIndex = Math.floor(i / pairSize);
    let title = `1/4区 ${qIndex + 1}`;
    if (!splitSegment && qTotal <= 2) title = qIndex === 0 ? '上半区' : '下半区';
    if (n <= 2) title = roundLabel || '本轮';
    quarters.push({
      id: `q-${qIndex}`,
      title,
      nextHint: pair.length > 1 ? `胜者会师${next}` : '',
      nextLabel: pair.length > 1 ? next : '',
      matches: pair,
    });
  }
  if (quarters.length <= 2 || splitSegment) {
    return [{ id: 'all', title: roundLabel || '本轮签表', quarters }];
  }
  const mid = Math.ceil(quarters.length / 2);
  return [
    { id: 'up', title: '上半区', quarters: quarters.slice(0, mid) },
    { id: 'dn', title: '下半区', quarters: quarters.slice(mid) },
  ];
}
