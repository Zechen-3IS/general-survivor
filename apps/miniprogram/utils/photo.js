const config = require('./config');

function apiOrigin() {
  let base = (config.apiBase || 'http://127.0.0.1:8001').replace(/\/$/, '');
  return base.replace('://localhost', '://127.0.0.1');
}

function fileStem(pathOrUrl) {
  if (!pathOrUrl) return '';
  const clean = String(pathOrUrl).split('?')[0];
  const name = clean.substring(clean.lastIndexOf('/') + 1);
  return name.replace(/\.png$/i, '');
}

/**
 * 开发者工具 ignoreDevUnusedFiles 会丢掉动态 /assets/players/*.png，
 * 头像统一走后端 /static（本地预览需 API 已启动）。
 */
function resolvePlayerPhoto(player) {
  if (!player) return `${apiOrigin()}/static/players/placeholder.png`;
  const photoUrl = player.photoUrl || '';
  const photo = player.photo || '';
  const id = player.id || player.playerId || '';
  const stem =
    fileStem(photoUrl) ||
    fileStem(photo) ||
    (String(id).indexOf('p-') === 0 ||
    String(id).indexOf('qiu-') === 0
      ? String(id)
      : '');

  // 丘网 / 其它绝对 URL 原样使用（含 static.live-tennis.cn）
  if (photoUrl) {
    if (/^https?:\/\//.test(photoUrl)) return photoUrl.replace('://localhost', '://127.0.0.1');
    if (photoUrl.charAt(0) === '/') return `${apiOrigin()}${photoUrl}`;
  }
  // 字母码球员：无 photoUrl 时直连丘网 CDN
  if (String(id).indexOf('qiu-') === 0) {
    const code = String(id).slice(4);
    if (/^[A-Za-z][A-Za-z0-9]*$/.test(code)) {
      return `https://static.live-tennis.cn/pic/ts/${code}`;
    }
  }
  if (stem && stem !== 'placeholder') {
    return `${apiOrigin()}/static/players/${stem}.png`;
  }
  if (photo && /^https?:\/\//.test(photo)) {
    return photo.replace('://localhost', '://127.0.0.1');
  }
  if (photo && photo.indexOf('/assets/players/') === 0) {
    const s = fileStem(photo);
    if (s) return `${apiOrigin()}/static/players/${s}.png`;
  }
  return `${apiOrigin()}/static/players/placeholder.png`;
}

function playerPlaceholderUrl() {
  return `${apiOrigin()}/static/players/placeholder.png`;
}

module.exports = {
  apiOrigin,
  resolvePlayerPhoto,
  playerPlaceholderUrl
};
