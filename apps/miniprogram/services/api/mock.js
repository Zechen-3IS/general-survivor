const data = require('../../mocks/demo');
const { validatePick, findPlayer } = require('../../utils/pick');
const { enrichCards } = require('../../utils/reviveCard');

const PICK_STORAGE_KEY = 'survivor_mock_pick_v1';

const SHOP_CATALOG = [
  { id: 'sku-qual-q2', level: 250, maxRound: 'Q2', price: 5000 },
  { id: 'sku-250-qf', level: 250, maxRound: 'QF', price: 10000 },
  { id: 'sku-500-qf', level: 500, maxRound: 'QF', price: 20000 },
  { id: 'sku-1000-qf', level: 1000, maxRound: 'QF', price: 50000 },
  { id: 'sku-gs-qf', level: 2000, maxRound: 'QF', price: 100000 }
];

function ok(payload) {
  return Promise.resolve({ ok: true, source: 'mock', data: payload });
}

function fail(message) {
  return Promise.resolve({ ok: false, source: 'mock', message, data: null });
}

function enrichPick(pick) {
  if (!pick) return null;
  const matches = data.matchDay.matches || [];
  const mainHit = pick.main && pick.main.playerId ? findPlayer(matches, pick.main.playerId) : null;
  const altHit = pick.alt && pick.alt.playerId ? findPlayer(matches, pick.alt.playerId) : null;
  return {
    ...pick,
    mainLabel: mainHit ? mainHit.player.name : '',
    altLabel: altHit ? altHit.player.name : ''
  };
}

function readStoredPick() {
  try {
    const raw = wx.getStorageSync(PICK_STORAGE_KEY);
    if (raw && raw.entryId === data.activeEntry.id) {
      data.currentPick = raw;
    }
  } catch (e) {
    // ignore
  }
}

function writeStoredPick(pick) {
  try {
    if (pick) {
      wx.setStorageSync(PICK_STORAGE_KEY, pick);
    } else {
      wx.removeStorageSync(PICK_STORAGE_KEY);
    }
  } catch (e) {
    // ignore
  }
}

readStoredPick();

module.exports = {
  getHome() {
    return ok({
      slot: data.slot,
      tournaments: data.tournaments,
      activeEntry: data.activeEntry,
      activeEntries: [data.activeEntry]
    });
  },
  getCalendar() {
    return ok({
      slot: data.slot,
      tournaments: data.tournaments,
      activeEntry: data.activeEntry,
      activeEntries: [data.activeEntry]
    });
  },
  getTournament(id) {
    const t = data.tournaments.find((x) => x.id === id) || data.tournaments[0];
    const active = data.activeEntry && data.activeEntry.tournamentId === t.id;
    return ok({
      ...t,
      slot: data.slot,
      isActiveEntry: !!active,
      activeEntry: active ? data.activeEntry : null
    });
  },
  getMatchDay(entryId) {
    readStoredPick();
    if (entryId && data.activeEntry && data.activeEntry.id !== entryId) {
      // Mock 仅有一条对局；忽略未知 id
    }
    return ok({
      entry: data.activeEntry,
      entryOptions: data.activeEntry ? [data.activeEntry] : [],
      matchDay: data.matchDay,
      consumedPlayerIds: data.consumedPlayerIds,
      consumedPlayers: data.consumedPlayers || [],
      currentPick: enrichPick(data.currentPick),
      live: {
        enabled: true,
        pollIntervalMs: 20000,
        lastSyncedAt: Date.now(),
        inProgress: 0,
        scheduled: (data.matchDay.matches || []).length,
        finished: 0,
        roundLabel: data.matchDay.roundLabel || '',
        sameAsPickDay: true,
        matches: []
      }
    });
  },
  getTournamentLive(id) {
    const matches = (data.matchDay.matches || []).map((m) => ({
      ...m,
      statusText:
        m.status === 'finished' ? '完赛' : m.status === 'in_progress' ? '比赛中' : '未开赛',
      startAtText: m.startHint || '',
      scoreText: m.scoreText || ''
    }));
    return ok({
      tournamentId: id || (data.activeEntry && data.activeEntry.tournamentId),
      name: (data.activeEntry && data.activeEntry.tournamentName) || 'Mock 站',
      live: true,
      pollIntervalMs: 20000,
      lastSyncedAt: Date.now(),
      currentDay: {
        dayIndex: data.matchDay.dayIndex,
        roundLabel: data.matchDay.roundLabel
      },
      matches,
      inProgress: matches.filter((m) => m.status === 'in_progress').length,
      finished: matches.filter((m) => m.status === 'finished').length,
      scheduled: matches.filter((m) => m.status === 'scheduled').length
    });
  },
  submitPick(payload) {
    if (data.currentPick && data.currentPick.locked) {
      return fail('已锁选，不可修改');
    }
    const matches = data.matchDay.matches || [];
    const check = validatePick({
      matches,
      consumedPlayerIds: data.consumedPlayerIds,
      main: payload.main,
      alt: payload.alt,
      requireMain: true
    });
    if (!check.ok) {
      return fail(check.message);
    }
    const pick = {
      entryId: data.activeEntry.id,
      dayIndex: data.matchDay.dayIndex,
      main: payload.main,
      alt: payload.alt && payload.alt.playerId ? payload.alt : null,
      useAltOnOpponentChange: !!(payload.alt && payload.alt.playerId && payload.useAltOnOpponentChange),
      submittedAt: Date.now(),
      locked: !!(data.currentPick && data.currentPick.locked)
    };
    data.currentPick = pick;
    writeStoredPick(pick);
    return ok(enrichPick(pick));
  },
  clearPick() {
    if (data.currentPick && data.currentPick.locked) {
      return fail('已锁选，不可清空');
    }
    data.currentPick = null;
    writeStoredPick(null);
    return ok({ cleared: true });
  },
  registerTournament(tournamentId, acceptReassign) {
    const t = data.tournaments.find((x) => x.id === tournamentId);
    if (!t) return fail('赛事不存在');
    data.activeEntry = {
      id: 'entry-mock-' + tournamentId,
      tournamentId: t.id,
      tournamentName: t.name,
      draw: 'main',
      status: 'alive',
      dayIndex: 2,
      hasByeDay1: false,
      reviveUsed: false,
      tour: t.tour,
      acceptReassign: acceptReassign !== false
    };
    return ok({ entry: data.activeEntry, message: '报名成功（Mock）' });
  },
  withdrawTournament(tournamentId) {
    if (data.activeEntry && data.activeEntry.tournamentId === tournamentId) {
      data.activeEntry = null;
    }
    return ok({ ok: true });
  },
  listMyEntries() {
    return ok({ entries: data.activeEntry ? [data.activeEntry] : [] });
  },
  lockMatch(matchId) {
    if (data.currentPick && (data.currentPick.main.matchId === matchId || (data.currentPick.alt && data.currentPick.alt.matchId === matchId))) {
      data.currentPick.locked = true;
      writeStoredPick(data.currentPick);
    }
    const m = (data.matchDay.matches || []).find((x) => x.id === matchId);
    if (m) {
      m.status = 'in_progress';
      m.startHint = '比赛中（已开赛）';
    }
    return ok({ ok: true, lockedPicks: 1, message: 'Mock 已锁选' });
  },
  unlockMatch(matchId) {
    if (data.currentPick) {
      data.currentPick.locked = false;
      writeStoredPick(data.currentPick);
    }
    const m = (data.matchDay.matches || []).find((x) => x.id === matchId);
    if (m) {
      m.status = 'scheduled';
      m.startHint = '未开赛';
      m.winnerPlayerId = null;
      m.scoreText = '';
    }
    return ok({ ok: true });
  },
  syncScores() {
    return this.applyFixture('finish-m1-a');
  },
  applyFixture(scenario) {
    const m1 = (data.matchDay.matches || []).find((x) => x.id === 'm-1');
    if (!m1) {
      return ok({ ok: true, scenario, message: '无 m-1', settled: [] });
    }
    if (scenario === 'start-m1' || scenario === 'demo-day') {
      m1.status = scenario === 'demo-day' ? 'finished' : 'in_progress';
      m1.startHint = scenario === 'demo-day' ? '已完赛' : '比赛中（fixture）';
      if (scenario === 'demo-day') {
        m1.winnerPlayerId = 'p-alcaraz';
        m1.scoreText = '6-3 6-4';
      }
    }
    if (scenario === 'finish-m1-a' || scenario === 'finish-m1-b') {
      m1.status = 'finished';
      m1.startHint = '已完赛';
      m1.winnerPlayerId = scenario === 'finish-m1-a' ? 'p-alcaraz' : 'p-ruud';
      m1.scoreText = scenario === 'finish-m1-a' ? '6-4 7-5' : '3-6 6-3 6-4';
    }
    if (scenario === 'reset-m1') {
      m1.status = 'scheduled';
      m1.startHint = '未开赛';
      m1.winnerPlayerId = null;
      m1.scoreText = '';
    }
    if (data.currentPick && data.currentPick.main && data.currentPick.main.matchId === 'm-1') {
      data.currentPick.locked = m1.status !== 'scheduled';
      writeStoredPick(data.currentPick);
    }
    const settled = [];
    if (m1.status === 'finished' && data.currentPick && data.currentPick.main) {
      const won = data.currentPick.main.playerId === m1.winnerPlayerId;
      settled.push({
        entryId: data.activeEntry && data.activeEntry.id,
        outcome: won ? 'survived' : 'eliminated',
        message: won ? 'Mock：主选获胜幸存' : 'Mock：主选落败出局'
      });
      data.lastDayResults = settled.map((s) => ({
        ...s,
        tournamentName: data.activeEntry && data.activeEntry.tournamentName,
        dayIndex: data.matchDay.dayIndex,
        points: won ? 45 : 10,
        effectivePlayerName: m1.winnerPlayerId,
        settledAt: Date.now()
      }));
    }
    return ok({
      ok: true,
      scenario,
      settled,
      message: `Mock fixture「${scenario}」`
    });
  },
  overrideMatch(payload) {
    return this.applyFixture(
      payload && payload.status === 'finished' && payload.winnerSide === 'b'
        ? 'finish-m1-b'
        : 'finish-m1-a'
    );
  },
  getSourcesStatus() {
    return ok({
      official: { ok: false, error: 'Mock 占位' },
      live_tennis: { ok: false, error: 'Mock 占位' },
      fixture: { ok: true, scenarios: ['demo-day', 'start-m1', 'finish-m1-a', 'finish-m1-b', 'reset-m1'] }
    });
  },
  getRulesSummary() {
    return ok(data.rulesSummary);
  },
  getRankPlaceholder() {
    return this.getTournamentRank();
  },
  getTournamentRank() {
    return ok({
      title: '蒙特利尔 · 本站榜',
      note: 'Mock 排行',
      rows: data.activeEntry
        ? [
            {
              rank: 1,
              nickname: '访客（Mock）',
              status: data.activeEntry.status,
              points: 25,
              dayIndex: data.activeEntry.dayIndex,
              reviveUsed: false
            }
          ]
        : []
    });
  },
  getSeasonRank(tour, mode) {
    const t = (tour || 'ATP').toUpperCase();
    const m = String(mode || 'world').toLowerCase() === 'champion' ? 'champion' : 'world';
    const title = m === 'champion' ? `冠军排名 · ${t} · 2026` : `世界排名 · ${t}`;
    return ok({
      title,
      tour: t,
      mode: m,
      note:
        m === 'champion'
          ? `Mock：${t} 当年度冠军排名示意`
          : `Mock：${t} 滚动 52 周世界排名示意`,
      asOf: '2026-08-15',
      windowStart: m === 'champion' ? '2026-01-01' : '2025-08-16',
      rows: [
        {
          rank: 1,
          userId: 1,
          nickname: '访客（Mock）',
          points: t === 'WTA' ? 18 : 25,
          countedCount: 1,
          tour: t,
          mode: m
        }
      ]
    });
  },
  getSeasonUserDetail(userId, tour, mode) {
    const t = (tour || 'ATP').toUpperCase();
    const m = String(mode || 'world').toLowerCase() === 'champion' ? 'champion' : 'world';
    return ok({
      userId: userId || 1,
      nickname: '访客（Mock）',
      tour: t,
      mode: m,
      title: m === 'champion' ? `冠军排名 · ${t}` : `世界排名 · ${t}`,
      rank: 1,
      points: t === 'WTA' ? 18 : 25,
      countedCount: 2,
      droppedCount: 1,
      asOf: '2026-08-15',
      windowStart: m === 'champion' ? '2026-01-01' : '2025-08-16',
      counted: [
        {
          key: t === 'WTA' ? 't-toronto-1000' : 't-montreal-1000',
          name: t === 'WTA' ? '多伦多' : '蒙特利尔',
          tour: t,
          level: '1000',
          points: t === 'WTA' ? 18 : 25,
          reasonLabel: '其余最高分填补',
          status: 'eliminated',
          draw: 'main',
          dayIndex: 3,
          endDate: '2026-08-16'
        },
        {
          key: 'gs-zero',
          name: '澳网',
          tour: t,
          level: 'GS',
          points: 0,
          reasonLabel: '大满贯强制计 0（未报名）',
          forceZero: true,
          status: '',
          draw: '',
          dayIndex: null,
          endDate: '2026-01-26'
        }
      ],
      dropped: [
        {
          key: 'dropped-1',
          name: '某站',
          tour: t,
          level: '250',
          points: 3,
          reasonLabel: m === 'world' ? '已被同站新一届替换' : '未计入总榜',
          status: 'eliminated',
          draw: 'main',
          dayIndex: 2,
          endDate: '2026-05-01'
        }
      ]
    });
  },
  getInventory() {
    return ok({
      wallet: data.wallet != null ? data.wallet : 500,
      reviveCards: data.reviveCards || [
        {
          id: 'rc-mock',
          label: '{1000}_{QF}_{0.8}',
          level: 1000,
          maxRound: 'QF',
          eta: 0.8,
          status: 'available'
        }
      ],
      availableCount: 1
    });
  },
  getReviveShop() {
    const wallet = data.wallet != null ? data.wallet : 500;
    data.wallet = wallet;
    const items = enrichCards(
      SHOP_CATALOG.map((s) => ({
        ...s,
        skuId: s.id,
        label: `{${s.level}}_{${s.maxRound}}_{0.8}`,
        status: 'for_sale',
        affordable: wallet >= s.price
      }))
    );
    return ok({
      wallet,
      currency: '虚拟币',
      note: '用赛事奖金兑换的虚拟币购买；按赛事级别选购，向下兼容。',
      items
    });
  },
  buyReviveCard(skuId) {
    const sku = SHOP_CATALOG.find((x) => x.id === skuId);
    if (!sku) return fail('商品不存在');
    if (data.wallet == null) data.wallet = 500;
    if (data.wallet < sku.price) return fail('虚拟币不足');
    data.wallet -= sku.price;
    if (!data.reviveCards) {
      data.reviveCards = [];
    }
    const card = {
      id: `rc-bought-${Date.now()}`,
      label: `{${sku.level}}_{${sku.maxRound}}_{0.8}`,
      level: sku.level,
      maxRound: sku.maxRound,
      eta: 0.8,
      status: 'available'
    };
    data.reviveCards.unshift(card);
    const enriched = enrichCards([card])[0];
    return ok({
      ok: true,
      message: `已购买 ${enriched.title}，花费 ${sku.price} 虚拟币`,
      wallet: data.wallet,
      card,
      spent: sku.price
    });
  },
  getReviveEligibility() {
    return ok({
      ok: true,
      reason: '',
      usableCards: enrichCards([
        { id: 'rc-mock', label: '{1000}_{QF}_{0.8}', eta: 0.8, level: 1000, maxRound: 'QF' }
      ]),
      autoPick: { playerName: '兹韦列夫', rank: 3, playerId: 'p-zverev', matchId: 'm-3' }
    });
  },
  useRevive() {
    return ok({
      ok: true,
      message: 'Mock 复活成功：代选兹韦列夫',
      autoPick: { playerName: '兹韦列夫', rank: 3 }
    });
  },
  grantReviveCard() {
    return ok({
      ok: true,
      card: enrichCards([
        { id: 'rc-mock-2', label: '{1000}_{QF}_{0.8}', level: 1000, maxRound: 'QF', eta: 0.8, status: 'available' }
      ])[0]
    });
  },
  getSeasonCalendar(season) {
    const y = Number(season) || 2026;
    return ok({
      season: y,
      openedOnly: true,
      counts: { ATP: 4, WTA: 2, total: 6 },
      tournaments: [
        {
          id: 'm1',
          externalId: 'mock-ao',
          tour: 'ATP',
          name: 'Australian Open',
          nameZh: '澳网',
          level: 'GS',
          city: '',
          surface: 'Hard',
          startDate: '2026-01-11',
          endDate: '2026-02-02',
          source: 'mock'
        },
        {
          id: 'm2a',
          externalId: 'mock-wash',
          tour: 'ATP',
          name: 'Washington',
          nameZh: '华盛顿',
          level: '500',
          city: 'Washington',
          surface: 'Hard',
          startDate: '2026-08-02',
          endDate: '2026-08-09',
          source: 'mock'
        },
        {
          id: 'm2b',
          externalId: 'mock-los',
          tour: 'ATP',
          name: 'Los Cabos',
          nameZh: '洛斯卡沃斯',
          level: '250',
          city: 'Los Cabos',
          surface: 'Hard',
          startDate: '2026-08-02',
          endDate: '2026-08-09',
          source: 'mock'
        },
        {
          id: 'm3',
          externalId: 'mock-cin',
          tour: 'ATP',
          name: 'Cincinnati Open',
          nameZh: '辛辛那提',
          level: '1000',
          surface: 'Hard',
          startDate: '2026-08-11',
          endDate: '2026-08-17',
          source: 'mock',
          playableId: 'sim-2026-atp-mock-cin',
          hasBoard: true,
          finished: true
        },
        {
          id: 'm4',
          externalId: 'mock-tor',
          tour: 'WTA',
          name: 'Toronto',
          nameZh: '多伦多',
          level: '1000',
          city: 'Toronto',
          surface: 'Hard',
          startDate: '2026-08-02',
          endDate: '2026-08-13',
          source: 'mock'
        },
        {
          id: 'm5',
          externalId: 'mock-cin-w',
          tour: 'WTA',
          name: 'Cincinnati',
          nameZh: '辛辛那提',
          level: '1000',
          city: 'Cincinnati',
          surface: 'Hard',
          startDate: '2026-08-11',
          endDate: '2026-08-17',
          source: 'mock'
        }
      ]
    });
  },
  getTournamentBoard(id) {
    return ok({
      tournament: {
        id: id || 'sim-mock',
        name: '辛辛那提',
        tour: 'ATP',
        level: '1000',
        startDate: '2026-08-11',
        endDate: '2026-08-17',
        finished: true
      },
      note: 'Mock：模拟玩家按示意赛果结算',
      matches: [
        {
          id: 'm1',
          dayIndex: 1,
          roundHint: 'R64',
          playerA: 'Alcaraz',
          playerB: 'Guest',
          winner: 'Alcaraz',
          status: 'finished',
          scoreText: 'Final'
        }
      ],
      board: [
        {
          rank: 1,
          entryId: 'e1',
          userId: 1,
          nickname: '访客（Mock）',
          status: 'alive',
          points: 500,
          dayIndex: 7,
          timeline: [
            {
              dayIndex: 1,
              roundLabel: 'R64',
              localDate: '2026-08-11',
              pick: { playerName: 'Alcaraz' },
              result: { outcome: 'survived', message: 'D1 选中 Alcaraz 获胜', points: 30 }
            },
            {
              dayIndex: 2,
              roundLabel: 'R32',
              localDate: '2026-08-12',
              pick: { playerName: 'Sinner' },
              result: { outcome: 'survived', message: 'D2 选中 Sinner 获胜', points: 50 }
            }
          ]
        },
        {
          rank: 2,
          entryId: 'e2',
          userId: 2,
          nickname: '旧纳02',
          status: 'eliminated',
          points: 30,
          dayIndex: 2,
          timeline: [
            {
              dayIndex: 1,
              roundLabel: 'R64',
              localDate: '2026-08-11',
              pick: { playerName: 'Alcaraz' },
              result: { outcome: 'survived', message: 'D1 选中 Alcaraz 获胜', points: 30 }
            },
            {
              dayIndex: 2,
              roundLabel: 'R32',
              localDate: '2026-08-12',
              pick: { playerName: 'Guest' },
              result: { outcome: 'eliminated', message: 'D2 选中 Guest 告负出局', points: 30 }
            }
          ]
        }
      ]
    });
  },
  crawlSeasonCalendar() {
    return this.getSeasonCalendar();
  },
  getMinePlaceholder() {
    if (data.wallet == null) data.wallet = 500;
    if (!data.reviveCards) {
      data.reviveCards = [
        {
          id: 'rc-mock',
          label: '{1000}_{QF}_{0.8}',
          status: 'available',
          eta: 0.8,
          level: 1000,
          maxRound: 'QF'
        }
      ];
    }
    return ok({
      nickname: '访客（Mock）',
      userId: 1,
      entry: data.activeEntry || null,
      entries: data.activeEntry ? [data.activeEntry] : [],
      eliminatedEntries: [],
      dayResults: data.lastDayResults || [],
      wallet: data.wallet,
      reviveCards: data.reviveCards,
      reviveCardCount: data.reviveCards.filter((c) => c.status === 'available').length,
      isSimPlayer: false
    });
  },
  getPickHistory(entryId, tournamentId) {
    const entry = data.activeEntry || null;
    return ok({
      viewer: { userId: 1, nickname: '访客（Mock）', isSimPlayer: false },
      entry: entry
        ? { ...entry, tournamentPoints: 0, tournamentPrize: 0 }
        : {
            id: entryId || 'entry-mock',
            tournamentId: tournamentId || 't-mock',
            tournamentName: 'Mock 站',
            status: 'eliminated'
          },
      tournament: {
        id: tournamentId || (entry && entry.tournamentId) || 't-mock',
        name: (entry && entry.tournamentName) || 'Mock 站',
        finished: true
      },
      entryOptions: entry ? [entry] : [],
      timeline: [],
      consumedPlayers: [],
      readOnly: true
    });
  }
};
