import imgGs from './assets/revive-cards/revive-gs.png';
import imgMasters from './assets/revive-cards/revive-masters.png';
import img500 from './assets/revive-cards/revive-500.png';
import img250 from './assets/revive-cards/revive-250.png';
import imgQual from './assets/revive-cards/revive-qual.png';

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

/** Vite 打包后的带 hash 资源（跟 JS 同源，避免 Pages 子路径 / 缓存踩坑） */
const CARD_ART_LOCAL = {
  gs: imgGs,
  masters: imgMasters,
  '500': img500,
  '250': img250,
  qual: imgQual,
};

/** 阿里云 API 同源静态图（Pages 打不开图时的备用地址） */
const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '');
const CARD_ART_REMOTE = API_BASE
  ? {
      gs: `${API_BASE}/assets/revive-cards/revive-gs.png`,
      masters: `${API_BASE}/assets/revive-cards/revive-masters.png`,
      '500': `${API_BASE}/assets/revive-cards/revive-500.png`,
      '250': `${API_BASE}/assets/revive-cards/revive-250.png`,
      qual: `${API_BASE}/assets/revive-cards/revive-qual.png`,
    }
  : null;

export function imageOf(level, maxRound) {
  const kind = cardKind(level, maxRound);
  // Pages 上优先走阿里云，国内更稳；本地/同源构建用 Vite 资源
  if (CARD_ART_REMOTE) return CARD_ART_REMOTE[kind] || CARD_ART_REMOTE['250'];
  return CARD_ART_LOCAL[kind] || CARD_ART_LOCAL['250'];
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

/** 一律用前端卡面表，忽略后端 /assets/...（在 GitHub Pages 上会指错根路径） */
export function resolveCardImage(card) {
  const level = card?.level;
  const maxRound = card?.maxRound || card?.max_round || 'QF';
  return imageOf(level, maxRound);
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
