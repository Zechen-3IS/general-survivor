const api = require('../../services/api/index');
const { getUser } = require('../../utils/auth');

function formatBoardRow(row) {
  const timeline = (row.timeline || []).map((cell) => {
    const result = cell.result || null;
    const pick = cell.pick || null;
    const outcome = result ? result.outcome : '';
    const name = (pick && (pick.playerName || pick.playerId)) || (result && result.playerName) || '';
    let mark = '';
    let markClass = '';
    if (outcome === 'survived') {
      mark = '幸存';
      markClass = 'pick--ok';
    } else if (outcome === 'eliminated') {
      mark = '出局';
      markClass = 'pick--out';
    } else if (!pick && !result) {
      mark = '—';
      markClass = 'pick--empty';
    } else {
      mark = '未结算';
      markClass = 'pick--muted';
    }
    const dayLabel = cell.dayLabel || (cell.isQualifying ? `资格赛${cell.dayIndex}` : `D${cell.dayIndex}`);
    return {
      dayIndex: cell.dayIndex,
      dayLabel,
      isQualifying: !!cell.isQualifying,
      roundLabel: cell.roundLabel || '',
      localDate: cell.localDate || '',
      playerName: name || (mark === '—' ? '未选' : '—'),
      mark,
      markClass,
      hasPick: !!name,
      outcome
    };
  });

  const pickTrail = timeline.filter((c) => c.outcome || c.hasPick);

  let outDay = null;
  let outLabel = '';
  let summary = '';
  const drawTag = row.draw === 'qual' ? '资格赛报名' : '';
  if (row.status === 'eliminated') {
    const out = pickTrail.find((c) => c.outcome === 'eliminated');
    outDay = out ? out.dayIndex : row.dayIndex;
    outLabel = out ? out.dayLabel : row.dayLabel || (outDay ? `D${outDay}` : '');
    summary = outLabel ? `${outLabel} 出局` : '已出局';
  } else if (row.status === 'alive') {
    const last = pickTrail.length ? pickTrail[pickTrail.length - 1] : null;
    summary = last ? `坚持到 ${last.dayLabel}` : '仍在赛';
  } else {
    summary = row.status || '';
  }
  if (drawTag) {
    summary = summary ? `${drawTag} · ${summary}` : drawTag;
  }

  return {
    ...row,
    isMe: !!row.isMe,
    statusText: row.status === 'alive' ? '完赛/在赛' : '已出局',
    summary,
    outDay,
    pickTrail,
    expanded: false,
    pickCount: pickTrail.length,
    trailText: pickTrail
      .map((c) => `${c.dayLabel} ${c.playerName}${c.outcome === 'eliminated' ? '✗' : c.outcome === 'survived' ? '✓' : ''}`)
      .join(' → ')
  };
}

function buildMatchDayTabs(matches) {
  const map = new Map();
  (matches || []).forEach((m) => {
    const d = Number(m.dayIndex) || 0;
    if (!d) return;
    if (!map.has(d)) {
      map.set(d, {
        dayIndex: d,
        label: m.dayLabel || (m.isQualifying ? `资格赛${d}` : `D${d}`),
        roundHint: m.roundHint || '',
        isQualifying: !!m.isQualifying,
        count: 0
      });
    }
    const row = map.get(d);
    row.count += 1;
    if (!row.roundHint && m.roundHint) row.roundHint = m.roundHint;
    if (m.dayLabel) row.label = m.dayLabel;
    if (m.isQualifying) row.isQualifying = true;
  });
  return Array.from(map.values()).sort((a, b) => a.dayIndex - b.dayIndex);
}

function filterMatchesByDay(matches, dayIndex) {
  const list = matches || [];
  if (dayIndex == null || dayIndex === '' || dayIndex === 'all') return list;
  const d = Number(dayIndex);
  return list.filter((m) => Number(m.dayIndex) === d);
}

function isQualifyingMatch(m) {
  if (!m) return false;
  if (m.isQualifying === true) return true;
  if (m.isQualifying === false) return false;
  const hint = String(m.roundHint || '');
  if (hint.indexOf('资格赛') === 0) return true;
  const id = String(m.id || '');
  return id.indexOf('-QS-') >= 0 || id.indexOf('-PS-') >= 0;
}

function filterMatchesByPhase(matches, phase) {
  const list = matches || [];
  if (phase === 'qual') return list.filter(isQualifyingMatch);
  if (phase === 'main') return list.filter((m) => !isQualifyingMatch(m));
  return list;
}

function resolveMatchPhase(matches, preferred) {
  const list = matches || [];
  const hasQual = list.some(isQualifyingMatch);
  const hasMain = list.some((m) => !isQualifyingMatch(m));
  if (preferred === 'qual' && hasQual) return 'qual';
  if (preferred === 'main' && hasMain) return 'main';
  // 默认正赛；无正赛才落资格赛
  if (hasMain) return 'main';
  if (hasQual) return 'qual';
  return 'main';
}

/** 把原始对阵收成与签表相同的节点结构（含比分/胜负高亮）。 */
function toMatchNodes(matches, orderIds) {
  const list = (matches || []).map((m, idx) => {
    const winner = m.winner || '';
    return {
      id: m.id,
      dayIndex: m.dayIndex,
      playerA: m.playerA || '',
      playerB: m.playerB || '',
      winner,
      aWin: !!(winner && winner === m.playerA),
      bWin: !!(winner && winner === m.playerB),
      scoreText: (m.scoreText || '').trim(),
      bracketSlot: idx + 1,
      feederLabel: '',
      pairHint: m.roundHint || '',
      branchStart: false,
      compId: drawCompId(m.id)
    };
  });
  if (orderIds && orderIds.length) {
    const rank = new Map(orderIds.map((id, i) => [id, i]));
    list.sort((a, b) => {
      const ia = rank.has(a.id) ? rank.get(a.id) : 1e9;
      const ib = rank.has(b.id) ? rank.get(b.id) : 1e9;
      if (ia !== ib) return ia - ib;
      return String(a.id).localeCompare(String(b.id));
    });
  } else {
    list.sort((a, b) => {
      if (a.compId && b.compId && a.compId !== b.compId) return a.compId - b.compId;
      return String(a.id).localeCompare(String(b.id));
    });
  }
  list.forEach((m, idx) => {
    m.bracketSlot = idx + 1;
  });
  return list;
}

/** 从完整签表轮次抽出全局签位顺序，供单日列表对齐。 */
function bracketOrderIds(rounds) {
  const ids = [];
  (rounds || []).forEach((r) => {
    (r.matches || []).forEach((m) => {
      if (m && m.id) ids.push(m.id);
    });
  });
  return ids;
}

const ROUND_RANK = {
  资格赛第一轮: 0,
  资格赛第二轮: 0.5,
  资格赛第三轮: 0.7,
  资格赛第四轮: 0.8,
  Q1: 0,
  Q2: 0.5,
  Q3: 0.7,
  Q4: 0.8,
  第一轮: 1,
  第二轮: 2,
  第三轮: 3,
  第四轮: 4,
  十六强: 5,
  八强: 6,
  半决赛: 7,
  决赛: 8,
  冠军: 9,
  R128: 1,
  R64: 2,
  R32: 3,
  R16: 4,
  QF: 5,
  SF: 6,
  F: 7
};

function roundRank(label) {
  const key = String(label || '').trim();
  if (ROUND_RANK[key] != null) return ROUND_RANK[key];
  const upper = key.toUpperCase();
  if (ROUND_RANK[upper] != null) return ROUND_RANK[upper];
  return 50;
}

function drawCompId(matchId) {
  const s = String(matchId || '');
  const qiu = /-qiu-.+-(Q\d+|R\d+|QF|SF|F)-(\d+)$/.exec(s);
  if (qiu) return Number(qiu[2]) || 0;
  return 0;
}

function findFeeder(prevMatches, playerName) {
  const name = String(playerName || '').trim();
  if (!name) return null;
  // 优先：上一轮胜者晋级
  let hit = prevMatches.find((m) => m.winner && m.winner === name);
  if (hit) return hit;
  // 次选：轮空/未标胜者时按出场
  hit = prevMatches.find((m) => m.playerA === name || m.playerB === name);
  return hit || null;
}

/**
 * 按签表二叉树重建轮次顺序：
 * 从决赛往前，用「本场两人 = 上一轮两场胜者」对齐相邻轮次。
 * 翻轮时同一半区/同一枝的场次保持相对位置。
 */
function buildBracketRounds(matches) {
  const map = new Map();
  (matches || []).forEach((m) => {
    const label = m.roundHint || `D${m.dayIndex}` || '轮次';
    if (!map.has(label)) {
      map.set(label, {
        key: label,
        label,
        rank: roundRank(label),
        dayIndex: Number(m.dayIndex) || 0,
        matches: []
      });
    }
    const col = map.get(label);
    const winner = m.winner || '';
    col.matches.push({
      id: m.id,
      dayIndex: m.dayIndex,
      playerA: m.playerA || '',
      playerB: m.playerB || '',
      winner,
      aWin: !!(winner && winner === m.playerA),
      bWin: !!(winner && winner === m.playerB),
      scoreText: m.scoreText || '',
      compId: drawCompId(m.id),
      feederIds: [],
      feederLabel: '',
      advancesToSlot: 0
    });
    if (!col.dayIndex && m.dayIndex) col.dayIndex = Number(m.dayIndex);
  });

  const rounds = Array.from(map.values()).sort((a, b) => {
    if (a.rank !== b.rank) return a.rank - b.rank;
    return a.dayIndex - b.dayIndex;
  });

  if (!rounds.length) return rounds;

  // 各轮先按签位 id 稳定排序，作为尚无晋级信息时的兜底
  rounds.forEach((r) => {
    r.matches.sort((a, b) => {
      if (a.compId && b.compId && a.compId !== b.compId) return a.compId - b.compId;
      if (a.dayIndex !== b.dayIndex) return a.dayIndex - b.dayIndex;
      return String(a.id).localeCompare(String(b.id));
    });
  });

  // 从决赛往首轮回推：后一轮的站位顺序决定前一轮的展开顺序
  for (let i = rounds.length - 1; i >= 1; i -= 1) {
    const curr = rounds[i].matches;
    const prev = rounds[i - 1];
    const used = new Set();
    const ordered = [];

    curr.forEach((m, slotIdx) => {
      const fA = findFeeder(prev.matches, m.playerA);
      const fB = findFeeder(prev.matches, m.playerB);
      const feeders = [];
      [fA, fB].forEach((f) => {
        if (!f || used.has(f.id)) return;
        f.advancesToSlot = slotIdx + 1;
        ordered.push(f);
        used.add(f.id);
        feeders.push(f);
      });
      m.feederIds = feeders.map((f) => f.id);
      m.feederLabel = feeders.length
        ? `← ${feeders.map((f) => f.winner || f.playerA).filter(Boolean).join(' / ')}`
        : '';
    });

    prev.matches.forEach((m) => {
      if (!used.has(m.id)) ordered.push(m);
    });
    prev.matches = ordered;
  }

  // 统一上下半：靠前签位的晋级者放 A 侧
  for (let i = 1; i < rounds.length; i += 1) {
    const prevIndex = new Map(rounds[i - 1].matches.map((m, idx) => [m.id, idx]));
    rounds[i].matches.forEach((m) => {
      if (!m.feederIds || m.feederIds.length < 2) return;
      const ia = prevIndex.get(m.feederIds[0]);
      const ib = prevIndex.get(m.feederIds[1]);
      if (ia == null || ib == null || ia <= ib) return;
      // feederIds 与 A/B 应对齐：若顺序反了则对调
      const tmpP = m.playerA;
      m.playerA = m.playerB;
      m.playerB = tmpP;
      const tmpW = m.aWin;
      m.aWin = m.bWin;
      m.bWin = tmpW;
      m.feederIds = [m.feederIds[1], m.feederIds[0]];
      const feeders = m.feederIds
        .map((id) => rounds[i - 1].matches.find((x) => x.id === id))
        .filter(Boolean);
      m.feederLabel = feeders.length
        ? `← ${feeders.map((f) => f.winner || f.playerA).filter(Boolean).join(' / ')}`
        : m.feederLabel;
    });
  }

  rounds.forEach((r, ri) => {
    r.count = r.matches.length;
    r.matches.forEach((m, idx) => {
      m.bracketSlot = idx + 1;
      const prevAdv = idx > 0 ? r.matches[idx - 1].advancesToSlot : 0;
      m.branchStart = !!(m.advancesToSlot && prevAdv && m.advancesToSlot !== prevAdv);
      if (ri < rounds.length - 1 && m.advancesToSlot) {
        m.pairHint = `→ ${rounds[ri + 1].label} 签位 ${m.advancesToSlot}`;
      } else {
        m.pairHint = '';
      }
    });
  });

  return rounds;
}

function bracketViewState(rounds, roundIndex) {
  const list = rounds || [];
  if (!list.length) {
    return {
      bracketRounds: [],
      bracketRoundIndex: 0,
      bracketRound: null,
      bracketPrevLabel: '',
      bracketNextLabel: '',
      canBracketPrev: false,
      canBracketNext: false
    };
  }
  let idx = Number(roundIndex) || 0;
  if (idx < 0) idx = 0;
  if (idx >= list.length) idx = list.length - 1;
  const cur = list[idx];
  return {
    bracketRounds: list,
    bracketRoundIndex: idx,
    bracketRound: cur,
    bracketPrevLabel: idx > 0 ? list[idx - 1].label : '',
    bracketNextLabel: idx < list.length - 1 ? list[idx + 1].label : '',
    canBracketPrev: idx > 0,
    canBracketNext: idx < list.length - 1
  };
}

Page({
  data: {
    loading: true,
    error: '',
    syncError: '',
    note: '',
    tournament: {},
    board: [],
    entryTotal: 0,
    matches: [],
    hasQualifying: false,
    matchPhase: 'main',
    matchDayTabs: [],
    matchDayFilter: 'all',
    matchDayFilterLabel: '全部',
    filteredMatches: [],
    dayMatchNodes: [],
    displayMatches: [],
    showDayBracket: false,
    showMatches: false,
    tournamentId: '',
    meUserId: 0,
    meNickname: '',
    meRow: null,
    // 签表（全部）
    bracketRounds: [],
    bracketRoundIndex: 0,
    bracketRound: null,
    bracketPrevLabel: '',
    bracketNextLabel: '',
    canBracketPrev: false,
    canBracketNext: false
  },
  onLoad(query) {
    const id = (query && query.id) || '';
    const sync = query && (query.sync === '1' || query.sync === 'true');
    this.setData({ tournamentId: id });
    this.load(id, { sync: !!sync });
  },
  _applyMatchFilter(matches, phase, dayFilter, roundIndex) {
    const resolvedPhase = resolveMatchPhase(matches, phase);
    const phaseMatches = filterMatchesByPhase(matches, resolvedPhase);
    const tabs = buildMatchDayTabs(phaseMatches);
    const rounds = buildBracketRounds(phaseMatches);
    let filter = dayFilter;
    if (filter == null || filter === '') filter = 'all';
    if (filter !== 'all' && tabs.length && !tabs.some((t) => t.dayIndex === Number(filter))) {
      filter = 'all';
    }
    const orderIds = bracketOrderIds(rounds);
    const filtered = filterMatchesByDay(phaseMatches, filter);
    const dayNodes = filter === 'all' ? [] : toMatchNodes(filtered, orderIds);
    const bracket = bracketViewState(
      rounds,
      filter === 'all' ? (roundIndex != null ? roundIndex : 0) : 0
    );
    const displayMatches =
      filter === 'all' ? (bracket.bracketRound && bracket.bracketRound.matches) || [] : dayNodes;
    const filterTab = tabs.find((t) => t.dayIndex === Number(filter));
    return {
      hasQualifying: (matches || []).some(isQualifyingMatch),
      matchPhase: resolvedPhase,
      matchDayTabs: tabs,
      matchDayFilter: filter,
      matchDayFilterLabel:
        filter === 'all' ? '全部' : (filterTab && filterTab.label) || `D${filter}`,
      filteredMatches: filtered,
      dayMatchNodes: dayNodes,
      showDayBracket: filter !== 'all',
      displayMatches,
      ...bracket
    };
  },
  load(id, opts) {
    if (!id) {
      this.setData({ loading: false, error: '缺少赛事 ID' });
      return;
    }
    this.setData({ loading: true, error: '' });
    const sync = !!(opts && opts.sync);
    if (sync) {
      wx.showLoading({ title: '同步签表中', mask: true });
    }
    api
      .getTournamentBoard(id, sync)
      .then((res) => {
        const d = (res && res.data) || {};
        const session = getUser() || {};
        const meUserId = Number(session.id || 0);
        const meNickname = session.nickname || '';
        let board = (d.board || []).map((row) =>
          formatBoardRow({
            ...row,
            isMe: !!(meUserId && Number(row.userId) === meUserId)
          })
        );
        const meRow = board.find((r) => r.isMe) || null;
        const matches = d.matches || [];
        const matchState = this._applyMatchFilter(
          matches,
          this.data.matchPhase || 'main',
          this.data.matchDayFilter || 'all',
          0
        );
        const entryTotal = Number(d.entryTotal) || board.length;
        this.setData({
          loading: false,
          tournament: d.tournament || {},
          board,
          meUserId,
          meNickname,
          meRow,
          entryTotal,
          matches,
          ...matchState,
          note: d.note || '',
          syncError: d.syncError || '',
          needsSync: !!d.needsSync
        });
        if (d.tournament && d.tournament.name) {
          const title = meNickname
            ? `${d.tournament.name} · ${meNickname}`
            : `${d.tournament.name} · 选人结果`;
          wx.setNavigationBarTitle({ title });
        }
      })
      .catch((err) => {
        this.setData({
          loading: false,
          error: (err && err.message) || '加载失败'
        });
      })
      .finally(() => {
        if (sync) wx.hideLoading();
      });
  },
  onToggleMatches() {
    this.setData({ showMatches: !this.data.showMatches });
  },
  onFilterMatchPhase(e) {
    const phase = e.currentTarget.dataset.phase;
    if (phase !== 'qual' && phase !== 'main') return;
    if (phase === this.data.matchPhase) return;
    const patch = this._applyMatchFilter(this.data.matches, phase, 'all', 0);
    this.setData(patch);
  },
  onFilterMatchDay(e) {
    const day = e.currentTarget.dataset.day;
    const filter = day === 'all' ? 'all' : Number(day);
    const patch = this._applyMatchFilter(this.data.matches, this.data.matchPhase, filter, 0);
    this.setData(patch);
  },
  onBracketPrev() {
    if (!this.data.canBracketPrev) return;
    const next = bracketViewState(this.data.bracketRounds, this.data.bracketRoundIndex - 1);
    this.setData({
      ...next,
      displayMatches: (next.bracketRound && next.bracketRound.matches) || []
    });
  },
  onBracketNext() {
    if (!this.data.canBracketNext) return;
    const next = bracketViewState(this.data.bracketRounds, this.data.bracketRoundIndex + 1);
    this.setData({
      ...next,
      displayMatches: (next.bracketRound && next.bracketRound.matches) || []
    });
  },
  onResync() {
    this.load(this.data.tournamentId, { sync: true });
  },
  onTogglePlayerPicks(e) {
    const entryId = e.currentTarget.dataset.entryId;
    if (!entryId) return;
    const board = (this.data.board || []).map((row) => {
      if (row.entryId !== entryId) return row;
      return { ...row, expanded: !row.expanded };
    });
    this.setData({ board });
  }
});
