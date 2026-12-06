const api = require('../../services/api/index');
const { findPlayer, validatePick } = require('../../utils/pick');
const { getUser } = require('../../utils/auth');
const { resolvePlayerPhoto, playerPlaceholderUrl } = require('../../utils/photo');
const { groupDrawTree } = require('../../utils/drawTree');

const ENTRY_KEY = 'survivor_active_entry_id';

function formatTime(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  const p = (n) => (n < 10 ? `0${n}` : `${n}`);
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

const POLL_MS = 20000;
const STATUS_TEXT = {
  scheduled: '未开赛',
  in_progress: '比赛中',
  finished: '完赛'
};

function formatSync(ts) {
  if (!ts) return '';
  const age = Date.now() - ts;
  if (age < 45000) return '刚刚同步';
  return `同步于 ${formatTime(ts)}`;
}

function decorateMatch(m, consumedSet, pickable) {
  const consumed = consumedSet || new Set();
  const players = (m.players || []).map((p) => ({
    ...p,
    photo: resolvePlayerPhoto(p),
    consumed: consumed.has(p.id),
    isWinner: !!(m.winnerPlayerId && p.id === m.winnerPlayerId),
    isLoser: !!(m.winnerPlayerId && p.id !== m.winnerPlayerId)
  }));
  while (players.length < 2) {
    players.push({
      id: `pending-${players.length}`,
      name: '待定',
      rank: 0,
      photo: playerPlaceholderUrl(),
      consumed: false,
      isWinner: false,
      isLoser: false
    });
  }
  return {
    ...m,
    players,
    pickable: pickable !== false,
    statusText: m.statusText || STATUS_TEXT[m.status] || '',
    statusClass: `live-status--${m.status || 'scheduled'}`,
    timeLine: [m.court, m.startAtText || m.startHint].filter(Boolean).join(' · ')
  };
}

function drawPatch(source, roundLabel) {
  const list = source || [];
  return {
    drawHalves: groupDrawTree(list, roundLabel || ''),
    showDraw: list.length > 0
  };
}

function summarizeLive(live) {
  live = live || {};
  const parts = [];
  if (live.roundLabel) parts.push(live.roundLabel);
  if (live.inProgress) parts.push(`${live.inProgress} 场进行中`);
  else if (live.scheduled) parts.push(`${live.scheduled} 场未开赛`);
  const sync = formatSync(live.lastSyncedAt);
  if (sync) parts.push(sync);
  return {
    enabled: !!live.enabled,
    pollIntervalMs: live.pollIntervalMs || POLL_MS,
    lastSyncedAt: live.lastSyncedAt || 0,
    lastSyncedText: sync,
    inProgress: live.inProgress || 0,
    scheduled: live.scheduled || 0,
    finished: live.finished || 0,
    roundLabel: live.roundLabel || '',
    dayLabel: live.dayLabel || '',
    sameAsPickDay: live.sameAsPickDay !== false,
    summary: parts.join(' · ')
  };
}

function formatTimeline(timeline) {
  return (timeline || [])
    .filter((cell) => cell.pick || cell.result)
    .map((cell) => {
      const result = cell.result || null;
      const pick = cell.pick || null;
      const outcome = result ? result.outcome : '';
      const name =
        (pick && (pick.playerName || pick.playerId)) ||
        (result && result.playerName) ||
        '';
      let mark = '—';
      let markClass = 'pick--empty';
      if (outcome === 'survived' || outcome === 'revived') {
        mark = outcome === 'revived' ? '复活' : '幸存';
        markClass = 'pick--ok';
      } else if (outcome === 'eliminated') {
        mark = '出局';
        markClass = 'pick--out';
      } else if (name) {
        mark = '未结算';
        markClass = 'pick--muted';
      }
      return {
        dayIndex: cell.dayIndex,
        dayLabel: cell.dayLabel || `D${cell.dayIndex}`,
        roundLabel: cell.roundLabel || '',
        playerName: name || '未选',
        mark,
        markClass,
        message: (result && result.message) || ''
      };
    });
}

Page({
  data: {
    isMock: true,
    nickname: '',
    mode: 'live', // live | history
    readOnly: false,
    entry: {},
    entryOptions: [],
    matchDay: {},
    matches: [],
    consumedPlayers: [],
    consumedPlayerIds: [],
    pickTrail: [],
    selectMode: 'main',
    mainMatchId: '',
    mainPlayerId: '',
    altMatchId: '',
    altPlayerId: '',
    mainLabel: '',
    altLabel: '',
    useAltOnOpponentChange: false,
    submittedAtText: '',
    pendingHint: '',
    locked: false,
    submitting: false,
    locking: false,
    syncNote: '',
    emptyHint: '',
    liveInfo: {},
    liveBoardMatches: [],
    showLiveBoard: false,
    drawHalves: [],
    showDraw: false,
    playerPlaceholder: playerPlaceholderUrl()
  },

  onLoad(query) {
    const id = (query && query.entryId) || '';
    if (id) {
      wx.setStorageSync(ENTRY_KEY, id);
    }
  },

  onShow() {
    const u = getUser() || {};
    this.setData({ nickname: u.nickname || '' });
    this.load();
  },

  onHide() {
    this.stopLiveTimer();
  },

  onUnload() {
    this.stopLiveTimer();
  },

  stopLiveTimer() {
    if (this._liveTimer) {
      clearInterval(this._liveTimer);
      this._liveTimer = null;
    }
  },

  startLiveTimer(intervalMs) {
    const ms = Math.max(15000, Number(intervalMs) || 20000);
    this.stopLiveTimer();
    this._liveTimer = setInterval(() => this.tickLive(), ms);
  },

  tickLive() {
    if (this._liveBusy) return;
    if (this.data.mode === 'live') {
      this.refreshLiveQuiet();
      return;
    }
    const tid = this.data.entry && this.data.entry.tournamentId;
    if (tid) this.attachTournamentLive(tid, true);
  },

  buildPendingHint(mainLabel, submittedAtText, locked) {
    if (locked) {
      return '已锁选：对应比赛已开赛，不可再改。';
    }
    if (!submittedAtText || !mainLabel) return '';
    return `已提交主选「${mainLabel}」。若今日该选择带来幸存，才会进入消耗池；现在提交不会改消耗池。`;
  },

  attachTournamentLive(tournamentId, quiet) {
    if (!tournamentId) return Promise.resolve();
    this._liveBusy = true;
    return api
      .getTournamentLive(tournamentId)
      .then((res) => {
        const d = res.data || {};
        const liveBoardMatches = (d.matches || []).map((m) => decorateMatch(m, new Set(), false));
        const liveInfo = summarizeLive({
          enabled: !!d.live,
          pollIntervalMs: d.pollIntervalMs || POLL_MS,
          lastSyncedAt: d.lastSyncedAt,
          inProgress: d.inProgress,
          scheduled: d.scheduled,
          finished: d.finished,
          roundLabel: (d.currentDay && d.currentDay.roundLabel) || '',
          dayLabel: (d.currentDay && d.currentDay.dayLabel) || ''
        });
        this.setData({
          liveInfo,
          liveBoardMatches,
          showLiveBoard: liveBoardMatches.length > 0,
          ...drawPatch(
            liveBoardMatches,
            liveInfo.roundLabel || (this.data.matchDay && this.data.matchDay.roundLabel) || ''
          )
        });
        if (!quiet) this.startLiveTimer(liveInfo.pollIntervalMs);
      })
      .catch(() => {
        if (!quiet) {
          this.setData({
            showLiveBoard: false,
            liveBoardMatches: [],
            drawHalves: [],
            showDraw: false
          });
        }
      })
      .then(() => {
        this._liveBusy = false;
      });
  },

  loadHistory(entryId) {
    return api.getPickHistory(entryId || undefined).then((res) => {
      const d = res.data || {};
      const currentIds = d.currentEntryIds || [];
      const preferred = d.preferredEntryId || '';
      if (
        !this._userPickedEntry &&
        currentIds.length &&
        entryId &&
        currentIds.indexOf(entryId) < 0 &&
        preferred &&
        preferred !== entryId
      ) {
        wx.setStorageSync(ENTRY_KEY, preferred);
        return this.loadHistory(preferred);
      }
      const entry = d.entry || {};
      if (entry.id) wx.setStorageSync(ENTRY_KEY, entry.id);
      const viewer = d.viewer || {};
      this.setData({
        mode: 'history',
        readOnly: true,
        isMock: api.isMock() || res.source === 'mock-fallback',
        nickname: viewer.nickname || this.data.nickname,
        entry,
        entryOptions: d.entryOptions || (entry.id ? [entry] : []),
        pickTrail: formatTimeline(d.timeline),
        consumedPlayers: (d.consumedPlayers || []).map((p) => ({
          ...p,
          photo: resolvePlayerPhoto(p)
        })),
        matches: [],
        matchDay: {},
        locked: true,
        emptyHint: entry.id ? '' : '当前账号暂无对局，可到赛历查看赛事'
      });
    });
  },

  loadLive(entryId) {
    return api.getMatchDay(entryId || undefined).then((res) => {
      const {
        entry,
        entryOptions,
        matchDay,
        consumedPlayerIds,
        consumedPlayers,
        currentPick,
        live
      } = res.data;
      if (entry && entry.id) {
        wx.setStorageSync(ENTRY_KEY, entry.id);
      }
      const consumed = new Set(consumedPlayerIds || []);
      const liveRaw = live || {};
      const matches = (matchDay.matches || []).map((m) => decorateMatch(m, consumed, true));
      const liveBoardMatches = (liveRaw.matches || []).map((m) => decorateMatch(m, consumed, false));
      const liveInfo = summarizeLive(liveRaw);

      const locked = !!(currentPick && currentPick.locked);
      let syncNote = this.data.syncNote || '';
      const finished = matches.filter((m) => m.status === 'finished');
      if (finished.length && finished[0].scoreText) {
        syncNote = syncNote || `场次已完赛 ${finished[0].scoreText}`;
      }

      const treeSource = liveBoardMatches.length ? liveBoardMatches : matches;
      const next = {
        mode: 'live',
        readOnly: false,
        isMock: api.isMock() || res.source === 'mock-fallback',
        entry: entry || {},
        entryOptions: entryOptions || (entry ? [entry] : []),
        matchDay: matchDay || {},
        matches,
        liveInfo,
        liveBoardMatches,
        showLiveBoard: liveBoardMatches.length > 0,
        pickTrail: [],
        consumedPlayers: (consumedPlayers && consumedPlayers.length
          ? consumedPlayers
          : (consumedPlayerIds || []).map((id) => ({ id, name: id }))
        ).map((p) => ({
          ...p,
          photo: resolvePlayerPhoto(p)
        })),
        consumedPlayerIds: consumedPlayerIds || [],
        locked,
        submitting: false,
        syncNote,
        emptyHint: '',
        ...drawPatch(treeSource, liveInfo.roundLabel || (matchDay && matchDay.roundLabel) || '')
      };

      if (currentPick && currentPick.main) {
        const labels = this.labelsFromPick(matches, currentPick);
        Object.assign(next, labels, {
          pendingHint: this.buildPendingHint(labels.mainLabel, labels.submittedAtText, locked)
        });
      } else {
        Object.assign(next, {
          mainMatchId: '',
          mainPlayerId: '',
          altMatchId: '',
          altPlayerId: '',
          mainLabel: '',
          altLabel: '',
          useAltOnOpponentChange: false,
          submittedAtText: '',
          pendingHint: ''
        });
      }

      this.setData(next);
      this.startLiveTimer(liveInfo.pollIntervalMs);
    });
  },

  refreshLiveQuiet() {
    const entryId = (this.data.entry && this.data.entry.id) || '';
    this._liveBusy = true;
    return api
      .getMatchDay(entryId || undefined)
      .then((res) => {
        const d = res.data || {};
        const consumed = new Set(d.consumedPlayerIds || []);
        const matchDay = d.matchDay || this.data.matchDay;
        const liveRaw = d.live || {};
        const matches = (matchDay.matches || []).map((m) => decorateMatch(m, consumed, true));
        const liveBoardMatches = (liveRaw.matches || []).map((m) => decorateMatch(m, consumed, false));
        const liveInfo = summarizeLive(liveRaw);
        const locked = !!(d.currentPick && d.currentPick.locked);
        const treeSource = liveBoardMatches.length ? liveBoardMatches : matches;
        const patch = {
          matchDay,
          matches,
          liveInfo,
          liveBoardMatches,
          showLiveBoard: liveBoardMatches.length > 0,
          locked,
          consumedPlayerIds: d.consumedPlayerIds || this.data.consumedPlayerIds,
          ...drawPatch(treeSource, liveInfo.roundLabel || (matchDay && matchDay.roundLabel) || '')
        };
        if (locked && this.data.mainLabel) {
          patch.pendingHint = this.buildPendingHint(
            this.data.mainLabel,
            this.data.submittedAtText,
            locked
          );
        }
        this.setData(patch);
      })
      .catch(() => {})
      .then(() => {
        this._liveBusy = false;
      });
  },

  load() {
    const entryId = wx.getStorageSync(ENTRY_KEY) || '';
    this.loadHistory(entryId || undefined)
      .then(() => {
        if (this.data.entry && this.data.entry.status === 'alive') {
          return this.loadLive(this.data.entry.id);
        }
        const tid = this.data.entry && this.data.entry.tournamentId;
        if (tid) return this.attachTournamentLive(tid);
      })
      .catch((err) => {
        this.setData({
          mode: 'history',
          readOnly: true,
          entry: {},
          entryOptions: [],
          pickTrail: [],
          emptyHint: (err && err.message) || '当前账号暂无对局，可到赛历查看赛事'
        });
      });
  },

  onSwitchEntry(e) {
    const id = e.currentTarget.dataset.id;
    if (!id || (this.data.entry && this.data.entry.id === id)) return;
    this._userPickedEntry = true;
    wx.setStorageSync(ENTRY_KEY, id);
    this.load();
  },

  goCalendar() {
    wx.switchTab({ url: '/pages/calendar/calendar' });
  },

  goBoard() {
    const id = this.data.entry && this.data.entry.tournamentId;
    if (!id) {
      wx.showToast({ title: '暂无签表', icon: 'none' });
      return;
    }
    wx.navigateTo({
      url: `/pages/tournament-board/tournament-board?id=${encodeURIComponent(id)}`
    });
  },

  labelsFromPick(matches, pick) {
    const mainHit = pick.main ? findPlayer(matches, pick.main.playerId) : null;
    const altHit = pick.alt ? findPlayer(matches, pick.alt.playerId) : null;
    return {
      mainMatchId: (pick.main && pick.main.matchId) || '',
      mainPlayerId: (pick.main && pick.main.playerId) || '',
      altMatchId: (pick.alt && pick.alt.matchId) || '',
      altPlayerId: (pick.alt && pick.alt.playerId) || '',
      mainLabel: mainHit ? mainHit.player.name : (pick.mainLabel || ''),
      altLabel: altHit ? altHit.player.name : (pick.altLabel || ''),
      useAltOnOpponentChange: !!pick.useAltOnOpponentChange,
      submittedAtText: formatTime(pick.submittedAt)
    };
  },

  refreshLabels() {
    const { matches, mainPlayerId, altPlayerId } = this.data;
    const mainHit = mainPlayerId ? findPlayer(matches, mainPlayerId) : null;
    const altHit = altPlayerId ? findPlayer(matches, altPlayerId) : null;
    this.setData({
      mainLabel: mainHit ? mainHit.player.name : '',
      altLabel: altHit ? altHit.player.name : ''
    });
  },

  setMode(e) {
    if (this.data.locked || this.data.readOnly) {
      wx.showToast({ title: '已锁选，不可改', icon: 'none' });
      return;
    }
    const mode = e.currentTarget.dataset.mode;
    if (mode === 'main' || mode === 'alt') {
      this.setData({ selectMode: mode });
    }
  },

  onTapPlayer(e) {
    const pickable = e.currentTarget.dataset.pickable;
    if (pickable === false || pickable === 'false') return;
    if (this.data.readOnly || this.data.locked) {
      wx.showToast({ title: this.data.readOnly ? '历史记录只读' : '已锁选', icon: 'none' });
      return;
    }
    const { matchId, playerId, consumed } = e.currentTarget.dataset;
    if (consumed === true || consumed === 'true') {
      wx.showToast({ title: '该球员已在消耗池', icon: 'none' });
      return;
    }
    const patch = {};
    if (this.data.selectMode === 'main') {
      if (playerId === this.data.altPlayerId) {
        wx.showToast({ title: '主选备选须不同场', icon: 'none' });
        return;
      }
      patch.mainMatchId = matchId;
      patch.mainPlayerId = playerId;
    } else {
      if (matchId === this.data.mainMatchId) {
        wx.showToast({ title: '备选须选另一场', icon: 'none' });
        return;
      }
      patch.altMatchId = matchId;
      patch.altPlayerId = playerId;
    }
    this.setData(patch, () => this.refreshLabels());
  },

  onToggleAltSwitch(e) {
    this.setData({ useAltOnOpponentChange: !!(e.detail && e.detail.value) });
  },

  onSubmit() {
    if (this.data.readOnly || this.data.locked || this.data.submitting) return;
    const err = validatePick(this.data);
    if (err) {
      wx.showToast({ title: err, icon: 'none' });
      return;
    }
    this.setData({ submitting: true });
    api
      .submitPick({
        entryId: this.data.entry.id,
        main: { matchId: this.data.mainMatchId, playerId: this.data.mainPlayerId },
        alt: this.data.altPlayerId
          ? { matchId: this.data.altMatchId, playerId: this.data.altPlayerId }
          : null,
        useAltOnOpponentChange: this.data.useAltOnOpponentChange
      })
      .then(() => {
        wx.showToast({ title: '已提交', icon: 'success' });
        this.load();
      })
      .catch((e) => {
        this.setData({ submitting: false });
        wx.showToast({ title: (e && e.message) || '提交失败', icon: 'none' });
      });
  },

  onClearAlt() {
    if (this.data.readOnly || this.data.locked) return;
    this.setData(
      { altMatchId: '', altPlayerId: '', useAltOnOpponentChange: false },
      () => this.refreshLabels()
    );
  },

  onClearAll() {
    if (this.data.readOnly || this.data.locked) return;
    this.setData(
      {
        mainMatchId: '',
        mainPlayerId: '',
        altMatchId: '',
        altPlayerId: '',
        mainLabel: '',
        altLabel: '',
        useAltOnOpponentChange: false,
        submittedAtText: '',
        pendingHint: ''
      }
    );
  },

  goRules() {
    wx.navigateTo({ url: '/pages/rules/rules' });
  }
});
