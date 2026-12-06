const api = require('../../services/api/index');

function parseYmd(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
  if (!m) return null;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

function pad2(n) {
  return n < 10 ? `0${n}` : String(n);
}

function fmtMd(d) {
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

/** ISO 周：周一为一周起点（与赛历「同周报名」一致）。 */
function isoWeekMeta(d) {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const day = (x.getDay() + 6) % 7; // Mon=0
  x.setDate(x.getDate() - day);
  const weekStart = new Date(x);
  const weekEnd = new Date(x);
  weekEnd.setDate(weekEnd.getDate() + 6);
  const thu = new Date(weekStart);
  thu.setDate(thu.getDate() + 3);
  const yearStart = new Date(thu.getFullYear(), 0, 1);
  const week = Math.floor((thu - yearStart) / 86400000 / 7) + 1;
  const year = thu.getFullYear();
  return {
    weekKey: `${year}-W${pad2(week)}`,
    weekLabel: `${year}年第${week}周`,
    weekRange: `${fmtMd(weekStart)} – ${fmtMd(weekEnd)}`,
    weekStart
  };
}

function levelRank(level) {
  const lv = String(level || '').toUpperCase();
  if (lv === 'GS' || lv.includes('GRAND')) return 0;
  if (lv.includes('FINAL')) return 1;
  if (lv.includes('1000')) return 2;
  if (lv.includes('500')) return 3;
  if (lv.includes('250')) return 4;
  if (lv.includes('125')) return 5;
  return 6;
}

function buildWeekGroups(tournaments, tourFilter) {
  const filtered = (tournaments || []).filter((t) => t.tour === tourFilter);
  const map = new Map();
  filtered.forEach((t) => {
    // 优先丘网巡回赛周周一（weekStart），避免开赛日 ISO 周把迪拜和 IW 挤在一起
    const d = parseYmd(t.weekStart) || parseYmd(t.startDate);
    if (!d) return;
    const meta = isoWeekMeta(d);
    if (!map.has(meta.weekKey)) {
      map.set(meta.weekKey, {
        weekKey: meta.weekKey,
        weekLabel: meta.weekLabel,
        weekRange: meta.weekRange,
        weekStartMs: meta.weekStart.getTime(),
        events: []
      });
    }
    map.get(meta.weekKey).events.push({
      ...t,
      dateText: `${t.startDate || ''} ~ ${t.endDate || ''}`,
      metaText: [t.level, t.city, t.surface].filter(Boolean).join(' · '),
      finished: !!t.finished,
      hasBoard: !!t.hasBoard,
      playableId: t.playableId || '',
      myEntryId: t.myEntryId || '',
      registered: !!t.registered
    });
  });

  const groups = Array.from(map.values());
  groups.sort((a, b) => a.weekStartMs - b.weekStartMs);
  groups.forEach((g) => {
    g.events.sort((a, b) => {
      const lr = levelRank(a.level) - levelRank(b.level);
      if (lr !== 0) return lr;
      return String(a.startDate || '').localeCompare(String(b.startDate || ''));
    });
    // 周头日期用「本周赛事实际开赛/完赛」跨度，避免 ISO 周一～周日
    // 被误读成印第安维尔斯等站的赛事日期（如 3/1 开赛会落在 2/23–3/1 周）
    let minStart = null;
    let maxEnd = null;
    g.events.forEach((ev) => {
      const s = parseYmd(ev.startDate);
      const e = parseYmd(ev.endDate) || s;
      if (s && (!minStart || s < minStart)) minStart = s;
      if (e && (!maxEnd || e > maxEnd)) maxEnd = e;
    });
    g.weekRange =
      minStart && maxEnd ? `${fmtMd(minStart)} – ${fmtMd(maxEnd)}` : g.weekRange;
    g.countText = g.events.length > 1 ? `${g.events.length} 站同周` : '1 站';
  });
  return groups;
}

const SEASON_YEARS = [2026, 2025];
const SEASON_STORAGE_KEY = 'survivor_calendar_season';

function resolveSeason(raw) {
  const y = Number(raw);
  return SEASON_YEARS.includes(y) ? y : 2026;
}

function seasonCopy(season) {
  if (season < 2026) {
    return {
      seasonTitle: `${season} 赛季 · 全年`,
      seasonHint: '按开赛周分组。完赛站可查看选人轨迹。'
    };
  }
  return {
    seasonTitle: `${season} 赛季 · 已开设`,
    seasonHint: '按开赛周分组。进行中可进选人；完赛站看选人轨迹。'
  };
}

Page({
  data: {
    isMock: true,
    seasonTournaments: [],
    weekGroups: [],
    counts: { ATP: 0, WTA: 0, total: 0 },
    tourFilter: 'ATP',
    errorText: '',
    source: '',
    seasonYears: SEASON_YEARS,
    season: 2026,
    seasonTitle: '2026 赛季 · 已开设',
    seasonHint: '按开赛周分组。进行中可进选人；完赛站看选人轨迹。',
    emptyHint: ''
  },
  onLoad() {
    const season = resolveSeason(wx.getStorageSync(SEASON_STORAGE_KEY));
    this.setData({ season, ...seasonCopy(season) });
  },
  onShow() {
    this.load();
  },
  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh());
  },
  applyFilter() {
    const { seasonTournaments, tourFilter, season } = this.data;
    const weekGroups = buildWeekGroups(seasonTournaments, tourFilter);
    this.setData({
      weekGroups,
      emptyHint: weekGroups.length
        ? ''
        : `暂无 ${season} ${tourFilter} 赛事`
    });
  },
  load() {
    const season = resolveSeason(this.data.season);
    this.setData({ errorText: '', season, ...seasonCopy(season) });
    return api
      .getSeasonCalendar(season, false)
      .then((seasonRes) => {
        const seasonTournaments =
          (seasonRes.data && seasonRes.data.tournaments) || [];
        const counts = (seasonRes.data && seasonRes.data.counts) || {
          ATP: 0,
          WTA: 0,
          total: seasonTournaments.length
        };
        const isMock =
          api.isMock() || (seasonRes && seasonRes.source === 'mock-fallback');
        this.setData(
          {
            seasonTournaments,
            counts,
            isMock,
            source: (seasonRes && seasonRes.source) || '',
            errorText:
              seasonRes && seasonRes.source === 'mock-fallback'
                ? `后端连不上，已临时显示 Mock。${seasonRes.fallbackError || ''}`
                : ''
          },
          () => this.applyFilter()
        );
        if (!seasonTournaments.length && !isMock) {
          this.setData({
            errorText: `${season} 赛季赛历为空。请联系管理员抓取赛历。`
          });
        }
      })
      .catch((err) => {
        const msg = (err && err.message) || '赛历加载失败';
        this.setData({
          errorText: msg,
          seasonTournaments: [],
          weekGroups: [],
          emptyHint: ''
        });
        wx.showToast({ title: '赛历加载失败', icon: 'none' });
        console.error(err);
      });
  },
  onSeason(e) {
    const season = resolveSeason(e.currentTarget.dataset.season);
    if (season === this.data.season) return;
    try {
      wx.setStorageSync(SEASON_STORAGE_KEY, season);
    } catch (err) {
      console.warn(err);
    }
    this.setData({ season, ...seasonCopy(season) }, () => this.load());
  },
  onFilter(e) {
    const tour = e.currentTarget.dataset.tour;
    if (!tour || tour === this.data.tourFilter) return;
    this.setData({ tourFilter: tour }, () => this.applyFilter());
  },
  onTapEvent(e) {
    const ds = (e.currentTarget && e.currentTarget.dataset) || {};
    const finished = ds.finished === true || ds.finished === 'true';
    const hasBoard = ds.hasboard === true || ds.hasboard === 'true';
    const playable = ds.playable || '';
    const myEntryId = ds.myentryid || ds.entryid || '';
    if (!finished) {
      if (myEntryId) {
        wx.setStorageSync('survivor_active_entry_id', myEntryId);
        wx.navigateTo({ url: `/pages/pick/pick?entryId=${encodeURIComponent(myEntryId)}` });
        return;
      }
      if (playable) {
        wx.navigateTo({ url: `/pages/tournament/tournament?id=${encodeURIComponent(playable)}` });
        return;
      }
      wx.showToast({ title: '该站暂不可进入', icon: 'none' });
      return;
    }
    if (!hasBoard || !playable) {
      wx.showToast({ title: '该站尚未生成局内数据', icon: 'none' });
      return;
    }
    const q = `tournamentId=${encodeURIComponent(playable)}`;
    const extra = myEntryId ? `&entryId=${encodeURIComponent(myEntryId)}` : '';
    wx.navigateTo({
      url: `/pages/my-picks/my-picks?${q}${extra}`
    });
  },
  onRetry() {
    this.load();
  }
});
