const api = require('../../services/api/index');

function normalizeStations(rows) {
  return (rows || []).map((item, index) => {
    const dayIndex = item.dayIndex;
    const dayLabel =
      item.dayLabel ||
      (dayIndex != null && dayIndex !== '' ? `D${dayIndex}` : '');
    return {
      ...item,
      itemKey: item.key || `station-${index}`,
      dayLabel
    };
  });
}

Page({
  data: {
    loading: true,
    error: '',
    tour: 'ATP',
    mode: 'world',
    modeLabel: '世界排名',
    pointsLabel: '滚动总分',
    nickname: '',
    rankText: '-',
    points: 0,
    countedCount: 0,
    droppedCount: 0,
    asOf: '',
    windowStart: '',
    counted: [],
    dropped: []
  },
  onLoad(query) {
    const userId = Number((query && query.userId) || 0);
    const rank = query && query.rank != null && query.rank !== '' ? Number(query.rank) : null;
    const tour = ((query && query.tour) || 'ATP').toUpperCase();
    const mode = String((query && query.mode) || 'world').toLowerCase() === 'champion'
      ? 'champion'
      : 'world';
    if (!userId) {
      this.setData({ loading: false, error: '缺少用户 ID' });
      return;
    }
    this._userId = userId;
    this._tour = tour === 'WTA' ? 'WTA' : 'ATP';
    this._mode = mode;
    this.setData({ tour: this._tour, mode: this._mode });
    if (rank != null && !Number.isNaN(rank)) {
      this.setData({ rankText: `#${rank}` });
    }
    this.load();
  },
  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh());
  },
  load() {
    this.setData({ loading: true, error: '' });
    return api
      .getSeasonUserDetail(this._userId, this._tour, this._mode)
      .then((res) => {
        if (!res || !res.ok) {
          throw new Error((res && res.message) || '加载失败');
        }
        const d = res.data || {};
        const rankText =
          this.data.rankText && this.data.rankText !== '-'
            ? this.data.rankText
            : d.rank != null
              ? `#${d.rank}`
              : '-';
        const modeLabel = (d.mode || this._mode) === 'champion' ? '冠军排名' : '世界排名';
        this.setData({
          loading: false,
          tour: d.tour || this._tour,
          mode: d.mode || this._mode,
          modeLabel,
          pointsLabel: (d.mode || this._mode) === 'champion' ? '年度总分' : '滚动总分',
          nickname: d.nickname || `用户${this._userId}`,
          rankText,
          points: Number(d.points || 0),
          countedCount: d.countedCount || 0,
          droppedCount: d.droppedCount || 0,
          asOf: d.asOf || '',
          windowStart: d.windowStart || '',
          counted: normalizeStations(d.counted),
          dropped: normalizeStations(d.dropped)
        });
        const label = d.nickname || '得分明细';
        wx.setNavigationBarTitle({
          title: `${label} · ${modeLabel}`
        });
      })
      .catch((err) => {
        this.setData({
          loading: false,
          error: (err && err.message) || '加载失败'
        });
      });
  }
});
