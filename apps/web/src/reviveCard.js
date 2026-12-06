function isQualRound(maxRound) {
  const lab = String(maxRound || '').trim().toUpperCase();
  if (!lab) return false;
  if (['R128', 'R64', 'R32', 'R16', 'QF', 'SF', 'F'].includes(lab)) return false;
  if (['Q1', 'Q2', 'Q3', 'Q4', 'QUALIFY', 'QUAL'].includes(lab)) return true;
  if (lab.includes('QUAL')) return true;
  return lab.startsWith('Q') && lab !== 'QF';
}

function cardKind(level, maxRound) {
  if (isQualRound(maxRound)) return 'qual';
  const n = Number(level) || 0;
  if (n >= 2000) return 'gs';
  if (n >= 1000) return 'masters';
  if (n >= 500) return '500';
  return '250';
}

const BASE = import.meta.env.BASE_URL || '/';
const CARD_ART = {
  gs: `${BASE}assets/revive-cards/revive-gs.png`,
  masters: `${BASE}assets/revive-cards/revive-masters.png`,
  '500': `${BASE}assets/revive-cards/revive-500.png`,
  '250': `${BASE}assets/revive-cards/revive-250.png`,
  qual: `${BASE}assets/revive-cards/revive-qual.png`,
};

export function imageOf(level, maxRound) {
  return CARD_ART[cardKind(level, maxRound)] || CARD_ART['250'];
}

export function titleOf(level, maxRound) {
  const kind = cardKind(level, maxRound);
  return {
    qual: '资格赛复活卡',
    gs: '大满贯复活卡',
    masters: '大师赛复活卡',
    '500': '500赛复活卡',
    '250': '250赛复活卡',
  }[kind];
}

export function accentOf(level, maxRound) {
  const tier = cardKind(level, maxRound);
  return {
    gs: '#7c3aed',
    masters: '#c9a227',
    '500': '#d97706',
    '250': '#0f766e',
    qual: '#0369a1',
  }[tier];
}

/** 把后端给的 /assets/... 接到当前站点 BASE（Pages 子路径也能显示）。 */
export function resolveCardImage(card) {
  const level = card?.level;
  const maxRound = card?.maxRound || card?.max_round || 'QF';
  const computed = imageOf(level, maxRound);
  const raw = String(card?.imageUrl || card?.icon || '').trim();
  if (!raw) return computed;
  if (/^https?:\/\//i.test(raw)) return raw;
  // /assets/revive-cards/... → ${BASE}assets/revive-cards/...
  const path = raw.replace(/^\//, '');
  if (path.startsWith('assets/revive-cards/')) return `${BASE}${path}`;
  return computed;
}

export function enrichCard(card) {
  if (!card) return card;
  const level = card.level;
  const maxRound = card.maxRound || 'QF';
  return {
    ...card,
    eta: 0.8,
    tier: card.tier || cardKind(level, maxRound),
    imageUrl: resolveCardImage(card),
    title: card.title || titleOf(level, maxRound),
    accent: card.accent || accentOf(level, maxRound),
  };
}

export function enrichCards(list) {
  return (list || []).map(enrichCard);
}

/** 五种复活卡图例（商店 / 物品页展示用） */
export function cardLegendItems() {
  const specs = [
    { level: 2000, maxRound: 'QF' },
    { level: 1000, maxRound: 'QF' },
    { level: 500, maxRound: 'QF' },
    { level: 250, maxRound: 'QF' },
    { level: 250, maxRound: 'Q2' },
  ];
  return specs.map((s) => enrichCard(s));
}
