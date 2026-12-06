const TOKEN_KEY = 'gs_web_token';
const USER_KEY = 'gs_web_user';
const ENTRY_KEY = 'survivor_active_entry_id';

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
  if (token) localStorage.setItem(TOKEN_KEY, token);
  if (user) localStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

export function getActiveEntryId() {
  return localStorage.getItem(ENTRY_KEY) || '';
}

export function setActiveEntryId(id) {
  if (id) localStorage.setItem(ENTRY_KEY, String(id));
  else localStorage.removeItem(ENTRY_KEY);
}
