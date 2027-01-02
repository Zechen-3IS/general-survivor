import { clearSession, getToken, getUser, setSession } from './auth.js';

const DEV_PROXY = '/api';
const ENV_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '');

function apiBase() {
  if (ENV_BASE) return ENV_BASE;
  if (import.meta.env.DEV) return DEV_PROXY;
  // 生产默认同源（ECS 上 Nginx 同时托管网页 + API）
  return '';
}

export function assetUrl(path) {
  const raw = String(path || '').trim();
  if (!raw) return '';
  if (/^https?:\/\//i.test(raw) || raw.startsWith('data:')) return raw;
  const base = apiBase();
  return raw.startsWith('/') ? `${base}${raw}` : `${base}/${raw}`;
}

function detailMessage(data, status) {
  if (!data) return `HTTP ${status}`;
  if (typeof data.detail === 'string') return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail.map((d) => d.msg || JSON.stringify(d)).join('; ');
  }
  return data.message || `HTTP ${status}`;
}

async function request(path, options = {}) {
  const method = options.method || 'GET';
  const headers = {
    'Content-Type': 'application/json',
    ...(options.headers || {}),
  };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  let res;
  try {
    res = await fetch(`${apiBase()}${path}`, {
      method,
      headers,
      body: options.body != null ? JSON.stringify(options.body) : undefined,
    });
  } catch (err) {
    throw new Error(`${err.message || '网络失败'}（${apiBase()}）`);
  }

  let data = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }

  if (res.ok) {
    return { ok: true, source: 'http', data, statusCode: res.status };
  }
  return {
    ok: false,
    source: 'http',
    statusCode: res.status,
    message: detailMessage(data, res.status),
    data: null,
  };
}

function ensureOk(res) {
  if (res.ok) return res;
  return Promise.reject(new Error(res.message || '请求失败'));
}

export const Auth = {
  async register(nickname, password, securityQuestions) {
    const res = await request('/auth/register', {
      method: 'POST',
      body: { nickname, password, securityQuestions },
    }).then(ensureOk);
    setSession(res.data.token, res.data.user);
    return res.data;
  },
  securityCatalog() {
    return request('/auth/security-questions').then(ensureOk);
  },
  recoverQuestions(nickname) {
    return request('/auth/recover/questions', {
      method: 'POST',
      body: { nickname },
    }).then(ensureOk);
  },
  async recoverReset(nickname, answers, newPassword) {
    const res = await request('/auth/recover/reset', {
      method: 'POST',
      body: { nickname, answers, newPassword },
    }).then(ensureOk);
    setSession(res.data.token, res.data.user);
    return res.data;
  },
  mySecurity() {
    return withAuth(() => request('/auth/me/security'));
  },
  updateSecurity(currentPassword, securityQuestions) {
    return withAuth(() =>
      request('/auth/me/security', {
        method: 'PUT',
        body: { currentPassword, securityQuestions },
      }),
    );
  },
  async login(nickname, password) {
    const res = await request('/auth/login', {
      method: 'POST',
      body: { nickname, password },
    }).then(ensureOk);
    setSession(res.data.token, res.data.user);
    return res.data;
  },
  async session() {
    return request('/auth/session').then(ensureOk);
  },
  async changePassword(currentPassword, newPassword) {
    return withAuth(() =>
      request('/auth/change-password', {
        method: 'POST',
        body: { currentPassword, newPassword },
      }),
    );
  },
  logout() {
    clearSession();
  },
};

async function withAuth(run) {
  const token = getToken();
  if (!token) throw new Error('请先登录');
  const res = await run();
  if (res.statusCode === 401) {
    clearSession();
    throw new Error('登录已过期，请重新登录');
  }
  return ensureOk(res);
}

export const Api = {
  getHome() {
    return request('/calendar/slots').then(ensureOk);
  },
  getTournament(id) {
    return withAuth(() => request(`/tournaments/${encodeURIComponent(id)}`));
  },
  getTournamentBoard(id, sync) {
    const q = sync ? '?sync=true' : '';
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(id)}/board${q}`),
    );
  },
  getPickSlate() {
    return withAuth(() => request('/entries/me/pick-slate'));
  },
  getMatchDay(entryId, tournamentId, dayIndex) {
    const qs = [];
    if (entryId) qs.push(`entryId=${encodeURIComponent(entryId)}`);
    if (tournamentId) qs.push(`tournamentId=${encodeURIComponent(tournamentId)}`);
    if (dayIndex) qs.push(`dayIndex=${encodeURIComponent(dayIndex)}`);
    const q = qs.length ? `?${qs.join('&')}` : '';
    return withAuth(() => request(`/entries/me/active/matchday${q}`));
  },
  getTournamentLive(tournamentId) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/live`),
    );
  },
  getTournamentSchedule(tournamentId) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/schedule`),
    );
  },
  submitPick(payload) {
    return withAuth(() =>
      request('/entries/me/active/pick', { method: 'PUT', body: payload }),
    ).catch((err) => ({ ok: false, message: err.message, data: null }));
  },
  clearPick(entryId, dayIndex) {
    const qs = [];
    if (entryId) qs.push(`entryId=${encodeURIComponent(entryId)}`);
    if (dayIndex) qs.push(`dayIndex=${encodeURIComponent(dayIndex)}`);
    const q = qs.length ? `?${qs.join('&')}` : '';
    return withAuth(() =>
      request(`/entries/me/active/pick${q}`, { method: 'DELETE' }),
    );
  },
  registerTournament(tournamentId, acceptReassign, startFromQual = false) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/entries`, {
        method: 'POST',
        body: {
          acceptReassign: !!acceptReassign,
          startFromQual: !!startFromQual,
        },
      }),
    );
  },
  getDoublesMe(tournamentId) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/doubles/me`),
    );
  },
  getDoublesBoard(tournamentId) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/doubles/board`),
    );
  },
  submitDoublesDay1(tournamentId, body) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/doubles/day1`, {
        method: 'POST',
        body,
      }),
    );
  },
  getDoublesIndividualRank(tour = 'ATP', limit = 100) {
    return request(
      `/rankings/doubles/individual?tour=${encodeURIComponent(tour)}&limit=${limit}`,
    ).then(ensureOk);
  },
  getDoublesMyRank(tour = 'ATP') {
    return withAuth(() =>
      request(`/rankings/doubles/me?tour=${encodeURIComponent(tour)}`),
    );
  },
  getDoublesTeamRank(tour = 'ATP', limit = 50) {
    return request(
      `/rankings/doubles/teams?tour=${encodeURIComponent(tour)}&limit=${limit}`,
    ).then(ensureOk);
  },
  getDoublesPickBoard(tournamentId, dayIndex) {
    const q = dayIndex ? `?dayIndex=${encodeURIComponent(dayIndex)}` : '';
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/doubles/pick-board${q}`),
    );
  },
  submitDoublesPick(tournamentId, body) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/doubles/pick`, {
        method: 'POST',
        body,
      }),
    );
  },
  getDoublesReviveEligibility(tournamentId) {
    return withAuth(() =>
      request(
        `/tournaments/${encodeURIComponent(tournamentId)}/doubles/revive-eligibility`,
      ),
    );
  },
  useDoublesRevive(tournamentId, cardId) {
    const q = cardId ? `?cardId=${encodeURIComponent(cardId)}` : '';
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/doubles/revive${q}`, {
        method: 'POST',
      }),
    );
  },
  withdrawTournament(tournamentId) {
    return withAuth(() =>
      request(`/tournaments/${encodeURIComponent(tournamentId)}/entries/me`, {
        method: 'DELETE',
      }),
    );
  },
  listMyEntries() {
    return withAuth(() => request('/entries/me'));
  },
  getRulesSummary() {
    return request('/meta/rules-summary').then(ensureOk);
  },
  getMine() {
    return withAuth(() => request('/me'));
  },
  getInventory() {
    return withAuth(() => request('/me/inventory'));
  },
  getReviveEligibility(entryId) {
    return withAuth(() =>
      request(`/entries/${encodeURIComponent(entryId)}/revive-eligibility`),
    );
  },
  useRevive(entryId, cardId) {
    return withAuth(() =>
      request(`/entries/${encodeURIComponent(entryId)}/revive`, {
        method: 'POST',
        body: { cardId: cardId || null },
      }),
    );
  },
  getReviveShop() {
    return withAuth(() => request('/shop/revive-cards'));
  },
  buyReviveCard(skuId) {
    return withAuth(() =>
      request('/shop/revive-cards/purchase', {
        method: 'POST',
        body: { skuId },
      }),
    );
  },
  getSeasonRank(tour, mode) {
    const t = encodeURIComponent((tour || 'ATP').toUpperCase());
    const m = encodeURIComponent((mode || 'world').toLowerCase());
    return withAuth(() => request(`/rankings/season?tour=${t}&mode=${m}`));
  },
  getPrizeRank(tour) {
    const t = encodeURIComponent((tour || 'ATP').toUpperCase());
    return withAuth(() => request(`/rankings/prizes?tour=${t}`));
  },
  getSeasonUserDetail(userId, tour, mode) {
    const t = encodeURIComponent((tour || 'ATP').toUpperCase());
    const m = encodeURIComponent((mode || 'world').toLowerCase());
    return withAuth(() =>
      request(`/rankings/season/users/${userId}?tour=${t}&mode=${m}`),
    );
  },
  getPickHistory(entryId, tournamentId) {
    const params = [];
    if (entryId) params.push(`entryId=${encodeURIComponent(entryId)}`);
    if (tournamentId) params.push(`tournamentId=${encodeURIComponent(tournamentId)}`);
    const q = params.length ? `?${params.join('&')}` : '';
    return withAuth(() => request(`/entries/me/pick-history${q}`));
  },
  getSeasonCalendar(season = 2027, openedOnly = false) {
    const q = openedOnly ? 'openedOnly=true' : 'openedOnly=false';
    return withAuth(() => request(`/calendar/season/${season}?${q}`));
  },
};

export { getToken, getUser, apiBase };
