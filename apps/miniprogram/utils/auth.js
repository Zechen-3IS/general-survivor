const TOKEN_KEY = 'survivor_token';
const USER_KEY = 'survivor_user';

function getToken() {
  try {
    return wx.getStorageSync(TOKEN_KEY) || '';
  } catch (e) {
    return '';
  }
}

function setSession(token, user) {
  wx.setStorageSync(TOKEN_KEY, token || '');
  if (user) {
    wx.setStorageSync(USER_KEY, user);
  }
}

function clearSession() {
  try {
    wx.removeStorageSync(TOKEN_KEY);
    wx.removeStorageSync(USER_KEY);
  } catch (e) {
    // ignore
  }
}

function getUser() {
  try {
    return wx.getStorageSync(USER_KEY) || null;
  } catch (e) {
    return null;
  }
}

module.exports = {
  TOKEN_KEY,
  getToken,
  setSession,
  clearSession,
  getUser
};
