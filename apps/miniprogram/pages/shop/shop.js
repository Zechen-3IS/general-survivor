const api = require('../../services/api/index');
const { enrichCards } = require('../../utils/reviveCard');

Page({
  data: {
    wallet: 0,
    note: '',
    items: [],
    buyingSku: ''
  },
  onShow() {
    this.load();
  },
  load() {
    api
      .getReviveShop()
      .then((res) => {
        const items = enrichCards((res.data && res.data.items) || []);
        this.setData({
          wallet: (res.data && res.data.wallet) || 0,
          note: (res.data && res.data.note) || '',
          items
        });
      })
      .catch((err) => {
        wx.showToast({ title: (err && err.message) || '商店加载失败', icon: 'none' });
      });
  },
  onBuy(e) {
    const ds = (e.currentTarget && e.currentTarget.dataset) || {};
    const id = ds.id;
    const price = ds.price;
    const title = ds.title || '复活卡';
    if (!id || this.data.buyingSku) return;
    const item = (this.data.items || []).find((x) => x.id === id);
    if (item && !item.affordable) {
      wx.showToast({ title: '虚拟币不足', icon: 'none' });
      return;
    }
    wx.showModal({
      title: '确认购买',
      content: `花费 ${price} 虚拟币购买「${title}」？`,
      success: (r) => {
        if (!r.confirm) return;
        this.setData({ buyingSku: id });
        api
          .buyReviveCard(id)
          .then((res) => {
            this.setData({ buyingSku: '' });
            wx.showToast({
              title: (res.data && res.data.message) || '购买成功',
              icon: 'none'
            });
            this.load();
          })
          .catch((err) => {
            this.setData({ buyingSku: '' });
            wx.showToast({ title: (err && err.message) || '购买失败', icon: 'none' });
          });
      }
    });
  }
});
