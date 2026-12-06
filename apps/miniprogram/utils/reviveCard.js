/** 复活卡前端展示（与后端 card_display 对齐） */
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

const CARD_ART = {
  gs: '/assets/revive-cards/revive-gs.png',
  masters: '/assets/revive-cards/revive-masters.png',
  '500': '/assets/revive-cards/revive-500.png',
  '250': '/assets/revive-cards/revive-250.png',
  qual: '/assets/revive-cards/revive-qual.png'
};

function tierOf(level, maxRound) {
  return cardKind(level, maxRound);
}

function imageOf(level, maxRound) {
  return CARD_ART[cardKind(level, maxRound)] || CARD_ART['250'];
}

function iconOf(level, maxRound) {
  return imageOf(level, maxRound);
}

function titleOf(level, maxRound) {
  const kind = cardKind(level, maxRound);
  return {
    qual: '资格赛复活卡',
    gs: '大满贯复活卡',
    masters: '大师赛复活卡',
    '500': '500赛复活卡',
    '250': '250赛复活卡'
  }[kind];
}

function accentOf(level, maxRound) {
  const tier = cardKind(level, maxRound);
  return {
    gs: '#7c3aed',
    masters: '#c9a227',
    '500': '#d97706',
    '250': '#0f766e',
    qual: '#0369a1'
  }[tier];
}

function enrichCard(card) {
  if (!card) return card;
  const level = card.level;
  const maxRound = card.maxRound || 'QF';
  return {
    ...card,
    eta: 0.8,
    tier: card.tier || cardKind(level, maxRound),
    imageUrl: card.imageUrl || imageOf(level, maxRound),
    icon: card.icon || imageOf(level, maxRound),
    title: card.title || titleOf(level, maxRound),
    accent: card.accent || accentOf(level, maxRound)
  };
}

function enrichCards(list) {
  return (list || []).map(enrichCard);
}

module.exports = {
  isQualRound,
  cardKind,
  tierOf,
  imageOf,
  iconOf,
  titleOf,
  accentOf,
  enrichCard,
  enrichCards
};
