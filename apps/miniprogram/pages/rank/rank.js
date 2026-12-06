const api = require('../../services/api/index');

const MODE_STORAGE_KEY = 'survivor_rank_mode';
const TOUR_STORAGE_KEY = 'survivor_rank_tour';

function resolveMode(raw) {
  const m = String(raw || '').toLowerCase();
  return m === 'champion' ? 'champion' : 'world';
}

function resolveTour(raw) {
  return String(raw || '').toUpperCase() === 'WTA' ? 'WTA' : 'ATP';
}

Page({
  data: {
    isMock: true,
    mode: 'world', // world | champion
    tour: 'ATP', // ATP | WTA
    title: '世界排名',
    note: '',
    rows: [],
    loading: false
  },
  onLoad() {
    const mode = resolveMode(wx.getStorageSync(MODE_STORAGE_KEY));
    const tour = resolveTour(wx.getStorageSync(TOUR_STORAGE_KEY));
    this.setData({ mode, tour });
  },
  onShow() {
    this.load();
  },
  switchMode(e) {
    const mode = resolveMode(
      e.currentTarget && e.currentTarget.dataset && e.currentTarget.dataset.mode
    );
    if (mode === this.data.mode) return;
    try {
      wx.setStorageSync(MODE_STORAGE_KEY, mode);
    } catch (err) {
      console.warn(err);
    }
    this.setData({ mode, rows: [], note: '加载中…', loading: true }, () => this.load());
  },
  switchTour(e) {
    const tour = resolveTour(
      e.currentTarget && e.currentTarget.dataset && e.currentTarget.dataset.tour
    );
    if (tour === this.data.tour) return;
    try {
      wx.setStorageSync(TOUR_STORAGE_KEY, tour);
    } catch (err) {
      console.warn(err);
    }
    this.setData({ tour, rows: [], note: '加载中…', loading: true }, () => this.load());
  },
  load() {
    const tour = this.data.tour;
    const mode = this.data.mode;
    this.setData({ loading: true });
    api
      .getSeasonRank(tour, mode)
      .then((res) => {
        if (this.data.tour !== tour || this.data.mode !== mode) return;
        const payload = (res && res.data) || {};
        const rows = (payload.rows || []).map((r) => ({
          ...r,
          entryId: r.entryId || `u-${r.userId || r.rank}`,
          points: Number(r.points || 0),
          sub: `计入 ${r.countedCount != null ? r.countedCount : 0} 站`
        }));
        const asOf = payload.asOf || '';
        const liveHint =
          payload.liveEntries > 0
            ? ` · 本周存活 ${payload.liveEntries} 人`
            : '';
        const detailHint = rows.length ? ' · 点击选手查看得分明细' : '';
        this.setData({
          loading: false,
          isMock: api.isMock() || res.source === 'mock-fallback',
          title: payload.title || (mode === 'champion' ? `冠军排名 · ${tour}` : `世界排名 · ${tour}`),
          note:
            (payload.note || (rows.length ? '' : '暂无排名数据')) +
            (asOf ? `（截至 ${asOf}${liveHint}）` : liveHint) +
            detailHint,
          rows
        });
      })
      .catch((err) => {
        if (this.data.tour !== tour || this.data.mode !== mode) return;
        this.setData({
          loading: false,
          title: mode === 'champion' ? `冠军排名 · ${tour}` : `世界排名 · ${tour}`,
          note: (err && err.message) || '加载失败',
          rows: []
        });
      });
  },
  onTapRow(e) {
    const ds = (e.currentTarget && e.currentTarget.dataset) || {};
    const userId = Number(ds.userId || ds.userid || 0);
    if (!userId) {
      wx.showToast({ title: '无法打开明细', icon: 'none' });
      return;
    }
    const tour = this.data.tour || 'ATP';
    const mode = this.data.mode || 'world';
    wx.navigateTo({
      url: `/pages/rank-detail/rank-detail?userId=${userId}&rank=${Number(ds.rank || 0) || ''}&tour=${tour}&mode=${mode}`
    });
  }
});
