const api = require('../../services/api/index');
const { enrichCards } = require('../../utils/reviveCard');
const { getUser } = require('../../utils/auth');

const ENTRY_KEY = 'survivor_active_entry_id';
const HISTORY_PREVIEW = 3;
const SEASON_YEARS = [2026, 2025];
const SEASON_STORAGE_KEY = 'survivor_calendar_season';

function resolveSeason(raw) {
  const y = Number(raw);
  return SEASON_YEARS.includes(y) ? y : 2026;
}

function sortByEndDateDesc(list) {
  return (list || []).slice().sort((a, b) => {
    const ae = a.endDate || a.startDate || '';
    const be = b.endDate || b.startDate || '';
    return String(be).localeCompare(String(ae));
  });
}

function formatDateText(start, end) {
  const fmt = (s) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
    return m ? `${m[1]}-${m[2]}-${m[3]}` : String(s || '');
  };
  const a = fmt(start);
  const b = fmt(end);
  if (a && b) return `${a} ~ ${b}`;
  return a || b || '';
}

function formatUsd(n) {
  const v = Math.floor(Number(n) || 0);
  return `$${String(v).replace(/\B(?=(\d{3})+(?!\d))/g, ',')}`;
}

function decorateEntry(item) {
  const start = item.startDate || '';
  const end = item.endDate || '';
  const dateText = formatDateText(start, end);
  const seasonYear = Number(item.seasonYear) || (start ? Number(String(start).slice(0, 4)) : 0);
  return {
    ...item,
    seasonYear,
    dateText,
    pointsText: `${item.tournamentPoints || 0} 分`,
    prizeText: formatUsd(item.tournamentPrize)
  };
}

Page({
  data: {
    nickname: '',
    entries: [],
    reviveEntries: [],
    pendingEntries: [],
    historyAtp: [],
    historyWta: [],
    historyShown: [],
    historyHidden: 0,
    historyTour: 'ATP',
    historySeason: 2026,
    seasonYears: SEASON_YEARS,
    hasHistory: false,
    showHistorySection: false,
    showAllHistory: false,
    reviveCards: [],
    wallet: 0,
    walletText: '0',
    reviveCardCount: 0,
    reviving: false
  },
  onShow() {
    const session = getUser() || {};
    const season = resolveSeason(wx.getStorageSync(SEASON_STORAGE_KEY));
    this.setData({ nickname: session.nickname || '', historySeason: season });
    this.load();
  },
  load() {
    api
      .getMinePlaceholder()
      .then((res) => {
        const session = getUser() || {};
        const entries = (res.data.entries || (res.data.entry ? [res.data.entry] : [])).map(
          decorateEntry
        );
        const reviveCards = enrichCards(res.data.reviveCards || []).filter(
          (c) => c.status === 'available'
        );
        const wallet = Math.floor(Number(res.data.wallet) || 0);
        const historySeason = resolveSeason(this.data.historySeason);
        const revive = [];
        const pending = [];
        const allEliminated = []
          .concat(res.data.eliminatedEntries || [])
          .concat(res.data.pendingEliminatedEntries || []);
        const historyAll = [];
        allEliminated.forEach((item) => {
          const row = decorateEntry(item);
          if (item.revive && item.revive.ok) {
            revive.push(row);
            return;
          }
          if (!item.tournamentFinished && item.tournamentStarted !== false) {
            pending.push(row);
            return;
          }
          if (item.tournamentFinished && item.tournamentStarted !== false) {
            historyAll.push(row);
          }
        });
        const history = sortByEndDateDesc(
          historyAll.filter((row) => Number(row.seasonYear) === historySeason)
        );
        const historyAtp = history.filter((x) => String(x.tour || '').toUpperCase() !== 'WTA');
        const historyWta = history.filter((x) => String(x.tour || '').toUpperCase() === 'WTA');
        const pendingSorted = sortByEndDateDesc(
          pending.filter((row) => Number(row.seasonYear) === historySeason)
        );
        const prevTour = this.data.historyTour || 'ATP';
        let historyTour = prevTour;
        if (prevTour === 'WTA' && !historyWta.length && historyAtp.length) {
          historyTour = 'ATP';
        } else if (prevTour === 'ATP' && !historyAtp.length && historyWta.length) {
          historyTour = 'WTA';
        }
        this.setData(
          {
            nickname: res.data.nickname || session.nickname || '',
            entries,
            reviveEntries: revive,
            pendingEntries: pendingSorted,
            historyAtp,
            historyWta,
            historyTour,
            historySeason,
            hasHistory: historyAtp.length + historyWta.length > 0,
            showHistorySection: historyAll.length > 0 || pending.length > 0,
            reviveCards,
            wallet,
            walletText: String(wallet),
            reviveCardCount: res.data.reviveCardCount || reviveCards.length,
            showAllHistory: true
          },
          () => this.applyHistory()
        );
      })
      .catch((err) => {
        this.setData({
          nickname: '未连接',
          entries: [],
          reviveEntries: [],
          historyAtp: [],
          historyWta: [],
          historyShown: [],
          historyHidden: 0,
          hasHistory: false,
          reviveCards: []
        });
        wx.showToast({ title: '请先启动后端', icon: 'none' });
        console.error(err);
      });
  },
  applyHistory() {
    const list =
      this.data.historyTour === 'WTA' ? this.data.historyWta || [] : this.data.historyAtp || [];
    const open = this.data.showAllHistory;
    this.setData({
      historyShown: open ? list : list.slice(0, HISTORY_PREVIEW),
      historyHidden: Math.max(0, list.length - HISTORY_PREVIEW)
    });
  },
  switchHistoryTour(e) {
    const tour = e.currentTarget.dataset.tour;
    if (tour !== 'ATP' && tour !== 'WTA') return;
    if (tour === this.data.historyTour) return;
    this.setData({ historyTour: tour, showAllHistory: false }, () => this.applyHistory());
  },
  switchHistorySeason(e) {
    const season = resolveSeason(e.currentTarget.dataset.season);
    if (season === this.data.historySeason) return;
    try {
      wx.setStorageSync(SEASON_STORAGE_KEY, season);
    } catch (err) {
      console.warn(err);
    }
    this.setData({ historySeason: season, showAllHistory: false }, () => this.load());
  },
  toggleHistory() {
    this.setData({ showAllHistory: !this.data.showAllHistory }, () => this.applyHistory());
  },
  goLivePick(e) {
    const id = e.currentTarget.dataset.id;
    if (id) {
      wx.setStorageSync(ENTRY_KEY, id);
    }
    const q = id ? `?entryId=${encodeURIComponent(id)}` : '';
    wx.navigateTo({ url: `/pages/pick/pick${q}` });
  },
  goHistory(e) {
    const id = e.currentTarget.dataset.id;
    const tournamentId = e.currentTarget.dataset.tournamentId;
    if (tournamentId) {
      const q = id
        ? `tournamentId=${encodeURIComponent(tournamentId)}&entryId=${encodeURIComponent(id)}`
        : `tournamentId=${encodeURIComponent(tournamentId)}`;
      wx.navigateTo({ url: `/pages/my-picks/my-picks?${q}` });
      return;
    }
    if (id) {
      wx.setStorageSync(ENTRY_KEY, id);
    }
    const q = id ? `?entryId=${encodeURIComponent(id)}` : '';
    wx.navigateTo({ url: `/pages/pick/pick${q}` });
  },
  onRevive(e) {
    const id = e.currentTarget.dataset.id;
    if (!id || this.data.reviving) return;
    const entry = (this.data.reviveEntries || []).find((x) => x.id === id);
    const hint =
      entry && entry.revive && entry.revive.autoPick
        ? `系统将代选 ${entry.revive.autoPick.playerName}（R${entry.revive.autoPick.rank}）`
        : '系统将自动代选当日最高排名胜者';
    wx.showModal({
      title: '使用复活卡',
      content: hint,
      success: (r) => {
        if (!r.confirm) return;
        this.setData({ reviving: true });
        api
          .useRevive(id)
          .then((res) => {
            this.setData({ reviving: false });
            wx.showToast({
              title: (res.data && res.data.message) || '复活成功',
              icon: 'none',
              duration: 2500
            });
            this.load();
          })
          .catch((err) => {
            this.setData({ reviving: false });
            wx.showToast({ title: (err && err.message) || '复活失败', icon: 'none' });
          });
      }
    });
  },
  goRules() {
    wx.navigateTo({ url: '/pages/rules/rules' });
  }
});
