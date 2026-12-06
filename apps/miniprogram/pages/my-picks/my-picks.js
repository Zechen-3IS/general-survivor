const api = require('../../services/api/index');
const { getUser } = require('../../utils/auth');
const { resolvePlayerPhoto, apiOrigin } = require('../../utils/photo');

function formatTrail(timeline) {
  return (timeline || [])
    .filter((cell) => cell.pick || cell.result)
    .map((cell) => {
      const result = cell.result || null;
      const pick = cell.pick || null;
      const outcome = result ? result.outcome : '';
      const name =
        (pick && (pick.playerName || pick.playerId)) ||
        (result && result.playerName) ||
        '';
      let mark = '—';
      let markClass = 'pick--empty';
      if (outcome === 'survived' || outcome === 'revived') {
        mark = outcome === 'revived' ? '复活' : '幸存';
        markClass = 'pick--ok';
      } else if (outcome === 'eliminated') {
        mark = '出局';
        markClass = 'pick--out';
      } else if (name) {
        mark = '未结算';
        markClass = 'pick--muted';
      }
      return {
        dayIndex: cell.dayIndex,
        dayLabel: cell.dayLabel || `D${cell.dayIndex}`,
        roundLabel: cell.roundLabel || '',
        localDate: cell.localDate || '',
        playerName: name || '未选',
        photo: resolvePlayerPhoto(pick || { playerName: name }),
        mark,
        markClass,
        message: (result && result.message) || '',
        points: result ? result.points : null
      };
    });
}

Page({
  data: {
    loading: true,
    error: '',
    nickname: '',
    tournamentId: '',
    tournament: {},
    entry: {},
    pickTrail: [],
    consumedPlayers: [],
    emptyHint: '',
    notEntered: false
  },

  onLoad(query) {
    const tournamentId = (query && query.tournamentId) || '';
    const entryId = (query && query.entryId) || '';
    this._tournamentId = tournamentId;
    this._entryId = entryId;
    this.setData({ tournamentId });
    this.load();
  },

  load() {
    const u = getUser() || {};
    this.setData({ loading: true, error: '', nickname: u.nickname || '', emptyHint: '', notEntered: false });
    api
      .getPickHistory(this._entryId || undefined, this._tournamentId || undefined)
      .then((res) => {
        const d = res.data || {};
        const entry = d.entry || {};
        const tournament = d.tournament || {
          id: entry.tournamentId,
          name: entry.tournamentName
        };
        const trail = formatTrail(d.timeline);
        const consumed = (d.consumedPlayers || []).map((p) => ({
          ...p,
          photo: resolvePlayerPhoto(p)
        }));
        let emptyHint = '';
        if (!trail.length) {
          emptyHint = entry.id
            ? '本站尚无选人/结算记录（可能未开赛或未选人）'
            : '本站暂无选人记录';
        }
        this.setData({
          loading: false,
          error: '',
          notEntered: false,
          viewer: d.viewer || {},
          nickname: (d.viewer && d.viewer.nickname) || u.nickname || '',
          entry,
          tournament,
          tournamentId: tournament.id || this._tournamentId,
          pickTrail: trail,
          consumedPlayers: consumed,
          emptyHint
        });
        if (tournament.name) {
          wx.setNavigationBarTitle({ title: `${tournament.name} · 我的选人` });
        }
      })
      .catch((err) => {
        const msg = (err && err.message) || '加载失败';
        const notEntered = /未报名|无选人/.test(msg);
        const apply = (tournament) => {
          this.setData({
            loading: false,
            error: notEntered ? '' : msg,
            notEntered,
            entry: {},
            tournament: tournament || { id: this._tournamentId, name: '' },
            tournamentId: (tournament && tournament.id) || this._tournamentId,
            pickTrail: [],
            consumedPlayers: [],
            emptyHint: notEntered ? '你未报名本站' : msg
          });
          if (notEntered) {
            wx.setNavigationBarTitle({
              title: `${(tournament && (tournament.nameZh || tournament.name)) || '本站'} · 未参赛`
            });
          }
        };
        if (notEntered && this._tournamentId) {
          api
            .getTournament(this._tournamentId)
            .then((res) => apply(res.data || {}))
            .catch(() => apply(null));
          return;
        }
        apply(null);
      });
  },

  goBoard() {
    const id = this.data.tournamentId || this._tournamentId;
    if (!id) return;
    wx.navigateTo({
      url: `/pages/tournament-board/tournament-board?id=${encodeURIComponent(id)}`
    });
  },

  onAvatarError(e) {
    const idx = Number(e.currentTarget.dataset.index);
    const kind = e.currentTarget.dataset.kind || 'trail';
    if (Number.isNaN(idx) || idx < 0) return;
    const key = kind === 'consumed' ? 'consumedPlayers' : 'pickTrail';
    const list = (this.data[key] || []).slice();
    const row = list[idx];
    if (!row) return;
    const fallback = `${apiOrigin()}/static/players/placeholder.png`;
    if (row.photo === fallback) return;
    list[idx] = { ...row, photo: fallback };
    this.setData({ [key]: list });
  },

  onRetry() {
    this.load();
  }
});
