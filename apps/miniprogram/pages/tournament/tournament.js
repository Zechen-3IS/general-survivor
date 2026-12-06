const api = require('../../services/api/index');

Page({
  data: {
    isMock: true,
    tournament: {},
    acceptReassign: true,
    tournamentId: ''
  },
  onLoad(query) {
    const id = (query && query.id) || '';
    this.setData({ tournamentId: id });
    this.load(id);
  },
  onShow() {
    if (this.data.tournamentId) {
      this.load(this.data.tournamentId);
    }
  },
  load(id) {
    api.getTournament(id).then((res) => {
      this.setData({
        tournament: res.data,
        isMock: api.isMock() || res.source === 'mock-fallback'
      });
      if (res.data && res.data.name) {
        wx.setNavigationBarTitle({ title: res.data.name });
      }
    }).catch((err) => {
      wx.showToast({ title: '详情加载失败', icon: 'none' });
      console.error(err);
    });
  },
  onToggleReassign(e) {
    this.setData({ acceptReassign: !!e.detail.value });
  },
  goPick() {
    const entryId = this.data.tournament.activeEntry && this.data.tournament.activeEntry.id;
    if (entryId) {
      wx.setStorageSync('survivor_active_entry_id', entryId);
    }
    const q = entryId ? `?entryId=${encodeURIComponent(entryId)}` : '';
    wx.navigateTo({ url: `/pages/pick/pick${q}` });
  },
  onRegisterTap() {
    if (this._registering) return;
    const id = this.data.tournament.id;
    if (!id) return;
    this._registering = true;
    api
      .registerTournament(id, this.data.acceptReassign)
      .then((res) => {
        if (!res.ok) {
          wx.showToast({ title: res.message || '报名失败', icon: 'none' });
          return;
        }
        wx.showToast({ title: (res.data && res.data.message) || '报名成功', icon: 'success' });
        this.load(id);
      })
      .catch((err) => {
        wx.showToast({ title: (err && err.message) || '报名失败', icon: 'none' });
      })
      .finally(() => {
        this._registering = false;
      });
  },
  onWithdraw() {
    const id = this.data.tournament.id;
    wx.showModal({
      title: '退出报名',
      content: '确认退出本站报名？',
      success: (r) => {
        if (!r.confirm) return;
        api.withdrawTournament(id).then(() => {
          wx.showToast({ title: '已退出', icon: 'none' });
          this.load(id);
        }).catch((err) => {
          wx.showToast({ title: (err && err.message) || '操作失败', icon: 'none' });
        });
      }
    });
  }
});
