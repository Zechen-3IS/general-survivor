const TOKEN_KEY = 'gs_admin_token';
const USER_KEY = 'gs_admin_user';

/** 同域由 FastAPI 托管时走相对路径；Vite 开发可设 window.__API_BASE__='/api' */
const API_BASE =
  (typeof window !== 'undefined' && window.__API_BASE__) ||
  (typeof location !== 'undefined' && location.port === '5173' ? '/api' : '');

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || '';
}

export function getUser() {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null');
  } catch {
    return null;
  }
}

export function setSession(token, user) {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user || {}));
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

export async function api(path, { method = 'GET', body, auth = true } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (auth) {
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    body: body != null ? JSON.stringify(body) : undefined
  });
  let data = null;
  const text = await res.text();
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const msg =
      (data && (data.detail || data.message)) || `HTTP ${res.status}`;
    const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

export const Auth = {
  login: (username, password) =>
    api('/auth/admin/login', {
      method: 'POST',
      body: { username, password },
      auth: false
    })
};

export const Admin = {
  overview: () => api('/admin/overview'),
  users: (q = '') => api(`/admin/users?q=${encodeURIComponent(q || '')}`),
  user: (id) => api(`/admin/users/${id}`),
  patchUser: (id, body) =>
    api(`/admin/users/${id}`, { method: 'PATCH', body }),
  forceEntry: (userId, entryId, status) =>
    api(`/admin/users/${userId}/entries/${entryId}/force-status`, {
      method: 'POST',
      body: { status }
    }),
  tournaments: () => api('/admin/tournaments'),
  tournament: (id) => api(`/admin/tournaments/${id}`),
  updateDays: (id, days) =>
    api(`/admin/tournaments/${id}/days`, { method: 'PUT', body: { days } }),
  slots: () => api('/admin/slots'),
  registration: (slotId, tour = 'ATP') =>
    api(
      `/admin/slots/${encodeURIComponent(slotId)}/registration?tour=${encodeURIComponent(tour)}`
    ),
  allocatePreview: (slotId, tour = 'ATP') =>
    api(
      `/admin/slots/${encodeURIComponent(slotId)}/allocate/preview?tour=${encodeURIComponent(tour)}`
    ),
  allocate: (slotId, tour = 'ATP', dryRun = false, force = false) =>
    api(
      `/admin/slots/${encodeURIComponent(slotId)}/allocate?tour=${encodeURIComponent(tour)}`,
      { method: 'POST', body: { dryRun, force } }
    ),
  closeRegistration: (slotId, body = { allocate: true }) =>
    api(`/admin/slots/${encodeURIComponent(slotId)}/close-registration`, {
      method: 'POST',
      body
    }),
  openRegistration: (slotId) =>
    api(`/admin/slots/${encodeURIComponent(slotId)}/open-registration`, {
      method: 'POST',
      body: {}
    }),
  picks: ({ tournamentId = '', userId = '', slotId = '', limit = 500 } = {}) => {
    const q = new URLSearchParams();
    if (tournamentId) q.set('tournamentId', tournamentId);
    if (userId) q.set('userId', String(userId));
    if (slotId) q.set('slotId', slotId);
    q.set('limit', String(limit));
    return api(`/admin/picks?${q}`);
  },
  registerUser: (body) =>
    api('/admin/entries/register', { method: 'POST', body }),
  tournamentEntries: (id) =>
    api(`/admin/tournaments/${encodeURIComponent(id)}/entries`),
  settleDay: (tournamentId) => {
    const q = tournamentId
      ? `?tournamentId=${encodeURIComponent(tournamentId)}`
      : '';
    return api(`/admin/dev/settle-day${q}`, { method: 'POST' });
  },
  syncScores: (body = {}) =>
    api('/admin/dev/sync-scores', {
      method: 'POST',
      body: {
        useFixtureFallback: true,
        fixtureScenario: 'demo-day',
        settle: true,
        ...body
      }
    }),
  fixture: (scenario, settle = true) =>
    api('/admin/dev/fixture', {
      method: 'POST',
      body: { scenario, settle }
    }),
  overrideMatch: (body) =>
    api('/admin/dev/override-match', { method: 'POST', body }),
  lockMatch: (matchId) =>
    api('/admin/dev/lock-match', { method: 'POST', body: { matchId } }),
  unlockMatch: (matchId) =>
    api('/admin/dev/unlock-match', { method: 'POST', body: { matchId } }),
  simSeason: (body = {}) =>
    api('/admin/dev/sim-season', {
      method: 'POST',
      body: {
        season: 2026,
        users: 400,
        openedOnly: true,
        skipCrawl: false,
        clear: true,
        runAllocate: true,
        runReplay: true,
        ...body
      }
    }),
  simRegistration: (body = {}) =>
    api('/admin/dev/sim-registration-reassign', {
      method: 'POST',
      body: {
        users: 120,
        tour: 'ATP',
        seed: 2026,
        acceptReassignRatio: 0.65,
        ...body
      }
    })
};
