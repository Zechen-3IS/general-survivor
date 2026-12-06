const config = require('../../utils/config');
const mockApi = require('./mock');
const httpApi = require('./http');

function api() {
  return config.useMock ? mockApi : httpApi;
}

function withMockFallback(methodName, args) {
  const primary = api();
  return primary[methodName](...args).catch((err) => {
    if (config.useMock) {
      return Promise.reject(err);
    }
    console.warn(`[api] ${methodName} 失败，临时回退 Mock:`, err && err.message);
    return mockApi[methodName](...args).then((res) => ({
      ...res,
      source: 'mock-fallback',
      fallbackError: (err && err.message) || 'API 不可用'
    }));
  });
}

module.exports = {
  isMock() {
    return !!config.useMock;
  },
  getHome: (...args) => withMockFallback('getHome', args),
  getCalendar: (...args) => withMockFallback('getCalendar', args),
  getTournament: (...args) => withMockFallback('getTournament', args),
  getMatchDay: (...args) => withMockFallback('getMatchDay', args),
  getTournamentLive: (...args) => withMockFallback('getTournamentLive', args),
  submitPick: (...args) => withMockFallback('submitPick', args),
  clearPick: (...args) => withMockFallback('clearPick', args),
  registerTournament: (...args) => withMockFallback('registerTournament', args),
  withdrawTournament: (...args) => withMockFallback('withdrawTournament', args),
  listMyEntries: (...args) => withMockFallback('listMyEntries', args),
  lockMatch: (...args) => withMockFallback('lockMatch', args),
  unlockMatch: (...args) => withMockFallback('unlockMatch', args),
  syncScores: (...args) => withMockFallback('syncScores', args),
  applyFixture: (...args) => withMockFallback('applyFixture', args),
  overrideMatch: (...args) => withMockFallback('overrideMatch', args),
  getSourcesStatus: (...args) => withMockFallback('getSourcesStatus', args),
  getRulesSummary: (...args) => withMockFallback('getRulesSummary', args),
  getRankPlaceholder: (...args) => withMockFallback('getRankPlaceholder', args),
  getTournamentRank: (...args) => withMockFallback('getTournamentRank', args),
  getSeasonRank: (...args) => withMockFallback('getSeasonRank', args),
  getSeasonUserDetail: (...args) => withMockFallback('getSeasonUserDetail', args),
  getMinePlaceholder: (...args) => withMockFallback('getMinePlaceholder', args),
  getInventory: (...args) => withMockFallback('getInventory', args),
  getReviveEligibility: (...args) => withMockFallback('getReviveEligibility', args),
  useRevive: (...args) => withMockFallback('useRevive', args),
  grantReviveCard: (...args) => withMockFallback('grantReviveCard', args),
  getReviveShop: (...args) => withMockFallback('getReviveShop', args),
  buyReviveCard: (...args) => withMockFallback('buyReviveCard', args),
  getSeasonCalendar: (...args) => withMockFallback('getSeasonCalendar', args),
  crawlSeasonCalendar: (...args) => withMockFallback('crawlSeasonCalendar', args),
  getTournamentBoard: (...args) => withMockFallback('getTournamentBoard', args),
  // 选人历史不可回退 Mock（会显示空轨迹）；失败应直接暴露错误
  getPickHistory: (...args) => {
    if (config.useMock) return mockApi.getPickHistory(...args);
    return httpApi.getPickHistory(...args);
  }
};
