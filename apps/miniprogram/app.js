// 启动时预登录；默认进入模拟玩家以便验收「我的选人」
const config = require('./utils/config');
const httpApi = require('./services/api/http');
const { clearSession } = require('./utils/auth');

App({
  globalData: {
    useMock: config.useMock,
    version: '0.3.0-f3'
  },
  onLaunch() {
    console.log('[survivor] launch', this.globalData.version, 'USE_MOCK=', config.useMock);
    try {
      if (!wx.getStorageSync('survivor_identity_v2')) {
        clearSession();
        wx.setStorageSync('survivor_identity_v2', '1');
      }
    } catch (e) {
      /* ignore */
    }
    if (!config.useMock) {
      httpApi.ensureLogin().catch((err) => {
        console.warn('[survivor] API 登录失败，请确认后端已启动', err);
      });
    }
  }
});
