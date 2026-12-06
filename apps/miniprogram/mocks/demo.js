/**
 * Mock 数据：赛历时段 + 赛事详情 + 选人场次。
 * 字段形状贴近后续真实 API DTO。
 */
module.exports = {
  slot: {
    id: 'slot-2026-w32',
    label: '加拿大公开赛周',
    note: '可报名示意站：ATP 蒙特利尔 + WTA 多伦多（Mock/Seed，非官网实时）',
    registerHint: '同周 ATP / WTA 各可报名一站'
  },
  tournaments: [
    {
      id: 't-montreal-1000',
      name: '蒙特利尔',
      tour: 'ATP',
      level: '1000',
      city: 'Montreal',
      surface: '硬地',
      capacity: 96,
      status: 'open',
      statusLabel: '报名中',
      startDate: '2026-08-07',
      endDate: '2026-08-16',
      days: 7,
      byeN: 4,
      entryCount: 128,
      candidateCapacity: 96,
      acceptReassignDefault: true,
      scoreLadder: [0, 10, 25, 50, 90, 160, 280, 500],
      prizeLadder: [0, 100, 200, 400, 800, 1500, 2800, 5000],
      dayTimeline: [
        { t: 1, date: '2026-08-07', roundLabel: 'R128', S: 10, P: 100, note: '含玩家轮空日可能' },
        { t: 2, date: '2026-08-08', roundLabel: 'R64', S: 25, P: 200, note: '' },
        { t: 3, date: '2026-08-09', roundLabel: 'R32', S: 50, P: 400, note: '当前 Mock 选人日' },
        { t: 4, date: '2026-08-11', roundLabel: 'R16', S: 90, P: 800, note: '' },
        { t: 5, date: '2026-08-13', roundLabel: 'QF', S: 160, P: 1500, note: '复活卡可用至本轮对应日' },
        { t: 6, date: '2026-08-14', roundLabel: 'SF', S: 280, P: 2800, note: '不可使用复活卡' },
        { t: 7, date: '2026-08-16', roundLabel: 'F', S: 500, P: 5000, note: '不可使用复活卡' }
      ],
      blurb: 'ATP 1000。候选容量内自动入围正赛；容量外可选择服从调剂（同性别线）。'
    },
    {
      id: 't-toronto-1000',
      name: '多伦多',
      tour: 'WTA',
      level: '1000',
      city: 'Toronto',
      surface: '硬地',
      capacity: 96,
      status: 'open',
      statusLabel: '报名中',
      startDate: '2026-08-07',
      endDate: '2026-08-16',
      days: 7,
      byeN: 2,
      entryCount: 110,
      candidateCapacity: 90,
      acceptReassignDefault: true,
      scoreLadder: [0, 10, 25, 50, 90, 160, 280, 500],
      prizeLadder: [0, 80, 160, 320, 640, 1200, 2200, 4000],
      dayTimeline: [
        { t: 1, date: '2026-08-07', roundLabel: 'R128', S: 10, P: 80, note: '' },
        { t: 2, date: '2026-08-08', roundLabel: 'R64', S: 25, P: 160, note: '' },
        { t: 3, date: '2026-08-09', roundLabel: 'R32', S: 50, P: 320, note: '' },
        { t: 4, date: '2026-08-11', roundLabel: 'R16', S: 90, P: 640, note: '' },
        { t: 5, date: '2026-08-13', roundLabel: 'QF', S: 160, P: 1200, note: '' },
        { t: 6, date: '2026-08-14', roundLabel: 'SF', S: 280, P: 2200, note: '' },
        { t: 7, date: '2026-08-16', roundLabel: 'F', S: 500, P: 4000, note: '' }
      ],
      blurb: 'WTA 1000 合赛周示意。与蒙特利尔同属一时段；男子线与女子线报名名额分开计算。'
    }
  ],
  activeEntry: {
    id: 'entry-demo-1',
    tournamentId: 't-montreal-1000',
    tournamentName: '蒙特利尔',
    draw: 'main',
    status: 'alive',
    dayIndex: 2,
    hasByeDay1: false,
    reviveUsed: false
  },
  consumedPlayerIds: ['p-sinner'],
  /** 消耗池展示用（含当日未出战的已消耗球员） */
  consumedPlayers: [
    { id: 'p-sinner', name: '辛纳', note: '此前比赛日已消耗（Mock）', photo: '/assets/players/p-sinner.png' }
  ],
  /** 内存中的当日选择（Mock 提交后写入；本地缓存可恢复） */
  currentPick: null,
  wallet: 500,
  reviveCards: [
    {
      id: 'rc-mock',
      label: '{1000}_{QF}_{0.8}',
      level: 1000,
      maxRound: 'QF',
      eta: 0.8,
      status: 'available'
    }
  ],
  matchDay: {
    tournamentId: 't-montreal-1000',
    dayIndex: 2,
    localDate: '2026-08-10',
    roundLabel: 'R32',
    matches: [
      {
        id: 'm-1',
        court: '中心场',
        status: 'scheduled',
        startHint: '未开赛',
        players: [
          { id: 'p-alcaraz', name: '阿尔卡拉斯', rank: 2, photo: '/assets/players/p-alcaraz.png' },
          { id: 'p-ruud', name: '鲁德', rank: 8, photo: '/assets/players/p-ruud.png' }
        ]
      },
      {
        id: 'm-2',
        court: '1 号场',
        status: 'scheduled',
        startHint: '未开赛',
        players: [
          { id: 'p-sinner', name: '辛纳', rank: 1, photo: '/assets/players/p-sinner.png' },
          { id: 'p-fritz', name: '弗里茨', rank: 5, photo: '/assets/players/p-fritz.png' }
        ]
      },
      {
        id: 'm-3',
        court: '2 号场',
        status: 'scheduled',
        startHint: '未开赛',
        players: [
          { id: 'p-med', name: '梅德韦杰夫', rank: 6, photo: '/assets/players/p-med.png' },
          { id: 'p-zverev', name: '兹韦列夫', rank: 3, photo: '/assets/players/p-zverev.png' }
        ]
      }
    ]
  },
  rulesSummary: [
    {
      title: '核心玩法',
      lines: [
        '每个比赛日从当日出赛场次中选一名主选球员；获胜则幸存，输球则出局。',
        '本站得分按存活到的最后一日积分结算。',
        '赛历跟随 ATP/WTA 官方赛程（含跨两周大满贯等）。'
      ]
    },
    {
      title: '选人与消耗',
      lines: [
        '选择是（比赛，球员）pair；可另交一场备选。',
        '主选幸存后该球员进消耗池，本站不可再选。',
        '备选未启动不消耗；启动并幸存后进消耗池。',
        '官网比分板显示比赛开始后不可再改对应选择。'
      ]
    },
    {
      title: '备选与退赛',
      lines: [
        '主选赛前或第一盘内退赛：自动启用备选。',
        '对手赛前退赛且不换人：主选直接获胜；换新对手时可声明是否切备选。'
      ]
    },
    {
      title: '当前版本',
      lines: [
        'F2：今日选人可点选主选/备选，Mock 提交与校验已可用。',
        '真实锁选、登录与 API 将在 F3/F4 接入。'
      ]
    }
  ]
};
