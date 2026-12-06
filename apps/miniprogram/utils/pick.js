/**
 * 选人本地校验（与规则对齐的前端侧；后端 F4 会再校验一次）
 */
function findPlayer(matches, playerId) {
  for (let i = 0; i < matches.length; i += 1) {
    const m = matches[i];
    for (let j = 0; j < m.players.length; j += 1) {
      if (m.players[j].id === playerId) {
        return { match: m, player: m.players[j] };
      }
    }
  }
  return null;
}

function validatePick({ matches, consumedPlayerIds, main, alt, requireMain }) {
  const consumed = new Set(consumedPlayerIds || []);
  if (requireMain !== false && (!main || !main.playerId)) {
    return { ok: false, message: '请先选择主选球员' };
  }
  if (main && main.playerId) {
    if (consumed.has(main.playerId)) {
      return { ok: false, message: '主选球员已在消耗池中' };
    }
    const hit = findPlayer(matches, main.playerId);
    if (!hit) return { ok: false, message: '主选不在今日赛程中' };
    if (hit.match.id !== main.matchId) {
      return { ok: false, message: '主选比赛与球员不匹配' };
    }
  }
  if (alt && alt.playerId) {
    if (consumed.has(alt.playerId)) {
      return { ok: false, message: '备选球员已在消耗池中' };
    }
    const hit = findPlayer(matches, alt.playerId);
    if (!hit) return { ok: false, message: '备选不在今日赛程中' };
    if (hit.match.id !== alt.matchId) {
      return { ok: false, message: '备选比赛与球员不匹配' };
    }
    if (main && main.matchId && alt.matchId === main.matchId) {
      return { ok: false, message: '备选须与主选为不同场比赛' };
    }
    if (main && main.playerId && alt.playerId === main.playerId) {
      return { ok: false, message: '备选不能与主选为同一人' };
    }
  }
  return { ok: true };
}

module.exports = {
  findPlayer,
  validatePick
};
