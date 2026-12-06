const api = require('../../services/api/index');
const { getUser } = require('../../utils/auth');

const ENTRY_KEY = 'survivor_active_entry_id';

Page({
  data: {
    version: '0.6.0-f6',
    source: '-',
    loading: true,
    errorText: '',
    registerHint: '',
    tournaments: [],
    weekLabel: '',
    activeEntry: null,
    activeEntries: [],
    weekEntries: [],
    recentEntries: [],
    nickname: ''
  },
  onShow() {
    const session = getUser() || {};
    this.setData({ nickname: session.nickname || '' });
    this.load();
  },
  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh());
  },
  onRetry() {
    this.load();
  },
  load() {
    this.setData({ loading: true, errorText: '' });
    return Promise.all([api.getHome(), api.getMinePlaceholder().catch(() => null)])
      .then(([homeRes, mineRes]) => {
        const payload = (homeRes && homeRes.data) || {};
        const weekEntries = payload.weekEntries || [];
        const activeEntries = weekEntries.length
          ? weekEntries
          : payload.activeEntries || (payload.activeEntry ? [payload.activeEntry] : []);
        const slot = payload.slot || {};
        const mine = (mineRes && mineRes.data) || {};
        const session = getUser() || {};
        const recent = []
          .concat(mine.entries || [])
          .concat(mine.eliminatedEntries || [])
          .slice(0, 8);
        const tournaments = payload.tournaments || [];
        const isMock = api.isMock() || (homeRes && homeRes.source === 'mock-fallback');
        const errorText =
          homeRes && homeRes.source === 'mock-fallback'
            ? `后端连不上，已临时显示 Mock。${homeRes.fallbackError || ''}`
            : !tournaments.length && !recent.length && !isMock
              ? '本周暂无赛事，可到赛历查看全季。'
              : '';
        this.setData({
          loading: false,
          errorText,
          registerHint: slot.note || slot.registerHint || '',
          weekLabel: payload.weekLabel || slot.label || '',
          tournaments,
          activeEntry: activeEntries[0] || null,
          activeEntries,
          weekEntries,
          recentEntries: recent,
          nickname: mine.nickname || session.nickname || '',
          source: (homeRes && homeRes.source) || '-'
        });
      })
      .catch((err) => {
        const msg = (err && err.message) || '加载失败';
        this.setData({
          loading: false,
          errorText: msg,
          tournaments: [],
          recentEntries: [],
          mockTag: '加载失败'
        });
        wx.showToast({ title: '首页加载失败', icon: 'none' });
        console.error('[home] load failed', err);
      });
  },
  goPick() {
    const first = this.data.weekEntries[0] || this.data.activeEntries[0] || this.data.recentEntries[0];
    if (first && first.id) {
      wx.setStorageSync(ENTRY_KEY, first.id);
    }
    const q = first && first.id ? `?entryId=${encodeURIComponent(first.id)}` : '';
    wx.navigateTo({ url: `/pages/pick/pick${q}` });
  },
  onWeekRow(e) {
    const entryId = e.currentTarget.dataset.id;
    const tournamentId = e.currentTarget.dataset.tournamentId;
    if (entryId) {
      wx.setStorageSync(ENTRY_KEY, entryId);
      wx.navigateTo({ url: `/pages/pick/pick?entryId=${encodeURIComponent(entryId)}` });
      return;
    }
    if (tournamentId) {
      wx.navigateTo({ url: `/pages/tournament/tournament?id=${tournamentId}` });
    }
  },
  goMyPicks(e) {
    const id = e.currentTarget.dataset.id;
    const tournamentId = e.currentTarget.dataset.tournamentId;
    if (tournamentId) {
      const extra = id ? `&entryId=${encodeURIComponent(id)}` : '';
      wx.navigateTo({
        url: `/pages/my-picks/my-picks?tournamentId=${encodeURIComponent(tournamentId)}${extra}`
      });
      return;
    }
    if (id) {
      wx.setStorageSync(ENTRY_KEY, id);
      wx.navigateTo({ url: `/pages/pick/pick?entryId=${encodeURIComponent(id)}` });
    }
  },
  goCalendar() {
    wx.switchTab({ url: '/pages/calendar/calendar' });
  },
  goTournament(e) {
    const id = e.currentTarget.dataset.id;
    if (!id) return;
    wx.navigateTo({ url: `/pages/tournament/tournament?id=${id}` });
  },
  goActiveTournament(e) {
    const tournamentId =
      e.currentTarget.dataset.tournamentId ||
      (this.data.activeEntry && this.data.activeEntry.tournamentId);
    const entryId = e.currentTarget.dataset.id;
    if (entryId) {
      wx.setStorageSync(ENTRY_KEY, entryId);
    }
    if (!tournamentId) return;
    wx.navigateTo({ url: `/pages/tournament/tournament?id=${tournamentId}` });
  },
  goRules() {
    wx.navigateTo({ url: '/pages/rules/rules' });
  }
});
