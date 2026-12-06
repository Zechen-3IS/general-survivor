const config = require('../../utils/config');
const { getToken, setSession, clearSession, getUser } = require('../../utils/auth');

function request(path, options = {}) {
  const method = options.method || 'GET';
  const data = options.data;
  const headers = Object.assign(
    { 'Content-Type': 'application/json' },
    options.header || {}
  );
  const token = getToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  return new Promise((resolve, reject) => {
    wx.request({
      url: `${config.apiBase}${path}`,
      method,
      data,
      header: headers,
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve({ ok: true, source: 'http', data: res.data });
          return;
        }
        const message =
          (res.data && (res.data.detail || res.data.message)) || `HTTP ${res.statusCode}`;
        resolve({
          ok: false,
          source: 'http',
          statusCode: res.statusCode,
          message: typeof message === 'string' ? message : JSON.stringify(message),
          data: null
        });
      },
      fail(err) {
        const msg = (err && (err.errMsg || err.message)) || '网络请求失败';
        reject(new Error(`${msg}（${config.apiBase}）`));
      }
    });
  });
}

function ensureOk(res) {
  if (res.ok) return res;
  return Promise.reject(new Error(res.message || '请求失败'));
}

let _loginPromise = null;

function ensureLoginOnce() {
  if (_loginPromise) return _loginPromise;

  const defaultNick = config.defaultUserNickname || '旧纳21';
  const sessionUser = getUser() || {};
  const existing = getToken();

  const doLogin = () =>
    request('/auth/dev-login', {
      method: 'POST',
      data: { nickname: defaultNick }
    })
      .then(ensureOk)
      .then((res) => {
        setSession(res.data.token, res.data.user);
        return res.data;
      });

  const finish = (promise) =>
    promise.finally(() => {
      _loginPromise = null;
    });

  if (!existing) {
    _loginPromise = finish(doLogin());
    return _loginPromise;
  }

  // 有 token 时用轻量 /auth/session 校验，避免 /me 重同步拖慢登录
  _loginPromise = finish(
    request('/auth/session')
      .then((res) => {
        if (res.ok) {
          const data = res.data || {};
          const nick = data.nickname || sessionUser.nickname || '';
          if (nick === defaultNick) {
            setSession(existing, {
              id: data.id,
              nickname: data.nickname,
              role: data.role
            });
            return { token: existing, user: getUser() || sessionUser };
          }
          clearSession();
          return doLogin();
        }
        if (res.statusCode === 401) {
          clearSession();
          return doLogin();
        }
        return doLogin();
      })
      .catch(() => doLogin())
  );
  return _loginPromise;
}

module.exports = {
  ensureLogin() {
    return ensureLoginOnce();
  },

  _withAuth(run) {
    return this.ensureLogin()
      .then(run)
      .then((res) => {
        if (res && res.statusCode === 401) {
          clearSession();
          return this.ensureLogin().then(run).then(ensureOk);
        }
        return ensureOk(res);
      });
  },

  getHome() {
    // 赛历周接口支持匿名访问；登录失败时仍应展示本周赛事
    return this.ensureLogin()
      .catch(() => null)
      .then(() => request('/calendar/slots'))
      .then(ensureOk);
  },

  getCalendar() {
    return this.ensureLogin()
      .catch(() => null)
      .then(() => request('/calendar/slots'))
      .then(ensureOk);
  },

  getTournament(id) {
    return this._withAuth(() => request(`/tournaments/${id}`));
  },

  getTournamentBoard(id, sync) {
    const q = sync ? '?sync=true' : '';
    return this._withAuth(() => request(`/tournaments/${encodeURIComponent(id)}/board${q}`));
  },

  getMatchDay(entryId) {
    const q = entryId ? `?entryId=${encodeURIComponent(entryId)}` : '';
    return this._withAuth(() => request(`/entries/me/active/matchday${q}`));
  },

  getTournamentLive(tournamentId) {
    return this._withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/live`)
    );
  },

  submitPick(payload) {
    return this._withAuth(() =>
      request('/entries/me/active/pick', {
        method: 'PUT',
        data: payload
      })
    ).catch((err) => ({ ok: false, source: 'http', message: err.message, data: null }));
  },

  clearPick(entryId) {
    const q = entryId ? `?entryId=${encodeURIComponent(entryId)}` : '';
    return this._withAuth(() =>
      request(`/entries/me/active/pick${q}`, {
        method: 'DELETE'
      })
    );
  },

  registerTournament(tournamentId, acceptReassign) {
    return this._withAuth(() =>
      request(`/tournaments/${tournamentId}/entries`, {
        method: 'POST',
        data: { acceptReassign: !!acceptReassign }
      })
    );
  },

  withdrawTournament(tournamentId) {
    return this._withAuth(() =>
      request(`/tournaments/${tournamentId}/entries/me`, {
        method: 'DELETE'
      })
    );
  },

  listMyEntries() {
    return this._withAuth(() => request('/entries/me'));
  },

  lockMatch(matchId) {
    return this._withAuth(() =>
      request('/admin/dev/lock-match', {
        method: 'POST',
        data: { matchId }
      })
    );
  },

  unlockMatch(matchId) {
    return this._withAuth(() =>
      request('/admin/dev/unlock-match', {
        method: 'POST',
        data: { matchId }
      })
    );
  },

  syncScores(payload) {
    return this._withAuth(() =>
      request('/admin/dev/sync-scores', {
        method: 'POST',
        data: payload || { useFixtureFallback: true, fixtureScenario: 'demo-day', settle: true }
      })
    );
  },

  applyFixture(scenario, settle) {
    return this._withAuth(() =>
      request('/admin/dev/fixture', {
        method: 'POST',
        data: { scenario: scenario || 'finish-m1-a', settle: settle !== false }
      })
    );
  },

  overrideMatch(payload) {
    return this._withAuth(() =>
      request('/admin/dev/override-match', {
        method: 'POST',
        data: payload
      })
    );
  },

  getSourcesStatus() {
    return this._withAuth(() => request('/admin/dev/sources'));
  },

  getRulesSummary() {
    return request('/meta/rules-summary').then(ensureOk);
  },

  getMinePlaceholder() {
    return this._withAuth(() => request('/me'));
  },

  getInventory() {
    return this._withAuth(() => request('/me/inventory'));
  },

  getReviveEligibility(entryId) {
    return this._withAuth(() => request(`/entries/${entryId}/revive-eligibility`));
  },

  useRevive(entryId, cardId) {
    return this._withAuth(() =>
      request(`/entries/${entryId}/revive`, {
        method: 'POST',
        data: { cardId: cardId || null }
      })
    );
  },

  grantReviveCard(payload) {
    return this._withAuth(() =>
      request('/admin/dev/grant-revive-card', {
        method: 'POST',
        data: payload || { level: 1000, maxRound: 'QF', eta: 0.8 }
      })
    );
  },

  getReviveShop() {
    return this._withAuth(() => request('/shop/revive-cards'));
  },

  buyReviveCard(skuId) {
    return this._withAuth(() =>
      request('/shop/revive-cards/purchase', {
        method: 'POST',
        data: { skuId }
      })
    );
  },

  getTournamentRank(tournamentId) {
    const path = tournamentId
      ? `/rankings/tournament/${tournamentId}`
      : '/rankings/tournament/current';
    return this._withAuth(() => request(path));
  },

  getSeasonRank(tour, mode) {
    const t = encodeURIComponent((tour || 'ATP').toUpperCase());
    const m = encodeURIComponent((mode || 'world').toLowerCase());
    return this._withAuth(() => request(`/rankings/season?tour=${t}&mode=${m}`));
  },

  getSeasonUserDetail(userId, tour, mode) {
    const t = encodeURIComponent((tour || 'ATP').toUpperCase());
    const m = encodeURIComponent((mode || 'world').toLowerCase());
    return this._withAuth(() =>
      request(`/rankings/season/users/${userId}?tour=${t}&mode=${m}`)
    );
  },

  getRankPlaceholder() {
    return this.getTournamentRank();
  },

  getPickHistory(entryId, tournamentId) {
    const params = [];
    if (entryId) params.push(`entryId=${encodeURIComponent(entryId)}`);
    if (tournamentId) params.push(`tournamentId=${encodeURIComponent(tournamentId)}`);
    const q = params.length ? `?${params.join('&')}` : '';
    return this._withAuth(() => request(`/entries/me/pick-history${q}`));
  },

  getSeasonCalendar(season, openedOnly) {
    const y = season || 2026;
    // 默认全年（含未开赛，可提前报名）
    const q = openedOnly === true ? 'openedOnly=true' : 'openedOnly=false';
    return this._withAuth(() => request(`/calendar/season/${y}?${q}`));
  },

  crawlSeasonCalendar(payload) {
    return this._withAuth(() =>
      request('/admin/dev/crawl-season-calendar', {
        method: 'POST',
        data: payload || { season: 2026, openedOnly: false, includeWta125: false }
      })
    );
  }
};
