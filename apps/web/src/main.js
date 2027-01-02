import { Api, Auth, assetUrl, getUser } from './api.js';
import { clearSession, getToken } from './auth.js';
import { groupDrawTree, isSplitSegmentView } from './drawTree.js';
import { enrichCard, enrichCards } from './reviveCard.js';

const app = document.getElementById('app');
let toastTimer = null;

function esc(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function route() {
  const hash = location.hash.replace(/^#/, '') || '/';
  const [path, query = ''] = hash.split('?');
  const params = Object.fromEntries(new URLSearchParams(query));
  return { path: path || '/', params };
}

function go(path) {
  location.hash = path;
}

function pickScheduleHref(tournamentId, round, track) {
  if (!tournamentId) return '#/pick-day';
  const qs = [`tournamentId=${encodeURIComponent(tournamentId)}`];
  if (round) qs.push(`round=${encodeURIComponent(round)}`);
  if (String(track || '').toLowerCase() === 'doubles') qs.push('track=doubles');
  return `#/pick-day?${qs.join('&')}`;
}

function byeRuleHint(t) {
  if (!t) return '';
  if (t.playerByesEnabled === false) return '本站全员不轮空';
  const mainN = Number(t.byeN || 0);
  const qualN = Number(t.qualByeN || 0);
  const dblN = Number(t.doublesByeN || 0);
  const official =
    Number(t.officialByeN || 0) + Number(t.officialQualByeN || 0) + Number(t.officialDoublesByeN || 0);
  if (!mainN && !qualN && !dblN) {
    return official ? '首日轮空按报名比例折算，当前为 0' : '首日轮空人数待签表公布后确定';
  }
  return `首日轮空：正赛 ${mainN} · 资格赛 ${qualN} · 双打 ${dblN}`;
}

function matchPickClosed(m) {
  if (!m) return false;
  if (m.pickClosed) return true;
  if (m.status === 'in_progress' || m.status === 'finished') return true;
  if (String(m.scoreText || '').trim()) return true;
  if (m.winnerPlayerId || m.winnerTeamId) return true;
  return false;
}

function matchIsQualifying(m) {
  const hint = String(m?.startHint || m?.roundHint || '').trim();
  if (hint.startsWith('资格赛') || /^Q([1-4]|UAL)/i.test(hint)) return true;
  return /-(QS|PS)-/i.test(String(m?.id || ''));
}

function formatCnDateLabel(raw) {
  const text = String(raw || '').trim();
  const iso = text.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (iso) return `${Number(iso[2])}月${Number(iso[3])}日`;
  const md = text.match(/^(\d{1,2})\/(\d{1,2})/);
  if (md) return `${Number(md[1])}月${Number(md[2])}日`;
  return text;
}

const CN_ROUND_NUM = { 一: '1', 二: '2', 三: '3', 四: '4', 五: '5', 六: '6', 七: '7' };

function cnRoundNum(raw) {
  const text = String(raw || '').trim();
  return CN_ROUND_NUM[text] || (/^[1-7]$/.test(text) ? text : '');
}

function compactRoundCode(board) {
  const matches = board?.matches || [];
  const sample = matches[0] || {};
  const text = [
    board?.segmentLabel,
    board?.dayLabel,
    board?.roundLabel,
    sample.roundLabel,
    sample.startHint,
    sample.roundHint,
  ]
    .map((x) => String(x || '').trim())
    .filter(Boolean)
    .join(' ');
  const half = /上半区/.test(text) ? '/1' : /下半区/.test(text) ? '/2' : '';
  const part = text.match(/第([1-3一二三])段/);
  const partSuffix = !half && part ? `/${cnRoundNum(part[1])}` : '';
  const suffix = half || partSuffix;
  if (boardIsDoubles(board)) {
    const dblSeg = text.match(/双打第([1-9一二三四五六七八九十])段/);
    const day = dblSeg
      ? cnRoundNum(dblSeg[1]) || String(dblSeg[1] || '').trim()
      : String(board?.dayIndex || '').trim();
    if (day) return `D${day}${half}`;
    let dBase = '';
    if (/四分之一决赛|八强|\bQF\b/i.test(text)) dBase = 'QF';
    else if (/半决赛|\bSF\b/i.test(text)) dBase = 'SF';
    else if (/(^|[^一半四])决赛/.test(text) || /\bF\b/.test(text)) dBase = 'F';
    else {
      const hit = text.match(/第([一二三四五六七1-7])轮/);
      if (hit) dBase = `R${cnRoundNum(hit[1])}`;
    }
    if (dBase) return `${dBase}${suffix}`;
    return half ? `D${half}` : 'D';
  }
  const qHit =
    text.match(/资格赛\s*Q([1-4])/i) ||
    text.match(/资格赛第([1-4一二三四])轮/) ||
    text.match(/\bQ([1-4])\b/i);
  if (board?.draw === 'qual' || /资格赛/.test(text) || qHit) {
    const n = qHit ? cnRoundNum(qHit[1]) : '';
    return n ? `Q${n}` : 'Q';
  }
  let base = '';
  if (/四分之一决赛|八强|\bQF\b/i.test(text)) base = 'QF';
  else if (/半决赛|\bSF\b/i.test(text)) base = 'SF';
  else if (/(^|[^一半四])决赛/.test(text) || /\bF\b/.test(text)) base = 'F';
  else {
    const hit = text.match(/第([一二三四五六七1-7])轮/);
    if (hit) base = `R${cnRoundNum(hit[1])}`;
  }
  if (!base) {
    const raw = String(sample.roundLabel || sample.startHint || board?.roundLabel || '')
      .trim()
      .toUpperCase();
    if (/^Q[1-4]$/.test(raw)) return raw;
    if (raw === 'QF' || raw === 'SF' || raw === 'F') base = raw;
    else if (/^R\d+$/.test(raw)) {
      const size = { R128: 128, R64: 64, R32: 32, R16: 16 }[raw] || 0;
      const opening = size >= 128 ? ['R128', 'R64', 'R32', 'R16'] : size >= 64 ? ['R64', 'R32', 'R16'] : size >= 32 ? ['R32', 'R16'] : [];
      const idx = opening.indexOf(raw);
      base = idx >= 0 ? `R${idx + 1}` : raw;
    }
  }
  return base ? `${base}${suffix}` : suffix ? `R${suffix}` : '';
}

function boardIsDoubles(board) {
  return board?.kind === 'doubles' || String(board?.draw || '').toLowerCase() === 'doubles';
}

function datesForTrack(dates, track) {
  const wantDoubles = track === 'doubles';
  return (dates || [])
    .map((d) => ({
      ...d,
      boards: (d.boards || []).filter((b) => boardIsDoubles(b) === wantDoubles),
    }))
    .filter((d) => (d.boards || []).length);
}

function boardRoundKey(board) {
  return compactRoundCode(board) || `S${board?.dayIndex || 0}`;
}

function mergeRoundBoards(boards) {
  const list = boards || [];
  if (!list.length) return null;
  const seen = new Set();
  const matches = [];
  for (const board of list) {
    for (const match of board.matches || []) {
      const id = String(match?.id || '');
      if (id && seen.has(id)) continue;
      if (id) seen.add(id);
      matches.push(match);
    }
  }
  const pickable = list.find((b) => b.canPick) || list[0];
  return {
    ...pickable,
    matches,
    matchCount: matches.length || pickable.matchCount || 0,
    canPick: list.some((b) => b.canPick),
    pickBlockedReason: list.some((b) => b.canPick)
      ? ''
      : pickable.pickBlockedReason || list.find((b) => b.pickBlockedReason)?.pickBlockedReason || '',
  };
}

function roundsForTrack(dates, track) {
  const groups = [];
  const index = new Map();
  for (const day of datesForTrack(dates, track)) {
    for (const board of day.boards || []) {
      const key = boardRoundKey(board);
      if (!index.has(key)) {
        index.set(key, groups.length);
        groups.push({
          key,
          dates: [day.date],
          boards: [board],
        });
        continue;
      }
      const group = groups[index.get(key)];
      group.boards.push(board);
      if (day.date && !group.dates.includes(day.date)) group.dates.push(day.date);
    }
  }
  return groups
    .map((group) => ({
      ...group,
      board: mergeRoundBoards(group.boards),
    }))
    .sort((a, b) => {
      const ai = Math.min(...(a.boards || []).map((board) => Number(board.dayIndex || 0)));
      const bi = Math.min(...(b.boards || []).map((board) => Number(board.dayIndex || 0)));
      return ai - bi;
    });
}

function roundStillOpen(round) {
  const matches = round?.board?.matches || [];
  if (!matches.length) return !!round?.board?.canPick;
  return matches.some((m) => String(m.status || '') !== 'finished');
}

function defaultRoundKey(rounds, params, data) {
  if (params.round && rounds.some((r) => r.key === params.round)) return params.round;
  const dateHint = params.date || data?.defaultDate || '';
  if (dateHint) {
    const onDate = rounds.filter((r) => (r.dates || []).includes(dateHint));
    const open = onDate.find((r) => r.board?.canPick) || onDate.find(roundStillOpen) || onDate[0];
    if (open) return open.key;
  }
  return (rounds.find((r) => r.board?.canPick) || rounds.find(roundStillOpen) || rounds[0] || {}).key || '';
}

function formatMatchWhen(m) {
  const local = String(m?.startAtLocal || '').trim();
  const hit = local.match(/^(\d{1,2})\/(\d{1,2})(?:\s+(\d{1,2}:\d{2}))?/);
  if (hit) return `${Number(hit[1])}月${Number(hit[2])}日${hit[3] ? ` ${hit[3]}` : ''}`;
  return local;
}

function dateLabelFromMatches(matches, fallback) {
  const labels = [
    ...new Set(
      (matches || [])
        .map((m) => formatCnDateLabel(m.startAtLocal || ''))
        .filter(Boolean),
    ),
  ];
  if (labels.length === 1) return labels[0];
  if (labels.length === 2) return `${labels[0]}、${labels[1]}`;
  if (labels.length > 2) return `${labels[0]}–${labels[labels.length - 1]}`;
  return formatCnDateLabel(fallback || '');
}

function inferQualRound(matches, fallback) {
  const labeled = String(fallback || '').trim().toUpperCase();
  if (/^Q[1-4]$/.test(labeled)) return labeled;
  const hint = String(matches?.[0]?.startHint || matches?.[0]?.roundLabel || '');
  if (/第二轮|Q2/i.test(hint)) return 'Q2';
  if (/第三轮|Q3/i.test(hint)) return 'Q3';
  if (/第四轮|Q4/i.test(hint)) return 'Q4';
  if (/第一轮|Q1/i.test(hint) || matches?.some(matchIsQualifying)) return 'Q1';
  return labeled;
}

function pickBoardMeta(md, matches) {
  const list = matches || [];
  const isQual =
    md?.isQualifying === true || (list.length > 0 && list.every(matchIsQualifying));
  const drawLabel = md?.drawLabel || (isQual ? '资格赛' : '正赛');
  const round = isQual ? inferQualRound(list, md?.roundLabel) : md?.roundLabel || '';
  const dateLabel = md?.dateLabel || dateLabelFromMatches(list, md?.localDate);
  const dayLabel = isQual
    ? `${drawLabel}${round || ''}`
    : md?.dayLabel && !/^D\d+$/.test(String(md.dayLabel))
      ? md.dayLabel
      : drawLabel;
  return {
    isQual,
    drawLabel,
    round,
    dateLabel,
    dayLabel,
    boardTitle: `${drawLabel}签表`,
    lead: ['单打', drawLabel, round, dateLabel].filter(Boolean).join(' · '),
  };
}

let pickRefreshTimer = null;
function stopPickRefresh() {
  if (pickRefreshTimer) {
    clearTimeout(pickRefreshTimer);
    pickRefreshTimer = null;
  }
}
function startPickRefresh(path, params) {
  stopPickRefresh();
  pickRefreshTimer = setTimeout(() => {
    const cur = route();
    if (cur.path !== path) return;
    const next = { ...params, _poll: true };
    if (path === '/pick') renderPick(next);
    else if (path === '/doubles-pick') renderDoublesPick(next);
  }, 20000);
}

let singlesPickDraft = null;
let doublesPickDraft = null;

function toast(msg) {
  let el = document.getElementById('toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'toast';
    el.className = 'toast';
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2400);
}

function drawLabelZh(draw) {
  const d = String(draw || '').toLowerCase();
  if (d === 'qual') return '资格赛';
  if (d === 'main') return '正赛';
  if (d === 'pending') return '待分签';
  if (d === 'doubles') return '双打';
  return '';
}

function entryStatusZh(status) {
  const s = String(status || '').toLowerCase();
  if (s === 'alive') return '在局';
  if (s === 'eliminated') return '已出局';
  if (s === 'withdrawn' || s === 'withdraw') return '已退赛';
  if (s === 'paired') return '已配对';
  if (s === 'solo') return '单人参赛';
  if (s === 'pending_pair') return '待配对';
  if (s === 'eligible') return '待选队友';
  if (s === 'failed_pair') return '配对未成';
  return '';
}

/** 玩家可见的参赛/报名摘要 */
function entrySummaryZh(entry, { openPlay = false } = {}) {
  if (!entry) return '';
  const draw = drawLabelZh(entry.draw);
  const st = String(entry.status || '').toLowerCase();
  const joined = openPlay ? '已参赛' : '已报名';
  if (st === 'eliminated') return draw ? `已出局 · ${draw}` : '已出局';
  if (st === 'withdrawn' || st === 'withdraw') return '已退赛';
  if (draw) return `${joined} · ${draw}`;
  return joined;
}

function requireAuth(path) {
  if (getToken()) return true;
  go(`/login?next=${encodeURIComponent(path)}`);
  return false;
}

function shell(content, activeTab) {
  const user = getUser();
  const tabs = [
    ['/', '赛历'],
    ['/pick-day', '选人'],
    ['/shop', '商店'],
    ['/rank', '排名'],
    ['/rules', '规则'],
    ['/mine', '我的'],
  ];
  const tabActive =
    activeTab === '/calendar' ? '/' : activeTab === '/pick' || activeTab === '/doubles-pick' ? '/pick-day' : activeTab;
  return `
  <div class="shell">
    <header class="site-header">
      <div class="site-header-inner">
        <a class="brand" href="#/">签表<em>幸存者</em></a>
        <nav class="site-nav">
          ${tabs
            .map(
              ([href, label]) => `
            <a href="#${href}" class="${tabActive === href ? 'active' : ''}">${label}</a>`,
            )
            .join('')}
        </nav>
        <div class="site-user">
          ${user ? `<span>${esc(user.nickname)}</span><a href="#/mine">账户</a>` : `<a href="#/login">登录</a>`}
        </div>
      </div>
    </header>
    <main class="main">${content}</main>
  </div>`;
}

/* ---------- Login ---------- */
const FALLBACK_SECURITY_QUESTIONS = [
  { id: 'birth_city', text: '你的出生城市是？' },
  { id: 'mother_name', text: '你母亲的名字是？' },
  { id: 'father_name', text: '你父亲的名字是？' },
  { id: 'primary_school', text: '你的小学叫什么？' },
  { id: 'favorite_player', text: '你最喜欢的网球选手是？' },
  { id: 'first_pet', text: '你的第一只宠物叫什么？' },
  { id: 'best_friend', text: '你最好的朋友叫什么？' },
  { id: 'favorite_food', text: '你最喜欢的食物是？' },
  { id: 'childhood_nick', text: '你童年的绰号是？' },
  { id: 'favorite_movie', text: '你最喜欢的一部电影是？' },
  { id: 'first_sport', text: '你学会的第一项运动是？' },
  { id: 'childhood_hero', text: '你少年时最崇拜的人是谁？' },
];

function securityQuestionOptions(catalog, selected, taken) {
  return (catalog || [])
    .map((q) => {
      const disabled = taken.has(q.id) && q.id !== selected ? 'disabled' : '';
      const sel = q.id === selected ? 'selected' : '';
      return `<option value="${esc(q.id)}" ${sel} ${disabled}>${esc(q.text)}</option>`;
    })
    .join('');
}

function securitySetupHtml(catalog, prefix, selectedIds = []) {
  const defaults = selectedIds.length
    ? selectedIds
    : ['birth_city', 'favorite_player', 'first_pet'];
  return `
    <div class="security-block">
      <h3>密保问题</h3>
      <p class="security-hint">请设置 3 个不同的问题和答案。忘记密码时，答对其中 2 题即可重置。</p>
      ${[0, 1, 2]
        .map((i) => {
          const selected = defaults[i] || '';
          const taken = new Set(defaults.filter(Boolean));
          return `<div class="security-item">
            <div class="field">
              <label>问题 ${i + 1}</label>
              <select name="${prefix}-q${i}" data-security-q="${i}">
                ${securityQuestionOptions(catalog, selected, taken)}
              </select>
            </div>
            <div class="field">
              <label>答案 ${i + 1}</label>
              <input name="${prefix}-a${i}" maxlength="32" autocomplete="off" required />
            </div>
          </div>`;
        })
        .join('')}
    </div>`;
}

function collectSecurityAnswers(form, prefix) {
  const fd = new FormData(form);
  return [0, 1, 2].map((i) => ({
    questionId: String(fd.get(`${prefix}-q${i}`) || '').trim(),
    answer: String(fd.get(`${prefix}-a${i}`) || '').trim(),
  }));
}

function bindSecuritySelects(root) {
  const selects = [...(root || document).querySelectorAll('[data-security-q]')];
  const refresh = () => {
    const taken = new Set(selects.map((el) => el.value).filter(Boolean));
    selects.forEach((el) => {
      [...el.options].forEach((opt) => {
        opt.disabled = taken.has(opt.value) && opt.value !== el.value;
      });
    });
  };
  selects.forEach((el) => el.addEventListener('change', refresh));
  refresh();
}

async function loadSecurityCatalog() {
  try {
    const res = await Auth.securityCatalog();
    const list = res.data?.questions || [];
    return list.length ? list : FALLBACK_SECURITY_QUESTIONS;
  } catch {
    return FALLBACK_SECURITY_QUESTIONS;
  }
}

async function renderLogin(params) {
  const mode = params.mode === 'register' ? 'register' : params.mode === 'recover' ? 'recover' : 'login';
  const next = params.next || '/';
  const catalog = mode === 'login' ? [] : await loadSecurityCatalog();
  const recoverQuestions = [];
  const lead =
    mode === 'register'
      ? '创建账号后即可报名参赛。请同时设置 3 个密保问题'
      : mode === 'recover'
        ? '填写昵称，答对 3 题中的 2 题即可重置密码'
        : '使用昵称与密码登录你的账号';
  app.innerHTML = `
  <div class="login-wrap">
    <div class="panel login-card${mode === 'login' ? '' : ' is-wide'}">
      <h1>签表<em>幸存者</em></h1>
      <p class="lead">${lead}</p>
      <form id="auth-form" class="stack">
        <div class="field">
          <label>昵称</label>
          <input name="nickname" autocomplete="username" maxlength="32" required />
        </div>
        ${
          mode === 'recover'
            ? `<div id="recover-questions"></div>
        <div class="field" id="recover-pass-wrap" hidden>
          <label>新密码（8–16 位，字母+数字）</label>
          <input name="password" type="password" autocomplete="new-password" minlength="8" maxlength="16" pattern="(?=.*[A-Za-z])(?=.*\\d).{8,16}" title="8–16 位，须同时包含字母和数字" />
        </div>
        <div class="field" id="recover-pass2-wrap" hidden>
          <label>确认新密码</label>
          <input name="confirmPassword" type="password" autocomplete="new-password" minlength="8" maxlength="16" />
        </div>`
            : `<div class="field">
          <label>密码（8–16 位，字母+数字）</label>
          <input name="password" type="password" autocomplete="${mode === 'register' ? 'new-password' : 'current-password'}" minlength="8" maxlength="16" pattern="(?=.*[A-Za-z])(?=.*\\d).{8,16}" title="8–16 位，须同时包含字母和数字" required />
        </div>
        ${mode === 'register' ? securitySetupHtml(catalog, 'reg') : ''}`
        }
        <p class="error" id="auth-error" hidden></p>
        <button class="btn" type="submit">${
          mode === 'register' ? '注册并进入' : mode === 'recover' ? '下一步' : '登录'
        }</button>
      </form>
      <div class="switch-auth">
        ${
          mode === 'register'
            ? '已有账号？ <button type="button" id="to-login">去登录</button>'
            : mode === 'recover'
              ? '想起密码了？ <button type="button" id="to-login">去登录</button>'
              : '还没有账号？ <button type="button" id="to-register">注册</button> · <button type="button" id="to-recover">忘记密码</button>'
        }
      </div>
    </div>
  </div>`;

  document.getElementById('to-login')?.addEventListener('click', () =>
    go(`/login?next=${encodeURIComponent(next)}`),
  );
  document.getElementById('to-register')?.addEventListener('click', () =>
    go(`/login?mode=register&next=${encodeURIComponent(next)}`),
  );
  document.getElementById('to-recover')?.addEventListener('click', () =>
    go(`/login?mode=recover&next=${encodeURIComponent(next)}`),
  );
  if (mode === 'register') bindSecuritySelects(document.getElementById('auth-form'));

  let recoverReady = false;
  document.getElementById('auth-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target;
    const fd = new FormData(form);
    const nickname = String(fd.get('nickname') || '').trim();
    const password = String(fd.get('password') || '');
    const errEl = document.getElementById('auth-error');
    errEl.hidden = true;
    try {
      if (mode === 'register') {
        const securityQuestions = collectSecurityAnswers(form, 'reg');
        if (securityQuestions.some((q) => !q.questionId || !q.answer)) {
          throw new Error('请完整填写 3 个密保问题和答案');
        }
        if (new Set(securityQuestions.map((q) => q.questionId)).size !== 3) {
          throw new Error('3 个密保问题不能重复');
        }
        await Auth.register(nickname, password, securityQuestions);
      } else if (mode === 'recover') {
        if (!recoverReady) {
          const res = await Auth.recoverQuestions(nickname);
          recoverQuestions.splice(0, recoverQuestions.length, ...(res.data?.questions || []));
          const box = document.getElementById('recover-questions');
          box.innerHTML = `
            <div class="security-block">
              <h3>回答密保</h3>
              <p class="security-hint">至少答对 2 题。不确定的那题可以留空。</p>
              ${recoverQuestions
                .map(
                  (q, i) => `<div class="field">
                    <label>${esc(q.text)}</label>
                    <input name="recover-a${i}" maxlength="32" autocomplete="off" />
                  </div>`,
                )
                .join('')}
            </div>`;
          document.getElementById('recover-pass-wrap').hidden = false;
          document.getElementById('recover-pass2-wrap').hidden = false;
          form.querySelector('[name="password"]').required = true;
          form.querySelector('[name="confirmPassword"]').required = true;
          form.querySelector('[name="nickname"]').readOnly = true;
          form.querySelector('button[type="submit"]').textContent = '重置密码并登录';
          recoverReady = true;
          return;
        }
        const confirmPassword = String(fd.get('confirmPassword') || '');
        if (password !== confirmPassword) throw new Error('两次输入的新密码不一致');
        const answers = recoverQuestions.map((q, i) => ({
          questionId: q.id,
          answer: String(fd.get(`recover-a${i}`) || '').trim(),
        }));
        if (answers.filter((a) => a.answer).length < 2) {
          throw new Error('请至少回答 2 个密保问题');
        }
        await Auth.recoverReset(nickname, answers, password);
      } else {
        await Auth.login(nickname, password);
      }
      go(next.startsWith('/') ? next : '/');
    } catch (err) {
      errEl.textContent = err.message || '失败';
      errEl.hidden = false;
    }
  });
}

/* ---------- Calendar ---------- */
function parseYmd(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
  if (!m) return null;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

function isoWeekMeta(d) {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const day = (x.getDay() + 6) % 7;
  x.setDate(x.getDate() - day);
  const weekStart = new Date(x);
  const thu = new Date(weekStart);
  thu.setDate(thu.getDate() + 3);
  const yearStart = new Date(thu.getFullYear(), 0, 1);
  const week = Math.floor((thu - yearStart) / 86400000 / 7) + 1;
  const year = thu.getFullYear();
  return {
    weekKey: `${year}-W${String(week).padStart(2, '0')}`,
    weekLabel: `${year}年第${week}周`,
    weekStart,
  };
}

function buildWeekGroups(tournaments, tourFilter) {
  const filtered = (tournaments || []).filter((t) => !tourFilter || t.tour === tourFilter);

  function groupBucket(list, { ascending }) {
    const map = new Map();
    list.forEach((t) => {
      const d = parseYmd(t.weekStart) || parseYmd(t.startDate);
      if (!d) return;
      const meta = isoWeekMeta(d);
      if (!map.has(meta.weekKey)) {
        map.set(meta.weekKey, {
          weekKey: meta.weekKey,
          weekLabel: meta.weekLabel,
          weekStartMs: meta.weekStart.getTime(),
          finished: !!t.finished,
          events: [],
        });
      }
      map.get(meta.weekKey).events.push(t);
    });
    const weeks = Array.from(map.values()).sort((a, b) =>
      ascending ? a.weekStartMs - b.weekStartMs : b.weekStartMs - a.weekStartMs,
    );
    weeks.forEach((w) => {
      w.events.sort((a, b) => {
        const cmp = String(a.startDate || a.weekStart || '').localeCompare(
          String(b.startDate || b.weekStart || ''),
        );
        return ascending ? cmp : -cmp;
      });
    });
    return weeks;
  }

  // 未结束：时间正序（赛季未开时一月在上）；已结束沉底，按完赛周倒序
  const live = filtered.filter((t) => !t.finished);
  const done = filtered.filter((t) => !!t.finished);
  return [...groupBucket(live, { ascending: true }), ...groupBucket(done, { ascending: false })];
}

async function renderCalendar(params = {}) {
  if (!requireAuth('/')) return;
  const tour = (params.tour || 'ATP').toUpperCase();
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载赛历…</p></div>`, '/');
  try {
    const res = await Api.getSeasonCalendar(2027, false);
    const data = res.data || {};
    const tournaments = data.tournaments || [];
    const weeks = buildWeekGroups(tournaments, tour);
    const totalN = data.counts?.total ?? tournaments.length;

    let html = `
      <div class="page-head">
        <div>
          <h1>2027 赛季赛历</h1>
          <p class="lead">${esc(totalN)} 站 · ${tour}</p>
        </div>
        <div class="seg" id="cal-tour">
          <button type="button" data-tour="ATP" class="${tour === 'ATP' ? 'active' : ''}">ATP</button>
          <button type="button" data-tour="WTA" class="${tour === 'WTA' ? 'active' : ''}">WTA</button>
        </div>
      </div>`;

    if (weeks.length) {
      html += weeks
        .map((w) => {
          const list = w.events || [];
          return `
          <section class="panel week-block${w.finished || (list[0] && list[0].finished) ? ' week-finished' : ''}">
            <h3>${esc(w.weekLabel)}${list.some((t) => t.finished) ? ' · 已结束' : ''}</h3>
            <div class="card-list">
              ${list
                .map((t) => {
                  const tid = t.playableId || t.tournamentId || t.id;
                  const href = tid
                    ? `#/tournament?id=${encodeURIComponent(tid)}`
                    : '#/';
                  return `
                <a class="card" href="${href}">
                  <div class="title">${esc(t.nameZh || t.name)} <span class="pill">${esc(t.level)}</span>
                    ${t.registered ? '<span class="pill">已报</span>' : ''}
                    ${t.finished ? '<span class="pill">完赛</span>' : ''}</div>
                  <div class="meta">${esc(t.startDate || '')} – ${esc(t.endDate || '')} · ${esc(t.city || '')}</div>
                </a>`;
                })
                .join('')}
            </div>
          </section>`;
        })
        .join('');
    } else {
      const home = await Api.getHome();
      const tours = (home.data?.tournaments || []).slice().sort((a, b) =>
        String(b.startDate || '').localeCompare(String(a.startDate || '')),
      );
      html += `
        <div class="panel">
          <h3>${esc(home.data?.weekLabel || '当前周')}</h3>
          <div class="card-list">
            ${
              tours
                .map(
                  (t) => `
              <a class="card" href="#/tournament?id=${encodeURIComponent(t.id)}">
                <div class="title">${esc(t.name)}</div>
                <div class="meta">${esc(t.startDate || '')} · ${esc(t.tour)} ${esc(t.level)}</div>
              </a>`,
                )
                .join('') || '<p class="empty">暂无赛事</p>'
            }
          </div>
        </div>`;
    }

    app.innerHTML = shell(html, '/');
    document.getElementById('cal-tour')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () => go(`/?tour=${b.getAttribute('data-tour')}`));
    });
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/',
    );
  }
}

/* ---------- Tournament board helpers ---------- */
function formatBoardRow(row) {
  const timeline = (row.timeline || []).map((cell) => {
    const result = cell.result || null;
    const pick = cell.pick || null;
    const outcome = result ? result.outcome : '';
    const revealed = cell.picksRevealed !== false;
    const name = revealed
      ? (pick && (pick.playerName || pick.playerId)) ||
        (result && result.playerName) ||
        ''
      : '';
    let mark = '—';
    let markClass = 'mark-empty';
    if (outcome === 'survived') {
      mark = result.points != null ? `幸存 ${result.points}分` : '幸存';
      markClass = 'mark-ok';
    } else if (outcome === 'eliminated') {
      mark = result.points != null ? `出局 ${result.points}分` : '出局';
      markClass = 'mark-out';
    } else if (name) {
      mark = '未结算';
      markClass = 'mark-muted';
    }
    return {
      dayLabel: cell.dayLabel || `D${cell.dayIndex}`,
      playerName: revealed ? name || (mark === '—' ? '未选' : '—') : '',
      mark: revealed ? mark : '',
      markClass,
      hasPick: revealed && !!name,
      outcome: revealed ? outcome : '',
      points: revealed && result && result.points != null ? result.points : null,
      picksRevealed: revealed,
    };
  });
  const pickTrail = timeline.filter((c) => c.outcome || c.hasPick);
  let summary = '';
  const drawTag = drawLabelZh(row.draw);
  if (row.status === 'eliminated') {
    const out = pickTrail.find((c) => c.outcome === 'eliminated');
    summary = out ? `${out.dayLabel} 出局` : '已出局';
  } else if (row.status === 'alive') {
    const last = pickTrail[pickTrail.length - 1];
    summary = last ? `坚持到 ${last.dayLabel}` : '仍在赛';
  } else if (String(row.status || '').toLowerCase() === 'withdrawn') {
    summary = '已退赛';
  } else {
    summary = entryStatusZh(row.status);
  }
  return {
    ...row,
    drawTag,
    summary,
    pickTrail,
    trailText: pickTrail
      .map(
        (c) =>
          `${c.dayLabel} ${c.playerName}${c.outcome === 'eliminated' ? '✗' : c.outcome === 'survived' ? '✓' : ''}${c.points != null && (c.outcome === 'survived' || c.outcome === 'eliminated') ? ` ${c.points}分` : ''}`,
      )
      .join(' → '),
  };
}

function normalizeDrawMatch(m) {
  if (m?.teamA || m?.teamB) {
    return {
      ...m,
      winnerPlayerId: m.winnerTeamId || m.winnerPlayerId || '',
      players: [doublesTeamAsPlayer(m.teamA), doublesTeamAsPlayer(m.teamB)],
    };
  }
  if (m?.players?.length) return m;
  return {
    ...m,
    players: [
      { id: m.playerAId || m.playerA || 'a', name: m.playerA || m.player_a_name || '—' },
      { id: m.playerBId || m.playerB || 'b', name: m.playerB || m.player_b_name || '—' },
    ],
  };
}

function trackOf(params) {
  return String(params?.track || '').toLowerCase() === 'doubles' ? 'doubles' : 'singles';
}

function teamLabel(side) {
  return side?.label || side?.teamId || '—';
}

function playerPhotoSrc(p) {
  const raw = String(p?.photoUrl || p?.photo || '').trim();
  if (!raw || /placeholder/i.test(raw)) return '';
  return assetUrl(raw);
}

function drawAvatarHtml(p) {
  const name = p?.name || p?.id || '—';
  const photo = playerPhotoSrc(p);
  const initial = String(name).trim().slice(0, 1) || '·';
  return `<span class="draw-avatar${photo ? '' : ' is-fallback'}" aria-hidden="true">
      ${
        photo
          ? `<img src="${esc(photo)}" alt="" loading="lazy" onerror="this.remove()" />`
          : ''
      }
      <span class="draw-avatar-fallback">${esc(initial)}</span>
    </span>`;
}

function drawPlayerInnerHtml(p, { winnerId = '', pickTag = '' } = {}) {
  const name = p?.name || p?.id || '—';
  const rank = Number(p?.rank || 0);
  const odds = String(p?.odds || '').trim();
  return `${drawAvatarHtml(p)}
    <span class="draw-player-name">${esc(name)}</span>
    ${
      rank > 0 || pickTag || odds
        ? `<span class="draw-player-meta">${
            rank > 0 ? `<span class="draw-player-rank">${esc(rank)}</span>` : ''
          }${odds ? `<span class="draw-player-odds">${esc(odds)}</span>` : ''}${
            pickTag ? `<span class="pick-tag">${esc(pickTag)}</span>` : ''
          }</span>`
        : ''
    }`;
}

function drawPlayerHtml(p, { winnerId = '' } = {}) {
  const won = !!(winnerId && p?.id === winnerId);
  return `<div class="draw-player${won ? ' is-winner' : ''}">
    ${drawPlayerInnerHtml(p, { winnerId })}
  </div>`;
}

function pickSideHtml(p, pick) {
  const id = pick.kind === 'doubles' ? p.teamId || p.id || '' : p.id || '';
  const disabled = !!pick.disabled;
  const tag = pick.isMain ? '主选' : pick.isAlt ? '备选' : pick.consumed ? '已耗' : '';
  const cls = [
    'draw-player',
    'pick-side',
    pick.isMain ? 'is-main' : '',
    pick.isAlt ? 'is-alt' : '',
    disabled ? 'is-disabled' : '',
  ]
    .filter(Boolean)
    .join(' ');
  const attr = pick.kind === 'doubles' ? 'data-team' : 'data-player';
  return `<button type="button" class="${cls}" data-match="${esc(pick.matchId)}" ${attr}="${esc(id)}" ${disabled ? 'disabled' : ''}>
    ${drawPlayerInnerHtml(p, { pickTag: tag })}
  </button>`;
}

function drawMatchHtml(m, index, pickState) {
  const sides = m.players || [];
  const live = m.status === 'in_progress';
  const done = m.status === 'finished';
  const closed = !!pickState && matchPickClosed(m);
  const st = live || done ? MATCH_STATUS_ZH[m.status] || m.statusText || '' : closed ? '不可再选' : '';
  const winnerId = m.winnerPlayerId || m.winnerTeamId || '';
  const meta = [st, m.court, formatMatchWhen(m)].filter(Boolean);
  return `<article class="draw-match${live ? ' is-live' : ''}${done ? ' is-done' : ''}${closed ? ' is-closed' : ''}">
    <header class="draw-match-meta">
      <span class="draw-match-no">${esc(index)}</span>
      ${meta.length ? `<span class="draw-match-info">${esc(meta.join(' · '))}</span>` : '<span></span>'}
      ${m.scoreText ? `<span class="draw-match-score">${esc(m.scoreText)}</span>` : ''}
    </header>
    <div class="draw-match-players">
      ${sides
        .map((p) =>
          pickState ? pickSideHtml(p, pickState(m, p)) : drawPlayerHtml(p, { winnerId }),
        )
        .join('')}
    </div>
  </article>`;
}

function drawBoardHtml(matches, roundLabel, pickState, extraLabels) {
  const list = (matches || []).map(normalizeDrawMatch);
  if (!list.length) return '<p class="muted" style="margin:0">签表尚未公布。</p>';
  const labels = extraLabels || [];
  const splitSegment = isSplitSegmentView(list, roundLabel, labels);
  const tree = groupDrawTree(list, roundLabel || '本轮', { splitSegment, labels });
  let seq = 0;
  return `<div class="draw-board draw-board-${tree.length}">
    ${tree
      .map(
        (half) => `
      <section class="draw-half">
        <h4>${esc(half.title || roundLabel || '签表')}</h4>
        <div class="draw-pairs">
        ${(half.quarters || [])
          .map((q) => {
            const cards = (q.matches || [])
              .map((m) => {
                seq += 1;
                return drawMatchHtml(m, seq, pickState);
              })
              .join('');
            const paired = (q.matches || []).length > 1;
            const nextLabel = q.nextLabel || '';
            return `<div class="draw-pair${paired ? '' : ' is-single'}">
              <div class="draw-pair-matches">${cards}</div>
              ${
                paired
                  ? `<div class="draw-pair-join" aria-hidden="true"><span>${esc(nextLabel)}</span></div>`
                  : ''
              }
            </div>`;
          })
          .join('')}
        </div>
      </section>`,
      )
      .join('')}
  </div>`;
}

function inferDrawRound(matches, fallback) {
  const labeled = String(matches?.[0]?.roundLabel || fallback || '').trim();
  if (labeled && !/^第\s*\d+\s*日$/.test(labeled)) return labeled;
  const byCount = { 1: 'F', 2: 'SF', 4: 'QF', 8: 'R16', 16: 'R32', 32: 'R64', 64: 'R128' };
  return byCount[(matches || []).length] || labeled || '本轮';
}

function doublesTeamAsPlayer(side) {
  const p1 = side?.player1 || {};
  const p2 = side?.player2 || {};
  const id = side?.teamId || p1.id || '';
  return {
    id,
    teamId: side?.teamId || id,
    name: teamLabel(side),
    rank: Number(p1.rank || 0),
    odds: String(side?.odds || '').trim(),
    photoUrl: p1.photoUrl || p1.photo || (p1.id ? `/static/players/${p1.id}.png` : ''),
    partner: p2.id || p2.name ? { id: p2.id || '', name: p2.name || '' } : null,
  };
}

function boardListHtml(rows) {
  if (!rows.length) return '<p class="empty">暂无选人数据</p>';
  return `
    <div class="board-list">
      ${rows
        .map(
          (r, i) => `
        <details class="board-row">
          <summary>
            <span class="board-rank">${esc(r.rank || i + 1)}</span>
            <span class="board-main">
              <span class="board-name">${esc(r.nickname || r.name || '—')}</span>
              <span class="board-summary">${esc(r.drawTag)}${r.partnerNickname ? ` · 队友 ${esc(r.partnerNickname)}` : ''} · ${esc(r.summary)}</span>
            </span>
            <span class="board-pts">${esc(r.points ?? r.tournamentPoints ?? 0)}</span>
          </summary>
          <div class="board-trail">
            ${
              r.pickTrail?.length
                ? r.pickTrail
                    .map(
                      (c) => `
              <div class="trail-line">
                <span class="trail-day">${esc(c.dayLabel)}</span>
                <span class="trail-player">${esc(c.playerName)}</span>
                <span class="trail-mark ${esc(c.markClass)}">${esc(c.mark)}</span>
              </div>`,
                    )
                    .join('')
                : '<p class="muted">暂无选人轨迹</p>'
            }
            ${
              (r.timeline || []).some((c) => c.picksRevealed === false)
                ? '<p class="muted">本轮全部结束后公布选人</p>'
                : ''
            }
            ${r.trailText ? `<p class="trail-flat muted">${esc(r.trailText)}</p>` : ''}
          </div>
        </details>`,
        )
        .join('')}
    </div>`;
}

/* ---------- Date pick hub ---------- */
function pickBoardHtml(b) {
  const track =
    b.kind === 'doubles'
      ? '双打'
      : b.draw === 'qual' || /资格赛/.test(String(b.segmentLabel || b.dayLabel || ''))
        ? '资格赛'
        : '正赛';
  const matches = b.matches || [];
  const round = b.segmentLabel || b.dayLabel || track;
  const boardHtml = matches.length
    ? drawBoardHtml(matches, round, null, [b.segmentLabel, b.dayLabel, b.roundLabel])
    : `<p class="muted">${esc(b.pickBlockedReason || '这一天暂无该段场次')}</p>`;
  const action =
    b.canPick === false
      ? matches.length
        ? `<p class="muted">${esc(b.pickBlockedReason || '当前不能选人')}</p>`
        : ''
      : `<p style="margin:12px 0 0"><a class="btn" href="${esc(b.href || '#/pick-day')}">提交这场选人</a></p>`;
  return `
    <section class="panel pick-day-board">
      <div class="draw-panel-head">
        <div>
          <h3>${esc(b.tournamentName || '')} <span class="pill">${esc(b.tour || '')}</span>
            <span class="pill">${esc(track)}</span></h3>
          <p class="muted">${esc(round)} · ${esc(b.matchCount || matches.length || 0)} 场</p>
        </div>
      </div>
      ${boardHtml}
      ${action}
    </section>`;
}

async function renderPickDay(params = {}) {
  if (!requireAuth('/pick-day')) return;
  const tournamentId = params.tournamentId || params.id || '';
  if (!params._poll) {
    app.innerHTML = shell(
      `<div class="panel"><p class="muted">${tournamentId ? '加载赛程…' : '加载报名赛事…'}</p></div>`,
      '/pick-day',
    );
  }
  try {
    if (!tournamentId) {
      const mineRes = await Api.getMine();
      const myEvents = ((mineRes.data && mineRes.data.entries) || []).filter(
        (e) => e && e.tournamentId && String(e.status || '').toLowerCase() === 'alive' && !e.tournamentFinished,
      );
      const html = `
        <div class="page-head">
          <div>
            <h1>选人</h1>
            <p class="lead">先选择已报名的赛事，再按轮次查看签表。</p>
          </div>
        </div>
        <div class="panel pick-my-events">
          <h3>我报名的赛事</h3>
          <div class="card-list">
            ${
              myEvents.length
                ? myEvents
                    .map(
                      (e) => `
              <a class="card" href="${pickScheduleHref(e.tournamentId)}">
                <div class="title">${esc(e.tournamentName || e.name || e.tournamentId)}
                  ${e.tour ? `<span class="pill">${esc(e.tour)}</span>` : ''}
                </div>
                <div class="meta">${esc(entrySummaryZh(e))} · 查看轮次与签表</div>
              </a>`,
                    )
                    .join('')
                : '<p class="empty">当前没有进行中的报名赛事</p>'
            }
          </div>
        </div>`;
      app.innerHTML = shell(html, '/pick-day');
      return;
    }

    const [res, mineRes] = await Promise.all([
      Api.getPickSlate(),
      Api.getMine().catch(() => ({ ok: false, data: {} })),
    ]);
    if (!res.ok) throw new Error(res.message || '加载失败');
    const data = res.data || {};
    const allDates = (data.dates || [])
      .map((d) => ({
        ...d,
        boards: (d.boards || []).filter((b) => String(b.tournamentId || '') === String(tournamentId)),
      }))
      .filter((d) => (d.boards || []).length);
    const track = trackOf(params);
    if (!allDates.length) {
      const schedRes = await Api.getTournamentSchedule(tournamentId).catch(() => ({ ok: false, data: {} }));
      if (schedRes.ok) {
        for (const day of schedRes.data?.dates || []) {
          const boards = (day.boards || []).filter(
            (b) => String(b.tournamentId || '') === String(tournamentId),
          );
          if (boards.length) allDates.push({ ...day, boards });
        }
      }
    }
    if (!allDates.length) {
      const liveRes = await Api.getTournamentLive(tournamentId).catch(() => ({ ok: false, data: {} }));
      const live = liveRes.ok ? liveRes.data || {} : {};
      const localDate =
        live.currentDay?.localDate || live.doublesDay?.localDate || data.today || '';
      const viewBoards = [];
      if ((live.matches || []).length) {
        const singlesLabel = String(live.currentDay?.dayLabel || live.currentDay?.roundLabel || '');
        const singlesQual =
          /资格赛/.test(singlesLabel) || /^Q[1-4]$/i.test(String(live.currentDay?.roundLabel || ''));
        viewBoards.push({
          kind: 'singles',
          tournamentId,
          tournamentName: live.name || '赛事',
          tour: live.tour || '',
          draw: singlesQual ? 'qual' : 'main',
          dayIndex: Number(live.currentDay?.dayIndex || 0),
          segmentLabel: live.currentDay?.dayLabel || '当前签表',
          matchCount: live.matches.length,
          matches: live.matches,
          canPick: false,
          pickBlockedReason: '仅可查看签表',
        });
      }
      if ((live.doublesMatches || []).length) {
        const doublesDayIndex = Number(
          live.doublesDay?.dayIndex || live.doublesMatches[0]?.dayIndex || 1,
        );
        const doublesLabel = String(live.doublesDay?.dayLabel || '');
        viewBoards.push({
          kind: 'doubles',
          tournamentId,
          tournamentName: live.name || '赛事',
          tour: live.tour || '',
          draw: 'doubles',
          dayIndex: doublesDayIndex,
          segmentLabel:
            doublesLabel && !/资格赛/.test(doublesLabel)
              ? doublesLabel
              : `双打第${doublesDayIndex}段`,
          matchCount: live.doublesMatches.length,
          matches: live.doublesMatches,
          canPick: false,
          pickBlockedReason: '仅可查看签表',
        });
      }
      if (viewBoards.length && localDate) {
        allDates.push({
          date: localDate,
          label: formatCnDateLabel(localDate) || localDate,
          boards: viewBoards,
        });
      }
    }
    const trackRounds = roundsForTrack(allDates, track);
    const selected = defaultRoundKey(trackRounds, params, data);
    const current = trackRounds.find((r) => r.key === selected) || trackRounds[0] || null;
    const boards = current?.board ? [current.board] : [];
    const mineEntry = ((mineRes.ok && mineRes.data && mineRes.data.entries) || []).find(
      (e) => String(e.tournamentId) === String(tournamentId),
    );
    const sample = boards[0] || trackRounds[0]?.board || allDates[0]?.boards?.[0] || {};
    const tourName = mineEntry?.tournamentName || sample.tournamentName || '赛事';
    const tour = mineEntry?.tour || sample.tour || '';
    const html = `
      <div class="page-head">
        <div>
          <p class="muted" style="margin:0 0 8px"><a href="#/pick-day">返回报名赛事</a></p>
          <h1>${esc(tourName)}${tour ? ` <span class="pill">${esc(tour)}</span>` : ''}</h1>
          <p class="lead">${mineEntry ? `${esc(entrySummaryZh(mineEntry))} · ` : ''}先选单打或双打，再点轮次查看签表。</p>
        </div>
      </div>
      <div class="track-switch">
        <div class="seg" id="pick-track-seg">
          <button type="button" data-track="singles" class="${track === 'singles' ? 'active' : ''}">单打</button>
          <button type="button" data-track="doubles" class="${track === 'doubles' ? 'active' : ''}">双打</button>
        </div>
      </div>
      <div class="date-strip" id="pick-rounds">
        ${
          trackRounds.length
            ? trackRounds
                .map(
                  (r) => `
            <button type="button" class="date-btn${r.key === (current && current.key) ? ' active' : ''}" data-round="${esc(r.key)}">
              <span class="date-day">${esc(r.key)}</span>
            </button>`,
                )
                .join('')
            : `<p class="muted">这一站当前没有可查看的${track === 'doubles' ? '双打' : '单打'}轮次。</p>`
        }
      </div>
      <div class="pick-day-boards" style="margin-top:14px">
        ${boards.map(pickBoardHtml).join('') || (current ? '<p class="empty">这一轮暂无赛程</p>' : '')}
      </div>`;
    app.innerHTML = shell(html, '/pick-day');
    document.getElementById('pick-track-seg')?.querySelectorAll('[data-track]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextTrack = btn.getAttribute('data-track') === 'doubles' ? 'doubles' : 'singles';
        const nextRounds = roundsForTrack(allDates, nextTrack);
        const keepRound =
          nextRounds.find((r) => r.key === (current && current.key))?.key ||
          defaultRoundKey(nextRounds, {}, data);
        go(pickScheduleHref(tournamentId, keepRound, nextTrack).replace(/^#/, ''));
      });
    });
    document.getElementById('pick-rounds')?.querySelectorAll('[data-round]').forEach((btn) => {
      btn.addEventListener('click', () =>
        go(pickScheduleHref(tournamentId, btn.getAttribute('data-round') || '', track).replace(/^#/, '')),
      );
    });
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/pick-day',
    );
  }
}

/* ---------- Singles pick ---------- */
const MATCH_STATUS_ZH = {
  scheduled: '未开赛',
  in_progress: '比赛中',
  finished: '完赛',
};

function playerLabel(p) {
  if (!p) return '';
  const rank = p.rank ? ` R${p.rank}` : '';
  return `${p.name || p.id}${rank}`;
}

function singlesPickHref(entryId, tournamentId, dayIndex) {
  const qs = [];
  if (entryId) qs.push(`entryId=${encodeURIComponent(entryId)}`);
  if (tournamentId) qs.push(`tournamentId=${encodeURIComponent(tournamentId)}`);
  if (dayIndex) qs.push(`dayIndex=${encodeURIComponent(dayIndex)}`);
  return `#/pick${qs.length ? `?${qs.join('&')}` : ''}`;
}

async function renderPick(params) {
  if (
    !requireAuth(
      `/pick?entryId=${params.entryId || ''}&tournamentId=${params.tournamentId || ''}${
        params.dayIndex ? `&dayIndex=${params.dayIndex}` : ''
      }`,
    )
  )
    return;
  const entryId = params.entryId || '';
  const tournamentId = params.tournamentId || '';
  const dayIndex = params.dayIndex || '';
  if (!entryId && !tournamentId) {
    go('/');
    return;
  }
  if (!params._poll) {
    singlesPickDraft = null;
    app.innerHTML = shell(`<div class="panel"><p class="muted">加载今日选人…</p></div>`, '/pick-day');
  }
  try {
    const res = await Api.getMatchDay(entryId || undefined, tournamentId || undefined, dayIndex || undefined);
    if (!res.ok) throw new Error(res.message || '加载失败');
    const d = res.data || {};
    const entry = d.entry || {};
    const md = d.matchDay || {};
    const matches = md.matches || d.matches || [];
    const consumed = new Set(d.consumedPlayerIds || []);
    const cur = d.currentPick || {};
    const locked = !!cur.locked;
    const canPick = d.canPick !== false && entry.canPick !== false;
    const pickBlocked = d.pickBlockedReason || entry.pickBlockedReason || '';
    const tourName = entry.tournamentName || md.tournamentName || '今日选人';
    const pickMeta = pickBoardMeta(md, matches);
    const dayLabel = pickMeta.dayLabel || md.dayLabel || (md.dayIndex ? `第 ${md.dayIndex} 日` : '');
    const byeHint =
      (entry.hasDay1Bye || entry.hasByeDay1) && !cur.main
        ? `<p class="muted">你获本签表首日轮空，无需选人；若仍提交选人则按选人结算。</p>`
        : '';

    let selectMode = 'main';
    let mainMatchId = cur.main?.matchId || cur.mainMatchId || '';
    let mainPlayerId = cur.main?.playerId || cur.mainPlayerId || '';
    let altMatchId = cur.alt?.matchId || cur.altMatchId || '';
    let altPlayerId = cur.alt?.playerId || cur.altPlayerId || '';
    let useAltOnOpponentChange = !!(
      cur.useAltOnOpponentChange ?? cur.use_alt_on_opponent_change
    );
    const draftKey = `${entry.id || entryId}|${entry.tournamentId || tournamentId}`;
    if (!locked && params._poll && singlesPickDraft && singlesPickDraft.key === draftKey) {
      selectMode = singlesPickDraft.selectMode || selectMode;
      mainMatchId = singlesPickDraft.mainMatchId || '';
      mainPlayerId = singlesPickDraft.mainPlayerId || '';
      altMatchId = singlesPickDraft.altMatchId || '';
      altPlayerId = singlesPickDraft.altPlayerId || '';
      useAltOnOpponentChange = !!singlesPickDraft.useAltOnOpponentChange;
    }
    const closedMain = matches.find((m) => m.id === mainMatchId);
    const closedAlt = matches.find((m) => m.id === altMatchId);
    if (!locked && closedMain && matchPickClosed(closedMain)) {
      mainMatchId = '';
      mainPlayerId = '';
      if (params._poll) toast('主选比赛比分板已更新，请改选其他场次');
    }
    if (!locked && closedAlt && matchPickClosed(closedAlt)) {
      altMatchId = '';
      altPlayerId = '';
      useAltOnOpponentChange = false;
    }

    const findName = (mid, pid) => {
      const m = matches.find((x) => x.id === mid);
      const p = (m?.players || []).find((x) => x.id === pid);
      return p ? playerLabel(p) : pid || '';
    };

    const paint = () => {
      singlesPickDraft = {
        key: draftKey,
        selectMode,
        mainMatchId,
        mainPlayerId,
        altMatchId,
        altPlayerId,
        useAltOnOpponentChange,
      };
      const mainLabel = mainPlayerId
        ? findName(mainMatchId, mainPlayerId)
        : '未选 · 点球员设主选';
      const altLabel = altPlayerId
        ? findName(altMatchId, altPlayerId)
        : '未选（可选）';
      const pickRound = pickMeta.round || md.roundLabel || dayLabel || '本轮';
      const matchHtml = matches.length
        ? drawBoardHtml(matches, pickRound, (m, p) => {
            const tid = p.id || '';
            return {
              kind: 'singles',
              matchId: m.id,
              disabled: !canPick || consumed.has(tid) || locked || matchPickClosed(m),
              isMain: mainPlayerId === tid && mainMatchId === m.id,
              isAlt: altPlayerId === tid && altMatchId === m.id,
              consumed: consumed.has(tid),
            };
          }, [md.segmentLabel, md.dayLabel, md.roundLabel, dayLabel, pickMeta.dayLabel])
        : `<p class="muted">${esc(pickBlocked || '暂无当日场次。')}</p>`;

      app.innerHTML = shell(
        `
        <div class="page-head">
          <div>
            <p class="muted" style="margin:0 0 8px"><a href="${pickScheduleHref(entry.tournamentId || tournamentId, '', 'singles')}">返回赛程</a>${
              entry.id || entryId
                ? ` · <a href="#/my-picks?tournamentId=${encodeURIComponent(entry.tournamentId || tournamentId)}&entryId=${encodeURIComponent(entry.id || entryId)}">我的选人记录</a>`
                : ''
            }</p>
            <h1>${esc(tourName)}</h1>
            <p class="lead">${esc(pickMeta.lead)}${locked ? ' · 已锁选' : ''}</p>
          </div>
        </div>
        <div class="track-switch">
          <div class="seg">
            <a href="${singlesPickHref(entry.id || entryId, entry.tournamentId || tournamentId, md.dayIndex || dayIndex)}" class="active">单打选人</a>
            <a href="#/doubles-pick?tournamentId=${encodeURIComponent(entry.tournamentId || tournamentId)}${md.dayIndex || dayIndex ? `&dayIndex=${encodeURIComponent(md.dayIndex || dayIndex)}` : ''}">双打选人</a>
          </div>
        </div>
        <div class="panel">
          ${byeHint}
          ${!canPick && pickBlocked ? `<p class="muted">${esc(pickBlocked)}</p>` : ''}
          <p class="muted">比分板更新后该场不可再选。系统定时抓取比分。</p>
          <div class="pick-bar">
            <div class="summary-row"><span class="muted">主选</span> <strong>${esc(mainLabel)}</strong></div>
            <div class="summary-row"><span class="muted">备选</span> <span>${esc(altLabel)}</span></div>
            ${
            locked || !canPick
              ? ''
              : `<div class="mode-switch" style="margin-top:10px">
              <button type="button" class="btn ghost sm mode-btn ${selectMode === 'main' ? 'active' : ''}" data-mode="main">选主选</button>
              <button type="button" class="btn ghost sm mode-btn ${selectMode === 'alt' ? 'active' : ''}" data-mode="alt">选备选</button>
              ${altPlayerId ? `<button type="button" class="btn ghost sm" id="clear-alt">清除备选</button>` : ''}
            </div>`
            }
            ${
              altPlayerId && !locked
                ? `<label class="row" style="margin-top:10px;gap:8px;align-items:center">
              <input type="checkbox" id="use-alt-opp" ${useAltOnOpponentChange ? 'checked' : ''}/>
              <span class="muted">对手更换时启用备选</span>
            </label>`
                : ''
            }
          </div>
          <div class="draw-panel pick-draw" id="pick-matches">
            <div class="draw-panel-head">
              <div>
                <h3>${esc(pickMeta.boardTitle)}</h3>
                <p class="muted">${
                  [
                    pickMeta.dateLabel,
                    matches.length ? `${matches.length} 场` : '',
                    canPick ? '点球员设主选或备选' : '',
                  ]
                    .filter(Boolean)
                    .join(' · ')
                }</p>
              </div>
              ${
                pickMeta.round || pickMeta.drawLabel
                  ? `<span class="draw-round-pill">${esc(
                      [pickMeta.drawLabel, pickMeta.round].filter(Boolean).join(' '),
                    )}</span>`
                  : ''
              }
            </div>
            ${matchHtml}
          </div>
          ${
            !canPick
              ? ''
              : locked
              ? `<p class="muted" style="margin-top:12px">对应比赛已开赛，不可再改。</p>`
              : `<div class="row" style="margin-top:14px;gap:8px">
            <button type="button" class="btn" id="submit-pick" ${mainPlayerId ? '' : 'disabled'}>提交选人</button>
            ${cur.main || cur.mainMatchId ? `<button type="button" class="btn ghost" id="clear-pick">清空当日选人</button>` : ''}
          </div>`
          }
        </div>`,
        '/pick-day',
      );

      app.querySelectorAll('.mode-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          selectMode = btn.getAttribute('data-mode') || 'main';
          paint();
        });
      });
      document.getElementById('clear-alt')?.addEventListener('click', () => {
        altMatchId = '';
        altPlayerId = '';
        useAltOnOpponentChange = false;
        paint();
      });
      document.getElementById('use-alt-opp')?.addEventListener('change', (ev) => {
        useAltOnOpponentChange = !!ev.target.checked;
      });
      app.querySelectorAll('.pick-side').forEach((btn) => {
        btn.addEventListener('click', () => {
          if (locked) return;
          const mid = btn.getAttribute('data-match');
          const pid = btn.getAttribute('data-player');
          if (!mid || !pid || consumed.has(pid)) return;
          const picked = matches.find((x) => x.id === mid);
          if (matchPickClosed(picked)) {
            toast('该场比赛比分板已更新，不可再选');
            return;
          }
          if (selectMode === 'alt') {
            if (mid === mainMatchId) {
              toast('备选须与主选不同场');
              return;
            }
            if (pid === mainPlayerId) {
              toast('备选不能与主选同一人');
              return;
            }
            altMatchId = mid;
            altPlayerId = pid;
          } else {
            if (mid === altMatchId) {
              altMatchId = '';
              altPlayerId = '';
              useAltOnOpponentChange = false;
            }
            mainMatchId = mid;
            mainPlayerId = pid;
          }
          paint();
        });
      });
      document.getElementById('submit-pick')?.addEventListener('click', async () => {
        if (!mainMatchId || !mainPlayerId) {
          toast('请选择主选');
          return;
        }
        const payload = {
          entryId: entry.id || entryId || undefined,
          tournamentId: entry.tournamentId || tournamentId || undefined,
          main: { matchId: mainMatchId, playerId: mainPlayerId },
          useAltOnOpponentChange: !!(altPlayerId && useAltOnOpponentChange),
        };
        if (altMatchId && altPlayerId) {
          payload.alt = { matchId: altMatchId, playerId: altPlayerId };
        }
        try {
          const r = await Api.submitPick(payload);
          if (!r.ok) throw new Error(r.message || '提交失败');
          toast('选人已提交');
          renderPick({
            entryId: entry.id || entryId,
            tournamentId: entry.tournamentId || tournamentId,
            dayIndex: md.dayIndex || dayIndex,
          });
        } catch (err) {
          toast(err.message || '提交失败');
        }
      });
      document.getElementById('clear-pick')?.addEventListener('click', async () => {
        if (!confirm('清空今日选人？')) return;
        try {
          await Api.clearPick(entry.id || entryId, md.dayIndex || dayIndex);
          toast('已清空');
          renderPick({
            entryId: entry.id || entryId,
            tournamentId: entry.tournamentId || tournamentId,
            dayIndex: md.dayIndex || dayIndex,
          });
        } catch (err) {
          toast(err.message || '清空失败');
        }
      });
    };

    paint();
    startPickRefresh('/pick', {
      entryId: entry.id || entryId,
      tournamentId: entry.tournamentId || tournamentId,
      dayIndex: md.dayIndex || dayIndex,
    });
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p>
       <p><a href="${pickScheduleHref(tournamentId, '', 'singles')}">返回赛程</a></p></div>`,
      '/pick-day',
    );
  }
}

/* ---------- Tournament ---------- */
function doublesStatusZh(d) {
  const st = d?.status;
  if (d?.playStatus === 'eliminated' && (st === 'paired' || st === 'solo')) return '已出局';
  if (st === 'paired') return '已配对';
  if (st === 'solo') return '单人参赛 · 积分减半';
  if (st === 'pending_pair') {
    return Number(d.currentPick?.partnerUserId) === Number(d.randomPartnerId ?? -1)
      ? '等待随机匹配（首日结束后配对）'
      : '待队友互选';
  }
  if (st === 'failed_pair') return '配对失败';
  return '待首日选队友';
}

function bindTrackSwitch(tournamentId) {
  document.querySelectorAll('#track-seg [data-track]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const track = btn.getAttribute('data-track') === 'doubles' ? 'doubles' : 'singles';
      document.querySelectorAll('#track-seg [data-track]').forEach((el) => {
        el.classList.toggle('active', el === btn);
      });
      document.querySelectorAll('[data-track-panel]').forEach((panel) => {
        panel.hidden = panel.getAttribute('data-track-panel') !== track;
      });
      const next =
        track === 'doubles'
          ? `#/tournament?id=${encodeURIComponent(tournamentId)}&track=doubles`
          : `#/tournament?id=${encodeURIComponent(tournamentId)}`;
      history.replaceState(null, '', next);
    });
  });
}

async function fillDoublesTrack(tournamentId, { drawReady = false } = {}) {
  const hint = document.getElementById('doubles-status');
  const actions = document.getElementById('doubles-actions');
  const revive = document.getElementById('doubles-revive-panel');
  if (!hint || !actions) return;
  try {
    const meRes = await Api.getDoublesMe(tournamentId);
    const entry = meRes.data?.entry || null;
    if (!entry) {
      hint.textContent = '单打落位后自动获得本站双打席。双打无资格赛，只打正赛。';
      actions.innerHTML = '';
      return;
    }
    let board = null;
    try {
      const pickRes = await Api.getDoublesPickBoard(tournamentId);
      board = pickRes.data || null;
    } catch {
      board = null;
    }
    const d = board || entry;
    const dayIndex = d.dayIndex || entry.dayIndex || 1;
    const seg = d.segmentLabel || d.roundLabel || `第 ${dayIndex} 段`;
    hint.textContent = `${doublesStatusZh(d)} · ${seg} · 个人分 ${d.personalPoints ?? entry.personalPoints ?? 0} · 组合线 ${d.coeffPoints ?? entry.coeffPoints ?? 0}`;
    const partner = d.partnerNickname || entry.partnerNickname || '';
    actions.innerHTML = partner
      ? `<p class="muted" style="margin:8px 0 0">队友 ${esc(partner)}</p>`
      : d.status === 'solo' || entry.status === 'solo'
        ? `<p class="muted" style="margin:8px 0 0">单人参赛只计入个人双打榜，不计入组合榜。</p>`
        : '';
    if (entry.playStatus === 'eliminated' && (entry.status === 'paired' || entry.status === 'solo') && revive) {
      revive.hidden = false;
      const reviveHint = document.getElementById('doubles-revive-hint');
      const reviveBtn = document.getElementById('doubles-revive-btn');
      if (reviveHint) reviveHint.textContent = '已出局。可尝试使用双打复活卡。';
      reviveBtn?.addEventListener('click', async () => {
        try {
          const elig = await Api.getDoublesReviveEligibility(tournamentId);
          const info = elig.data || {};
          if (!info.ok) {
            toast(info.reason || '不可复活');
            return;
          }
          const card = (info.usableCards || [])[0];
          if (!card) {
            toast('无可用卡');
            return;
          }
          if (!confirm(`使用「${card.label || card.id}」复活？代选 ${info.autoPick?.teamName || ''}`)) return;
          const r = await Api.useDoublesRevive(tournamentId, card.id);
          toast((r.data && r.data.message) || '复活成功');
          fillDoublesTrack(tournamentId, { drawReady });
        } catch (err) {
          toast(err.message || '复活失败');
        }
      });
    }
  } catch (err) {
    hint.textContent =
      err.message && /席位/.test(err.message)
        ? '单打落位后自动获得本站双打席。'
        : err.message || '暂无双打席位。';
    actions.innerHTML = '';
  }
}

async function renderDoublesPick(params) {
  const tournamentId = params.tournamentId || params.id || '';
  const dayIndex = params.dayIndex || '';
  if (!requireAuth(`/doubles-pick?tournamentId=${tournamentId}${dayIndex ? `&dayIndex=${dayIndex}` : ''}`)) return;
  if (!tournamentId) {
    go('/');
    return;
  }
  if (!params._poll) {
    doublesPickDraft = null;
    app.innerHTML = shell(`<div class="panel"><p class="muted">加载双打选人…</p></div>`, '/pick-day');
  }
  try {
    const [tourRes, boardRes] = await Promise.all([
      Api.getTournament(tournamentId).catch((err) => ({ ok: false, message: err.message })),
      Api.getDoublesPickBoard(tournamentId, dayIndex || undefined),
    ]);
    if (!boardRes.ok) throw new Error(boardRes.message || '加载失败');
    const d = boardRes.data || {};
    const tourName = tourRes.ok ? tourRes.data?.name || '双打选人' : '双打选人';
    const matches = d.matches || [];
    const consumed = new Set(d.consumedTeamIds || []);
    const locked = !!(d.currentPick && d.currentPick.locked);
    const eliminated = d.playStatus === 'eliminated' && (d.status === 'paired' || d.status === 'solo');
    const canPick = !eliminated && matches.length > 0;
    const randomId = Number(d.randomPartnerId ?? -1);
    const soloId = Number(d.soloPartnerId ?? -2);
    const savedPartner =
      d.currentPick && d.currentPick.partnerUserId != null
        ? Number(d.currentPick.partnerUserId)
        : null;

    let dMode = 'main';
    let selected = d.currentPick?.mainMatchId
      ? { matchId: d.currentPick.mainMatchId, teamId: d.currentPick.mainTeamId }
      : null;
    let altSelected = d.currentPick?.altMatchId
      ? { matchId: d.currentPick.altMatchId, teamId: d.currentPick.altTeamId }
      : null;
    let useAltOpp = !!(d.currentPick && d.currentPick.useAltOnOpponentChange);
    if (!locked && params._poll && doublesPickDraft && doublesPickDraft.key === tournamentId) {
      dMode = doublesPickDraft.dMode || dMode;
      selected = doublesPickDraft.selected;
      altSelected = doublesPickDraft.altSelected;
      useAltOpp = !!doublesPickDraft.useAltOpp;
    }
    if (!locked && selected && matchPickClosed(matches.find((m) => m.id === selected.matchId))) {
      selected = null;
      if (params._poll) toast('主选比赛比分板已更新，请改选其他场次');
    }
    if (!locked && altSelected && matchPickClosed(matches.find((m) => m.id === altSelected.matchId))) {
      altSelected = null;
      useAltOpp = false;
    }

    const findTeam = (mid, tid) => {
      const m = matches.find((x) => x.id === mid);
      const side = [m?.teamA, m?.teamB].find((s) => s && s.teamId === tid);
      return side ? teamLabel(side) : tid || '';
    };

    const paint = () => {
      const partnerNow = document.getElementById('d-partner')?.value;
      doublesPickDraft = {
        key: tournamentId,
        dMode,
        selected,
        altSelected,
        useAltOpp,
        partner: partnerNow != null && partnerNow !== '' ? partnerNow : doublesPickDraft?.partner,
      };
      const mainLabel = selected ? findTeam(selected.matchId, selected.teamId) : '未选 · 点组合设主选';
      const altLabel = altSelected ? findTeam(altSelected.matchId, altSelected.teamId) : '未选（可选）';
      const partnerChoice =
        params._poll && doublesPickDraft && doublesPickDraft.key === tournamentId && doublesPickDraft.partner != null
          ? Number(doublesPickDraft.partner)
          : savedPartner;
      const partnerOpts = [
        `<option value=""${partnerChoice == null || !Number.isFinite(partnerChoice) ? ' selected' : ''}>请选择队友或参赛方式</option>`,
        `<option value="${soloId}"${partnerChoice === soloId ? ' selected' : ''}>单人参赛（积分减半）</option>`,
        `<option value="${randomId}"${partnerChoice === randomId ? ' selected' : ''}>随机匹配</option>`,
        ...(d.partners || []).map((p) => {
          const uid = Number(p.userId);
          return `<option value="${esc(uid)}"${partnerChoice === uid ? ' selected' : ''}>${esc(p.nickname)}</option>`;
        }),
      ];
      const pickRound = inferDrawRound(matches, d.roundLabel || '');
      const matchHtml = matches.length
        ? drawBoardHtml(matches, pickRound, (m, p) => {
            const tid = p.teamId || p.id || '';
            return {
              kind: 'doubles',
              matchId: m.id,
              disabled: !canPick || consumed.has(tid) || locked || matchPickClosed(m),
              isMain: !!(selected && selected.matchId === m.id && selected.teamId === tid),
              isAlt: !!(altSelected && altSelected.matchId === m.id && altSelected.teamId === tid),
              consumed: consumed.has(tid),
            };
          }, [d.segmentLabel, d.roundLabel, d.dayLabel])
        : `<p class="muted">正赛签表公布后开放双打选人。</p>`;

      app.innerHTML = shell(
        `
        <div class="page-head">
          <div>
            <p class="muted" style="margin:0 0 8px"><a href="${pickScheduleHref(tournamentId, '', 'doubles')}">返回赛程</a></p>
            <h1>${esc(tourName)}</h1>
            <p class="lead">双打 · 正赛 · ${esc(d.segmentLabel || d.roundLabel || `第 ${d.dayIndex || 1} 段`)} · ${esc(doublesStatusZh(d))}${locked ? ' · 已锁选' : ''}</p>
          </div>
        </div>
        <div class="track-switch">
          <div class="seg">
            <a href="${singlesPickHref('', tournamentId, '')}">单打选人</a>
            <a href="#/doubles-pick?tournamentId=${encodeURIComponent(tournamentId)}" class="active">双打选人</a>
          </div>
        </div>
        <div class="panel">
          ${d.hasDay1Bye ? `<p class="muted">你获双打首日轮空，可不选人；提交则按选人结算。</p>` : ''}
          ${eliminated ? `<p class="muted">已出局，无法继续选人。</p>` : ''}
          <p class="muted">比分板更新后该场不可再选。系统定时抓取比分。</p>
          ${
            d.needPartner
              ? `${d.status === 'failed_pair' ? `<p>上次互选未成功。可改选指定队友、「随机匹配」或「单人参赛」后重新提交。</p>` : ''}
                 <label class="partner-field">队友
                   <select id="d-partner">${partnerOpts.join('')}</select>
                 </label>
                 <p class="muted">须同时选定队友、随机匹配或单人参赛，以及本段主选组合。随机匹配在本站双打首日比赛全部结束后配对；落单者改为单人参赛。单人参赛积分减半，只计入个人双打榜。</p>`
              : d.status === 'solo'
                ? `<p>单人参赛 · 积分减半 · 只计入个人双打榜</p>`
                : d.partnerNickname
                  ? `<p>队友 ${esc(d.partnerNickname)}</p>`
                  : ''
          }
          <div class="pick-bar">
            <div class="summary-row"><span class="muted">主选</span> <strong>${esc(mainLabel)}</strong></div>
            <div class="summary-row"><span class="muted">备选</span> <span>${esc(altLabel)}</span></div>
            ${
              locked || !canPick
                ? ''
                : `<div class="mode-switch" style="margin-top:10px">
              <button type="button" class="btn ghost sm d-mode ${dMode === 'main' ? 'active' : ''}" data-mode="main">选主选</button>
              <button type="button" class="btn ghost sm d-mode ${dMode === 'alt' ? 'active' : ''}" data-mode="alt">选备选</button>
              ${altSelected ? `<button type="button" class="btn ghost sm" id="d-clear-alt">清除备选</button>` : ''}
            </div>`
            }
            ${
              altSelected && !locked
                ? `<label class="row" style="margin-top:10px;gap:8px;align-items:center">
              <input type="checkbox" id="d-use-alt-opp" ${useAltOpp ? 'checked' : ''}/>
              <span class="muted">对手更换时启用备选</span>
            </label>`
                : ''
            }
          </div>
          <div class="draw-panel pick-draw" id="d-matches">
            <div class="draw-panel-head">
              <div>
                <h3>正赛双打签表</h3>
                <p class="muted">${
                  [
                    dateLabelFromMatches(matches, d.localDate),
                    matches.length ? `${matches.length} 场` : '',
                    '点组合设主选或备选',
                  ]
                    .filter(Boolean)
                    .join(' · ')
                }</p>
              </div>
              ${matches.length ? `<span class="draw-round-pill">${esc(pickRound)}</span>` : ''}
            </div>
            ${matchHtml}
          </div>
          ${
            !canPick
              ? ''
              : locked
                ? `<p class="muted" style="margin-top:12px">对应比赛已开赛，不可再改。</p>`
                : `<div class="row" style="margin-top:14px;gap:8px">
            <button type="button" class="btn" id="d-submit" ${selected ? '' : 'disabled'}>提交双打选人</button>
          </div>`
          }
        </div>`,
        '/',
      );

      app.querySelectorAll('.d-mode').forEach((btn) => {
        btn.addEventListener('click', () => {
          dMode = btn.getAttribute('data-mode') || 'main';
          paint();
        });
      });
      document.getElementById('d-clear-alt')?.addEventListener('click', () => {
        altSelected = null;
        useAltOpp = false;
        paint();
      });
      document.getElementById('d-use-alt-opp')?.addEventListener('change', (ev) => {
        useAltOpp = !!ev.target.checked;
      });
      document.getElementById('d-partner')?.addEventListener('change', () => {
        paint();
      });
      app.querySelectorAll('#d-matches .pick-side').forEach((btn) => {
        btn.addEventListener('click', () => {
          if (locked || !canPick) return;
          const next = {
            matchId: btn.getAttribute('data-match'),
            teamId: btn.getAttribute('data-team'),
          };
          if (!next.matchId || !next.teamId || consumed.has(next.teamId)) return;
          if (matchPickClosed(matches.find((m) => m.id === next.matchId))) {
            toast('该场比赛比分板已更新，不可再选');
            return;
          }
          if (dMode === 'alt') {
            if (selected && next.matchId === selected.matchId) {
              toast('备选须与主选不同场');
              return;
            }
            altSelected = next;
          } else {
            if (altSelected && next.matchId === altSelected.matchId) {
              altSelected = null;
              useAltOpp = false;
            }
            selected = next;
          }
          paint();
        });
      });
      document.getElementById('d-submit')?.addEventListener('click', async () => {
        if (!selected) {
          toast('请选择主选组合');
          return;
        }
        const payload = {
          mainMatchId: selected.matchId,
          mainTeamId: selected.teamId,
          useAltOnOpponentChange: !!(altSelected && useAltOpp),
        };
        if (altSelected) {
          payload.altMatchId = altSelected.matchId;
          payload.altTeamId = altSelected.teamId;
        }
        if (d.needPartner) {
          const raw = document.getElementById('d-partner')?.value;
          if (raw === '' || raw == null) {
            toast('请选择队友、随机匹配或单人参赛');
            return;
          }
          payload.partnerUserId = Number(raw);
          if (!Number.isFinite(payload.partnerUserId) || payload.partnerUserId === 0) {
            toast('请选择队友、随机匹配或单人参赛');
            return;
          }
        }
        try {
          const r = await Api.submitDoublesPick(tournamentId, payload);
          toast((r.data && r.data.message) || '已提交');
          renderDoublesPick({ tournamentId, dayIndex });
        } catch (err) {
          toast(err.message || '提交失败');
        }
      });
    };

    paint();
    startPickRefresh('/doubles-pick', { tournamentId, dayIndex });
  } catch (err) {
    const noSeat = /席位/.test(err.message || '');
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(noSeat ? '单打落位后自动获得本站双打席。' : err.message)}</p>
       <p><a href="${pickScheduleHref(tournamentId, '', 'doubles')}">返回赛程</a></p></div>`,
      '/pick-day',
    );
  }
}

async function renderTournament(params) {
  if (!requireAuth(`/tournament?id=${params.id || ''}`)) return;
  const id = params.id;
  if (!id) {
    go('/');
    return;
  }
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载赛事…</p></div>`, '/');
  try {
    const [tourRes, boardRes, doublesBoardRes] = await Promise.all([
      Api.getTournament(id).catch((err) => ({ ok: false, message: err.message })),
      Api.getTournamentBoard(id, true).catch((err) => ({ ok: false, message: err.message })),
      Api.getDoublesBoard(id).catch((err) => ({ ok: false, message: err.message })),
    ]);
    if (!tourRes.ok && !boardRes.ok) {
      throw new Error(tourRes.message || boardRes.message || '加载失败');
    }
    const t = tourRes.ok ? tourRes.data || {} : {};
    const boardData = boardRes.ok ? boardRes.data || {} : {};
    const tourMeta = boardData.tournament || {};
    const name = t.name || tourMeta.name || '赛事';
    const tour = t.tour || tourMeta.tour || '';
    const level = t.level || tourMeta.level || '';
    const city = t.city || '';
    const entry = t.activeEntry || t.myEntry || null;
    // 以接口 canRegister 为准（含同周独站/GS/1000 政策关闭）；勿用 status===open 绕过
    const canRegister = tourRes.ok && !entry && t.canRegister === true;
    const boardPublished = boardData.boardPublished !== false;
    const rawBoard = boardPublished ? boardData.board || boardData.rows || [] : [];
    const rows = rawBoard.map(formatBoardRow);
    const doublesBoardData = doublesBoardRes.ok ? doublesBoardRes.data || {} : {};
    const doublesPublished = doublesBoardData.boardPublished !== false;
    const doublesRows = doublesPublished
      ? (doublesBoardData.board || []).map(formatBoardRow)
      : [];
    const track = trackOf(params);
    const entryTotal = boardPublished
      ? boardData.entryTotal ?? rows.length
      : 0;
    const boardHint = boardPublished
      ? ''
      : boardData.boardPublishReason || '报名截止并完成调剂后公布正赛与资格赛名单';
    const mainCount = boardData.mainCount;
    const qualCount = boardData.qualCount;
    const openPlay = !!(
      t.noFormalRegistration ||
      t.openPlay ||
      t.canEnterByPick ||
      /不开放报名|全民可参赛|首日选人/.test(String(t.registerBlockedReason || t.openPlayHint || ''))
    );
    const headCount = t.entryCount ?? entryTotal;
    // 开放报名站：正赛候选按签表容量；超额时另显示资格赛候选
    const candidateCap = t.candidateCapacity ?? t.capacity ?? '—';
    const qualCap = t.qualCandidateCapacity;
    const lineAlive = t.lineAliveCount;
    const lineStations = t.lineTournamentCount;
    // 调剂开始前不展示单站「报名 n」；报名总览用「本周 x 站共报名 n 人」
    const showStationEntry = openPlay || t.showStationEntryCount === true;
    const weekRegLabel =
      typeof lineAlive === 'number' && typeof lineStations === 'number'
        ? `本周${esc(lineStations)}站共报名${esc(lineAlive)}人`
        : typeof lineAlive === 'number'
          ? `本周共报名${esc(lineAlive)}人`
          : '';
    const headCountLabel = openPlay
      ? `参赛 ${esc(headCount ?? 0)} 人`
      : [
          weekRegLabel,
          showStationEntry && typeof t.entryCount === 'number'
            ? `本站 ${esc(t.entryCount)}`
            : '',
          `正赛候选 ${esc(candidateCap)}`,
          typeof qualCap === 'number' && qualCap > 0 ? `资格赛候选 ${esc(qualCap)}` : '',
        ]
          .filter(Boolean)
          .join(' · ');
    const boardMeta = boardPublished
      ? openPlay
        ? `${entryTotal} 人参赛`
        : [
            typeof mainCount === 'number' ? `正赛 ${mainCount}` : '',
            typeof qualCount === 'number' ? `资格赛 ${qualCount}` : '',
            `${entryTotal} 人`,
          ]
            .filter(Boolean)
            .join(' · ')
      : '名单未公布';
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <p class="muted" style="margin:0 0 8px"><a href="#/">赛历</a> / 赛事</p>
          <h1>${esc(name)}</h1>
          <p class="lead">${esc(tour)} · ${esc(level)}${city ? ` · ${esc(city)}` : ''}</p>
          <p class="muted" style="margin:6px 0 0">${esc(byeRuleHint(t))}</p>
        </div>
        <div class="row">
          <span class="pill">${esc(t.statusLabel || t.status || tourMeta.status || '')}</span>
          <span class="muted">${headCountLabel}</span>
        </div>
      </div>
      ${
        t.blurb && !/模拟|示意|丘网|级别示意|本地 Seed|非官网/.test(String(t.blurb))
          ? `<div class="panel"><p class="lead" style="margin:0">${esc(t.blurb)}</p></div>`
          : ''
      }
      <div class="track-switch">
        <div class="seg" id="track-seg">
          <button type="button" data-track="singles" class="${track === 'singles' ? 'active' : ''}">单打</button>
          <button type="button" data-track="doubles" class="${track === 'doubles' ? 'active' : ''}">双打</button>
        </div>
      </div>
      <div data-track-panel="singles"${track === 'singles' ? '' : ' hidden'}>
      <div class="panel">
        ${
          entry
            ? `<p>${esc(entrySummaryZh(entry, { openPlay }))}</p>
               <div class="row" style="margin-top:12px;flex-wrap:wrap;gap:8px">
                 <button class="btn danger" id="withdraw">退赛</button>
               </div>`
            : canRegister
              ? `<button class="btn" id="register">报名</button>`
              : openPlay
                ? `<p>${esc(t.openPlayHint || t.registerBlockedReason || '本站不开放报名，首日选人即参赛')}</p>
                   <p class="muted" style="margin-top:8px">请到「选人」页提交首日主选。提交后即视为正式参赛，并获得本站双打席。</p>`
                : tourRes.ok
                  ? `<p class="muted">${esc(t.registerBlockedReason || '当前不可报名')}</p>`
                  : ''
        }
      </div>
      <div class="panel" id="revive-panel" hidden>
        <h3 style="margin-top:0">使用复活卡</h3>
        <p class="muted" id="revive-hint" style="margin-top:0">加载复活资格…</p>
        <div class="revive-grid" id="revive-cards"></div>
      </div>
      <div class="panel">
        <p class="muted" style="margin:0">签表请到「选人」页按轮次查看。</p>
        <p style="margin:10px 0 0"><a class="btn ghost" href="${pickScheduleHref(id, '', 'singles')}">查看签表与赛程</a></p>
      </div>
      <div class="panel">
        <div class="row" style="justify-content:space-between;margin-bottom:8px">
          <h3 style="margin:0">单打名单</h3>
          <span class="muted">${esc(boardMeta)}</span>
        </div>
        <p class="muted" style="margin:0 0 8px">本轮全部结束后公布该轮选人。</p>
        ${
          !boardRes.ok
            ? `<p class="error">${esc(boardRes.message || '名单加载失败')}</p>`
            : boardPublished
              ? boardListHtml(rows)
              : `<p class="muted" style="margin:0">${esc(boardHint)}</p>`
        }
      </div>
      </div>
      <div data-track-panel="doubles"${track === 'doubles' ? '' : ' hidden'}>
      <div class="panel">
        <p class="muted" id="doubles-status" style="margin:0">加载双打席位…</p>
        <div id="doubles-actions"></div>
      </div>
      <div class="panel" id="doubles-revive-panel" hidden>
        <h3 style="margin-top:0">双打复活</h3>
        <p class="muted" id="doubles-revive-hint" style="margin-top:0">已出局。可尝试使用双打复活卡。</p>
        <button type="button" class="btn ghost" id="doubles-revive-btn">使用双打复活卡</button>
      </div>
      <div class="panel">
        <p class="muted" style="margin:0">双打签表请到「选人」页查看。双打无资格赛，仅正赛。</p>
        <p style="margin:10px 0 0"><a class="btn ghost" href="${pickScheduleHref(id, '', 'doubles')}">查看签表与赛程</a></p>
      </div>
      <div class="panel">
        <div class="row" style="justify-content:space-between;margin-bottom:8px">
          <h3 style="margin:0">双打名单</h3>
          <span class="muted">${
            doublesPublished ? `${esc(doublesBoardData.entryTotal ?? doublesRows.length)} 人` : '名单未公布'
          }</span>
        </div>
        <p class="muted" style="margin:0 0 8px">本轮全部结束后公布该轮选人。</p>
        ${
          !doublesBoardRes.ok
            ? `<p class="error">${esc(doublesBoardRes.message || '双打名单加载失败')}</p>`
            : doublesPublished
              ? boardListHtml(doublesRows)
              : `<p class="muted" style="margin:0">${esc(doublesBoardData.boardPublishReason || '报名截止并完成调剂后公布名单')}</p>`
        }
      </div>
      </div>
    `,
      '/',
    );

    document.getElementById('register')?.addEventListener('click', () => {
      openRegisterModal(id, () => renderTournament(params));
    });
    document.getElementById('withdraw')?.addEventListener('click', async () => {
      if (!confirm('确认退出本站报名？')) return;
      try {
        await Api.withdrawTournament(id);
        toast('已退出');
        renderTournament(params);
      } catch (err) {
        toast(err.message || '操作失败');
      }
    });

    bindTrackSwitch(id);
    fillDoublesTrack(id);

    if (entry && entry.id && entry.status === 'eliminated') {
      fillTournamentRevivePanel(entry.id, () => renderTournament(params));
    }
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/',
    );
  }
}

/* ---------- My picks / Board ---------- */
async function renderMyPicks(params) {
  if (!requireAuth('/my-picks')) return;
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载选人轨迹…</p></div>`, '/pick-day');
  try {
    const res = await Api.getPickHistory(params.entryId, params.tournamentId);
    const data = res.data || {};
    const days = data.timeline || data.days || data.history || [];
    const tourName = data.tournament?.name || data.tournamentName || '我的选人';
    const entryLead =
      entrySummaryZh(data.entry || { status: data.entryStatus, draw: data.entry?.draw }) ||
      '选人记录';
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <p class="muted" style="margin:0 0 8px"><a href="${pickScheduleHref(params.tournamentId)}">返回赛程</a></p>
          <h1>${esc(tourName)}</h1>
          <p class="lead">${esc(entryLead)}</p>
        </div>
      </div>
      <div class="panel">
        <div class="card-list">
          ${
            days.length
              ? days
                  .map((d) => {
                    const pick = d.pick || {};
                    const result = d.result || {};
                    return `
            <div class="card">
              <div class="title">第 ${esc(d.dayIndex || d.day || d.t)} 日 · ${esc(d.dayLabel || d.roundLabel || '')}
                ${result.outcome === 'survived' ? ' · 幸存' : result.outcome === 'eliminated' ? ' · 出局' : result.outcome === 'withdrawn' ? ' · 退赛' : result.outcome ? ` · ${esc(result.outcome)}` : ''}</div>
              <div class="meta">主选 ${esc(pick.playerName || result.playerName || '—')}
                ${result.points != null ? ` · ${esc(result.points)} 分` : ''}</div>
            </div>`;
                  })
                  .join('')
              : '<p class="empty">暂无记录</p>'
          }
        </div>
      </div>`,
      '/pick-day',
    );
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/pick-day',
    );
  }
}

async function renderBoard(params) {
  if (!requireAuth(`/board?id=${params.id || ''}`)) return;
  const id = params.id;
  if (!id) {
    go('/');
    return;
  }
  // 与站详情合并：本站榜就是赛事页
  go(`/tournament?id=${encodeURIComponent(id)}`);
}

function rankGenderLabel(tour) {
  return String(tour || 'ATP').toUpperCase() === 'WTA' ? '女子' : '男子';
}

function formatPrize(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

/* ---------- Rank ---------- */
async function renderRank(params) {
  if (!requireAuth('/rank')) return;
  const tour = (params.tour || 'ATP').toUpperCase();
  const gender = rankGenderLabel(tour);
  const board = (params.board || 'points').toLowerCase() === 'prize' ? 'prize' : 'points';
  const disc = (params.disc || 'singles').toLowerCase();
  const mode = (params.mode || 'world').toLowerCase();
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载排名…</p></div>`, '/rank');
  try {
    let rows = [];
    let lead = '';
    const dmode = (params.dmode || 'individual').toLowerCase();
    if (board === 'prize') {
      const res = await Api.getPrizeRank(tour);
      const data = res.data || {};
      rows = data.rows || [];
      lead = `${gender} · ${tour} · 奖金`;
    } else if (disc === 'doubles') {
      if (dmode === 'team') {
        const res = await Api.getDoublesTeamRank(tour);
        const data = res.data || {};
        rows = (data.board || []).map((r, i) => ({
          rank: i + 1,
          nickname: `${r.nicknameA} / ${r.nicknameB}`,
          points: r.total,
        }));
        lead = `${gender} · ${tour} · 双打组合榜（最好 ${tour === 'ATP' ? 19 : 12} 站）`;
      } else {
        const res = await Api.getDoublesIndividualRank(tour);
        const data = res.data || {};
        rows = (data.board || []).map((r, i) => ({
          rank: i + 1,
          userId: r.userId,
          nickname: r.nickname,
          points: r.total,
        }));
        lead = `${gender} · ${tour} · 双打个人榜（最好 ${tour === 'ATP' ? 18 : 12} 站）`;
      }
    } else {
      const res = await Api.getSeasonRank(tour, mode);
      const data = res.data || {};
      rows = data.rows || data.ranking || data.users || [];
      lead = `${gender} · ${tour} · ${mode === 'champion' ? '冠军积分' : '世界积分'}`;
    }
    const scoreHead = board === 'prize' ? '奖金' : '积分';
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <h1>赛季排名</h1>
          <p class="lead">${esc(lead)}</p>
        </div>
        <div class="row">
          <div class="seg" id="tour-seg">
            <button type="button" data-tour="ATP" class="${tour === 'ATP' ? 'active' : ''}">男子</button>
            <button type="button" data-tour="WTA" class="${tour === 'WTA' ? 'active' : ''}">女子</button>
          </div>
          <div class="seg" id="board-seg">
            <button type="button" data-board="points" class="${board === 'points' ? 'active' : ''}">积分</button>
            <button type="button" data-board="prize" class="${board === 'prize' ? 'active' : ''}">奖金</button>
          </div>
          ${
            board === 'points'
              ? `<div class="seg" id="disc-seg">
            <button type="button" data-disc="singles" class="${disc === 'singles' ? 'active' : ''}">单打</button>
            <button type="button" data-disc="doubles" class="${disc === 'doubles' ? 'active' : ''}">双打</button>
          </div>`
              : ''
          }
          ${
            board === 'points' && disc === 'singles'
              ? `<div class="seg" id="mode-seg">
            <button type="button" data-mode="world" class="${mode === 'world' ? 'active' : ''}">世界</button>
            <button type="button" data-mode="champion" class="${mode === 'champion' ? 'active' : ''}">冠军</button>
          </div>`
              : board === 'points'
                ? `<div class="seg" id="dmode-seg">
            <button type="button" data-dmode="individual" class="${dmode === 'individual' ? 'active' : ''}">个人</button>
            <button type="button" data-dmode="team" class="${dmode === 'team' ? 'active' : ''}">组合</button>
          </div>`
                : ''
          }
        </div>
      </div>
      <div class="panel">
        <table class="table">
          <thead><tr><th>#</th><th>玩家</th><th>${scoreHead}</th></tr></thead>
          <tbody>
            ${
              rows
                .map(
                  (r, i) => `
              <tr>
                <td>${esc(r.rank || i + 1)}</td>
                <td>${
                  board === 'points' && disc === 'doubles'
                    ? esc(r.nickname || r.name)
                    : `<a href="#/rank-detail?userId=${encodeURIComponent(r.userId || r.id)}&tour=${tour}&mode=${mode}">${esc(r.nickname || r.name)}</a>`
                }</td>
                <td>${
                  board === 'prize'
                    ? esc(formatPrize(r.prize))
                    : esc(r.points ?? r.total ?? '—')
                }</td>
              </tr>`,
                )
                .join('') || '<tr><td colspan="3">暂无排名</td></tr>'
            }
          </tbody>
        </table>
        ${
          board === 'prize'
            ? `<p class="lead" style="margin:12px 0 0">累计本线单打与双打已获奖金；与钱包余额无关。</p>`
            : ''
        }
      </div>`,
      '/rank',
    );
    const rankQs = (extra = {}) => {
      const q = new URLSearchParams({
        tour: extra.tour || tour,
        board: extra.board || board,
        disc: extra.disc || disc,
        mode: extra.mode || mode,
        dmode: extra.dmode || dmode,
      });
      return `/rank?${q.toString()}`;
    };
    document.getElementById('board-seg')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () => go(rankQs({ board: b.getAttribute('data-board') })));
    });
    document.getElementById('disc-seg')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () =>
        go(rankQs({ disc: b.getAttribute('data-disc'), board: 'points' })),
      );
    });
    document.getElementById('tour-seg')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () => go(rankQs({ tour: b.getAttribute('data-tour') })));
    });
    document.getElementById('mode-seg')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () =>
        go(rankQs({ mode: b.getAttribute('data-mode'), disc: 'singles', board: 'points' })),
      );
    });
    document.getElementById('dmode-seg')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () =>
        go(rankQs({ dmode: b.getAttribute('data-dmode'), disc: 'doubles', board: 'points' })),
      );
    });
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/rank',
    );
  }
}

async function renderRankDetail(params) {
  if (!requireAuth('/rank-detail')) return;
  const userId = params.userId;
  const tour = (params.tour || 'ATP').toUpperCase();
  const mode = (params.mode || 'world').toLowerCase();
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载明细…</p></div>`, '/rank');
  try {
    const res = await Api.getSeasonUserDetail(userId, tour, mode);
    const data = res.data || {};
    const counted = data.counted || data.stations || data.events || [];
    const dropped = data.dropped || [];
    app.innerHTML = shell(
      `
      <div class="panel">
        <h2>${esc(data.nickname || '玩家明细')}</h2>
        <p class="lead">${rankGenderLabel(tour)} · ${tour} · ${mode === 'champion' ? '冠军积分' : '世界积分'} · 总分 ${esc(data.points ?? data.total ?? '—')}</p>
        <h3>计入</h3>
        <div class="card-list">
          ${
            counted
              .map(
                (s) => `
            <div class="card">
              <div class="title">${esc(s.name || s.tournamentName)}</div>
              <div class="meta">${esc(s.points ?? 0)} 分 · ${esc(s.level || '')}</div>
            </div>`,
              )
              .join('') || '<p class="empty">无</p>'
          }
        </div>
        ${
          dropped.length
            ? `<h3 style="margin-top:16px">未计入</h3><div class="card-list">${dropped
                .map(
                  (s) => `
              <div class="card">
                <div class="title">${esc(s.name || s.tournamentName)}</div>
                <div class="meta">${esc(s.points ?? 0)} 分</div>
              </div>`,
                )
                .join('')}</div>`
            : ''
        }
      </div>`,
      '/rank',
    );
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/rank',
    );
  }
}

/* ---------- Bag / Shop / Mine / Rules ---------- */
function inventoryCards(payload) {
  return enrichCards(
    payload?.reviveCards || payload?.cards || payload?.items || [],
  );
}

function groupCardCounts(cards) {
  const map = new Map();
  (cards || []).forEach((c) => {
    const disc = c.discipline === 'doubles' ? 'doubles' : 'singles';
    const key = `${disc}|${c.level || 0}|${c.maxRound || 'QF'}|${c.title || ''}`;
    if (!map.has(key)) {
      map.set(key, {
        title: c.title || '复活卡',
        discipline: disc,
        level: c.level,
        maxRound: c.maxRound || 'QF',
        imageUrl: c.imageUrl,
        accent: c.accent,
        total: 0,
        available: 0,
        used: 0,
      });
    }
    const row = map.get(key);
    row.total += 1;
    if (c.status === 'available' || c.status === 'unused') row.available += 1;
    else if (c.status === 'used') row.used += 1;
  });
  return Array.from(map.values()).sort(
    (a, b) =>
      (a.discipline === 'doubles') - (b.discipline === 'doubles') ||
      Number(b.level || 0) - Number(a.level || 0),
  );
}

const STATUS_ZH = {
  available: '可用',
  unused: '可用',
  used: '已用',
  expired: '过期',
};

function closeModal() {
  document.getElementById('app-modal')?.remove();
}

function openModal({ title, bodyHtml, actions = [] }) {
  closeModal();
  const root = document.createElement('div');
  root.id = 'app-modal';
  root.className = 'modal-root';
  root.innerHTML = `
    <div class="modal-backdrop" data-modal-dismiss="1"></div>
    <div class="modal-card" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <h3 class="modal-title">${esc(title)}</h3>
      <div class="modal-body">${bodyHtml}</div>
      <div class="modal-actions">
        ${actions
          .map(
            (a) =>
              `<button type="button" class="btn ${a.ghost ? 'ghost' : ''} ${a.sm ? 'sm' : ''}" data-modal-action="${esc(a.id)}">${esc(a.label)}</button>`,
          )
          .join('')}
      </div>
    </div>`;
  document.body.appendChild(root);
  root.querySelector('[data-modal-dismiss]')?.addEventListener('click', closeModal);
  root.querySelectorAll('[data-modal-action]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-modal-action');
      const action = actions.find((a) => a.id === id);
      action?.onClick?.(btn);
    });
  });
  return root;
}

/** 居中提示弹窗（用于余额不足等需明确确认的提示） */
function openAlert({ title = '提示', message, okLabel = '知道了' } = {}) {
  return openModal({
    title,
    bodyHtml: `<p style="margin:0;line-height:1.55">${esc(message || '')}</p>`,
    actions: [
      {
        id: 'ok',
        label: okLabel,
        onClick: () => closeModal(),
      },
    ],
  });
}

function openRegisterModal(tournamentId, onDone) {
  const root = openModal({
    title: '确认报名',
    bodyHtml: `
      <p class="reg-modal-lead">请选择本站报名方式，确认后提交。</p>
      <div class="reg-option-list" role="group" aria-label="报名选项">
        <label class="reg-option" data-reg-option="qual">
          <input type="checkbox" id="reg-start-qual" class="reg-option-input" />
          <span class="reg-option-mark" aria-hidden="true"></span>
          <span class="reg-option-copy">
            <span class="reg-option-title">从本站资格赛打起</span>
            <span class="reg-option-desc">直接进入资格赛，不参与正赛排序，也不占资格赛调剂名额。</span>
          </span>
        </label>
        <label class="reg-option is-on" data-reg-option="reassign" id="reg-reassign-option">
          <input type="checkbox" id="reg-accept" class="reg-option-input" checked />
          <span class="reg-option-mark" aria-hidden="true"></span>
          <span class="reg-option-copy">
            <span class="reg-option-title">服从调剂</span>
            <span class="reg-option-desc">正赛名额不足时，可先调至其他站正赛；仍满则优先本站资格赛，再调其他站资格赛。</span>
          </span>
        </label>
      </div>
      <p class="reg-modal-note" id="reg-modal-note">未勾选服从调剂时，超出正赛名额将留在本站资格赛。</p>
    `,
    actions: [
      {
        id: 'cancel',
        label: '取消',
        ghost: true,
        onClick: () => closeModal(),
      },
      {
        id: 'confirm',
        label: '确认报名',
        onClick: async (btn) => {
          btn.disabled = true;
          const startQual = !!document.getElementById('reg-start-qual')?.checked;
          const accept = !!document.getElementById('reg-accept')?.checked;
          try {
            const r = await Api.registerTournament(tournamentId, accept, startQual);
            toast((r.data && r.data.message) || '报名成功');
            closeModal();
            onDone?.();
          } catch (err) {
            toast(err.message || '报名失败');
            btn.disabled = false;
          }
        },
      },
    ],
  });

  let acceptBeforeQual = true;
  const syncRegOptions = () => {
    const startQual = !!document.getElementById('reg-start-qual')?.checked;
    const acceptInput = document.getElementById('reg-accept');
    const note = document.getElementById('reg-modal-note');
    if (acceptInput) {
      if (startQual) {
        if (!acceptInput.disabled) acceptBeforeQual = !!acceptInput.checked;
        acceptInput.checked = false;
        acceptInput.disabled = true;
      } else {
        acceptInput.disabled = false;
        acceptInput.checked = acceptBeforeQual;
      }
    }
    if (note) {
      note.textContent = startQual
        ? '已选择从资格赛打起：将直接进入本站资格赛，调剂选项暂不适用。'
        : acceptInput?.checked
          ? '已勾选服从调剂：超出正赛名额时可调往其他站。'
          : '未勾选服从调剂时，超出正赛名额将留在本站资格赛。';
    }
    root.querySelectorAll('.reg-option').forEach((el) => {
      const input = el.querySelector('.reg-option-input');
      el.classList.toggle('is-on', !!input?.checked);
      el.classList.toggle('is-disabled', !!input?.disabled);
    });
  };

  document.getElementById('reg-start-qual')?.addEventListener('change', syncRegOptions);
  document.getElementById('reg-accept')?.addEventListener('change', () => {
    const acceptInput = document.getElementById('reg-accept');
    if (acceptInput && !acceptInput.disabled) acceptBeforeQual = !!acceptInput.checked;
    syncRegOptions();
  });
  syncRegOptions();
}

function openShopBuyModal(sku, wallet, { requireLogin = false } = {}) {
  const title = sku.title || sku.name || sku.label || '复活卡';
  const price = Number(sku.price ?? 0);
  const bal = Number(wallet ?? 0);
  const quotaLine = shopQuotaText(sku);
  openModal({
    title: '购买复活卡',
    bodyHtml: `
      <div class="shop-buy-preview">
        <img src="${esc(sku.imageUrl)}" alt="${esc(title)}" />
        <div>
          <div class="title">${esc(title)}</div>
          <div class="meta">价格 ${esc(price)} 虚拟币</div>
          <div class="meta">当前余额 ${esc(bal)} 虚拟币</div>
          ${quotaLine ? `<div class="meta">${esc(quotaLine)}</div>` : ''}
        </div>
      </div>`,
    actions: [
      {
        id: 'cancel',
        label: '取消',
        ghost: true,
        onClick: () => closeModal(),
      },
      {
        id: 'buy',
        label: '购买',
        onClick: async (btn) => {
          if (requireLogin || !getToken()) {
            closeModal();
            go(`/login?next=${encodeURIComponent('/shop')}`);
            return;
          }
          if (sku.soldOut || Number(sku.annualRemaining ?? 1) <= 0) {
            openAlert({
              title: '本年已买满',
              message: `「${title}」本年度购买次数已用完（上限 ${sku.annualLimit ?? '—'} 张）。夺冠发放不计入购买次数。`,
            });
            return;
          }
          if (bal < price) {
            openAlert({
              title: '虚拟币不足',
              message: `购买「${title}」需要 ${price} 虚拟币，当前余额 ${bal}。`,
            });
            return;
          }
          btn.disabled = true;
          try {
            const r = await Api.buyReviveCard(sku.skuId || sku.id);
            closeModal();
            openAlert({
              title: '购买成功',
              message: (r.data && r.data.message) || `已购买「${title}」`,
            });
            renderShop();
          } catch (err) {
            const msg = err.message || '购买失败';
            const titleMap = msg.includes('虚拟币不足')
              ? '虚拟币不足'
              : msg.includes('购买次数') || msg.includes('已用完')
                ? '本年已买满'
                : '购买失败';
            openAlert({
              title: titleMap,
              message: msg,
            });
          }
        },
      },
    ],
  });
}

async function fillTournamentRevivePanel(entryId, onDone) {
  const panel = document.getElementById('revive-panel');
  const hint = document.getElementById('revive-hint');
  const grid = document.getElementById('revive-cards');
  if (!panel || !hint || !grid) return;
  panel.hidden = false;
  try {
    const [eligRes, invRes] = await Promise.all([
      Api.getReviveEligibility(entryId),
      Api.getInventory(),
    ]);
    const elig = eligRes.data || {};
    const invCards = inventoryCards(invRes.data || {}).filter((c) => c.status === 'available');
    const list = enrichCards(elig.usableCards || []).length
      ? enrichCards(elig.usableCards || [])
      : invCards;
    if (!elig.ok) {
      hint.textContent = elig.reason || '当前不可使用复活卡';
      if ((elig.reason || '').includes('无可用复活卡') || !list.length) {
        hint.innerHTML = `${esc(elig.reason || '当前不可使用复活卡')} · <a href="#/shop">去商店</a>`;
      }
      grid.innerHTML = '';
      return;
    }
    if (!list.length) {
      hint.innerHTML = '暂无可用复活卡，可先去 <a href="#/shop">商店</a> 购买';
      grid.innerHTML = '';
      return;
    }
    const auto = elig.autoPick;
    hint.textContent = auto
      ? `可复活 · 代选 ${auto.playerName || ''} · 选一张卡使用`
      : '选择一张复活卡用于本站';
    grid.innerHTML = list
      .map(
        (c) => `
      <div class="revive-card">
        <img src="${esc(c.imageUrl)}" alt="" />
        <div class="body">
          <div class="title">${esc(c.title || c.label || '复活卡')}</div>
          <div class="meta">${esc(c.maxRound || 'QF')} · Lv.${esc(c.level || '')}</div>
          <button class="btn sm" style="margin-top:8px" data-use-card="${esc(c.id)}">对本站使用</button>
        </div>
      </div>`,
      )
      .join('');
    grid.querySelectorAll('[data-use-card]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const cardId = btn.getAttribute('data-use-card');
        if (!confirm('确认对本站使用这张复活卡？')) return;
        try {
          await Api.useRevive(entryId, cardId);
          toast('复活成功');
          onDone?.();
        } catch (err) {
          toast(err.message || '复活失败');
        }
      });
    });
  } catch (err) {
    hint.textContent = err.message || '复活信息加载失败';
    grid.innerHTML = '';
  }
}

const GUEST_SHOP_SECTIONS = [
  {
    discipline: 'singles',
    title: '单打复活卡',
    items: [
      { id: 'sku-qual-q2', level: 250, maxRound: 'Q2', price: 5000, annualLimit: 4, discipline: 'singles' },
      { id: 'sku-250-qf', level: 250, maxRound: 'QF', price: 10000, annualLimit: 4, discipline: 'singles' },
      { id: 'sku-500-qf', level: 500, maxRound: 'QF', price: 20000, annualLimit: 4, discipline: 'singles' },
      { id: 'sku-1000-qf', level: 1000, maxRound: 'QF', price: 50000, annualLimit: 4, discipline: 'singles' },
      { id: 'sku-gs-qf', level: 2000, maxRound: 'QF', price: 100000, annualLimit: 2, discipline: 'singles' },
    ],
  },
  {
    discipline: 'doubles',
    title: '双打复活卡',
    items: [
      { id: 'sku-d-250-qf', level: 250, maxRound: 'QF', price: 10000, annualLimit: 4, discipline: 'doubles' },
      { id: 'sku-d-500-qf', level: 500, maxRound: 'QF', price: 20000, annualLimit: 4, discipline: 'doubles' },
      { id: 'sku-d-1000-qf', level: 1000, maxRound: 'QF', price: 50000, annualLimit: 4, discipline: 'doubles' },
      { id: 'sku-d-gs-qf', level: 2000, maxRound: 'QF', price: 100000, annualLimit: 2, discipline: 'doubles' },
    ],
  },
].map((sec) => ({
  ...sec,
  items: sec.items.map((s) =>
    enrichCard({
      ...s,
      skuId: s.id,
      annualRemaining: s.annualLimit,
      annualPurchased: 0,
    }),
  ),
}));

function shopQuotaText(sku) {
  const limit = Number(sku.annualLimit ?? 0);
  if (!limit) return '';
  const track = sku.disciplineLabel || (sku.discipline === 'doubles' ? '双打' : '单打');
  if (sku.annualRemaining == null) return `${track}每年可买 ${limit} 张`;
  const left = Number(sku.annualRemaining);
  return left > 0
    ? `${track}本年还可买 ${left}/${limit}`
    : `${track}本年已买满 ${limit} 张`;
}

function paintShopGrid(sections, wallet, { guest = false, note = '' } = {}) {
  const flat = [];
  const panels = (sections || [])
    .map((sec) => {
      const items = enrichCards(sec.items || []);
      const start = flat.length;
      items.forEach((s) => flat.push(s));
      return `
      <div class="panel">
        <h3 style="margin-top:0">${esc(sec.title || (sec.discipline === 'doubles' ? '双打复活卡' : '单打复活卡'))}</h3>
        <div class="revive-grid" style="margin-top:12px">
          ${
            items
              .map(
                (s, i) => `
            <button type="button" class="revive-card" data-shop-idx="${start + i}" ${
              s.soldOut ? 'disabled style="opacity:.55"' : ''
            }>
              <img src="${esc(s.imageUrl)}" alt="${esc(s.title || '')}" loading="eager" decoding="async" />
              <div class="body">
                <div class="title">${esc(s.title || s.name || s.label)}</div>
                <div class="meta">${esc(s.price ?? '—')} 币</div>
                <div class="meta">${esc(shopQuotaText(s))}</div>
              </div>
            </button>`,
              )
              .join('') || '<p class="empty">暂无商品</p>'
          }
        </div>
      </div>`;
    })
    .join('');
  app.innerHTML = shell(
    `
    <div class="page-head">
      <div>
        <h1>商店</h1>
        <p class="lead">${
          guest
            ? `<a href="#/login?next=${encodeURIComponent('/shop')}">登录后购买</a>`
            : `余额 ${esc(wallet)} 虚拟币 · <a href="#/mine">我的</a>`
        }</p>
        ${note ? `<p class="muted" style="margin:8px 0 0">${esc(note)}</p>` : ''}
      </div>
    </div>
    ${panels || '<div class="panel"><p class="empty">暂无商品</p></div>'}`,
    '/shop',
  );
  app.querySelectorAll('[data-shop-idx]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const idx = Number(btn.getAttribute('data-shop-idx'));
      const sku = flat[idx];
      if (!sku) return;
      openShopBuyModal(sku, wallet, { requireLogin: guest });
    });
  });
}

async function renderShop() {
  if (!getToken()) {
    paintShopGrid(GUEST_SHOP_SECTIONS, 0, {
      guest: true,
      note: '单打与双打购买额度分开计算。每年各大级别限额见商品卡。',
    });
    return;
  }
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载商店…</p></div>`, '/shop');
  try {
    const shopRes = await Api.getReviveShop();
    const shop = shopRes.data || {};
    let sections = shop.sections;
    if (!sections || !sections.length) {
      const skus = enrichCards(shop.items || shop.skus || []);
      sections = [
        {
          discipline: 'singles',
          title: '单打复活卡',
          items: skus.filter((s) => s.discipline !== 'doubles'),
        },
        {
          discipline: 'doubles',
          title: '双打复活卡',
          items: skus.filter((s) => s.discipline === 'doubles'),
        },
      ].filter((s) => s.items.length);
    } else {
      sections = sections.map((sec) => ({
        ...sec,
        items: enrichCards(sec.items || []),
      }));
    }
    paintShopGrid(sections, shop.wallet ?? 0, {
      guest: false,
      note:
        shop.note ||
        '单打与双打购买额度分开计算。每一自然年、每一分轨：大满贯 2 张；大师赛 / 500 / 250（及单打资格赛）各 4 张。夺冠发放不计入。',
    });
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/shop',
    );
  }
}

async function renderMine() {
  if (!requireAuth('/mine')) return;
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载…</p></div>`, '/mine');
  try {
    const [mineRes, invRes, secRes] = await Promise.all([
      Api.getMine(),
      Api.getInventory(),
      Auth.mySecurity().catch(() => ({ data: { configured: false, questions: [] } })),
    ]);
    const mine = mineRes.data || {};
    const inv = invRes.data || {};
    const security = secRes.data || {};
    const cards = inventoryCards(inv);
    const groups = groupCardCounts(cards);
    const available = Number(
      inv.availableCount ?? cards.filter((c) => c.status === 'available').length,
    );
    const availSingles = cards.filter(
      (c) =>
        (c.status === 'available' || c.status === 'unused') && c.discipline !== 'doubles',
    ).length;
    const availDoubles = cards.filter(
      (c) =>
        (c.status === 'available' || c.status === 'unused') && c.discipline === 'doubles',
    ).length;
    const entries = []
      .concat(mine.entries || [])
      .concat(mine.eliminatedEntries || []);
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <h1>${esc(mine.nickname || getUser()?.nickname || '我的')}</h1>
          <p class="lead">钱包 ${esc(mine.wallet ?? inv.wallet ?? 0)} · 可用 ${esc(available)} 张（单打 ${esc(availSingles)} · 双打 ${esc(availDoubles)}）· <a href="#/shop">去商店</a></p>
        </div>
        <div class="row">
          <button class="btn ghost sm" id="change-password">修改密码</button>
          <button class="btn ghost sm" id="change-security">密保问题</button>
          <button class="btn ghost sm" id="logout">退出登录</button>
        </div>
      </div>
      ${
        security.configured
          ? ''
          : `<div class="panel"><p class="lead" style="margin:0">尚未设置密保。设置后可用密保找回密码，答对 3 题中的 2 题即可重置。</p>
             <div class="row" style="margin-top:12px"><button class="btn sm" id="setup-security">设置密保</button></div></div>`
      }
      <div class="panel">
        <h3>报名</h3>
        <div class="card-list">
          ${
            entries
              .map(
                (e) => `
            <a class="card" href="#/tournament?id=${encodeURIComponent(e.tournamentId)}">
              <div class="title">${esc(e.tournamentName || e.name || e.tournamentId)}</div>
              <div class="meta">${esc(entrySummaryZh(e))}</div>
            </a>`,
              )
              .join('') || '<p class="empty">暂无报名</p>'
          }
        </div>
      </div>
      <div class="panel">
        <h3>物品</h3>
        <div class="card-list">
          ${
            groups.length
              ? groups
                  .map(
                    (g) => `
            <div class="card bag-row">
              <img class="bag-thumb" src="${esc(g.imageUrl)}" alt="" />
              <div>
                <div class="title">${esc(g.title)}</div>
                <div class="meta">可用 ${esc(g.available)} · 合计 ${esc(g.total)}${g.used ? ` · 已用 ${esc(g.used)}` : ''}</div>
              </div>
              <div class="bag-count">${esc(g.available)}</div>
            </div>`,
                  )
                  .join('')
              : '<p class="empty">暂无复活卡，去商店看看</p>'
          }
        </div>
        ${
          cards.length
            ? `<div class="revive-grid" style="margin-top:14px">
          ${cards
            .map(
              (c) => `
            <div class="revive-card">
              <img src="${esc(c.imageUrl)}" alt="" />
              <div class="body">
                <div class="title">${esc(c.title)}</div>
                <div class="meta">${esc(STATUS_ZH[c.status] || c.status || '—')} · ${esc(c.maxRound || 'QF')}</div>
              </div>
            </div>`,
            )
            .join('')}
        </div>`
            : ''
        }
      </div>`,
      '/mine',
    );
    document.getElementById('change-password')?.addEventListener('click', () => {
      openChangePasswordModal();
    });
    const openSec = () => openSecurityModal(security);
    document.getElementById('change-security')?.addEventListener('click', openSec);
    document.getElementById('setup-security')?.addEventListener('click', openSec);
    document.getElementById('logout')?.addEventListener('click', () => {
      clearSession();
      go('/login');
    });
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/mine',
    );
  }
}

function openChangePasswordModal() {
  openModal({
    title: '修改密码',
    bodyHtml: `
      <form id="change-password-form" class="stack" style="margin:0">
        <div class="field">
          <label>当前密码</label>
          <input name="currentPassword" type="password" autocomplete="current-password" minlength="8" maxlength="16" required />
        </div>
        <div class="field">
          <label>新密码（8–16 位，字母+数字）</label>
          <input name="newPassword" type="password" autocomplete="new-password" minlength="8" maxlength="16" pattern="(?=.*[A-Za-z])(?=.*\\d).{8,16}" title="8–16 位，须同时包含字母和数字" required />
        </div>
        <div class="field">
          <label>确认新密码</label>
          <input name="confirmPassword" type="password" autocomplete="new-password" minlength="8" maxlength="16" required />
        </div>
        <p class="error" id="change-password-error" hidden></p>
      </form>`,
    actions: [
      {
        id: 'cancel',
        label: '取消',
        ghost: true,
        onClick: () => closeModal(),
      },
      {
        id: 'submit',
        label: '确认修改',
        onClick: async (btn) => {
          const form = document.getElementById('change-password-form');
          const errEl = document.getElementById('change-password-error');
          if (!form) return;
          const fd = new FormData(form);
          const currentPassword = String(fd.get('currentPassword') || '');
          const newPassword = String(fd.get('newPassword') || '');
          const confirmPassword = String(fd.get('confirmPassword') || '');
          const showErr = (msg) => {
            if (!errEl) return;
            errEl.hidden = !msg;
            errEl.textContent = msg || '';
          };
          if (!currentPassword || !newPassword) {
            showErr('请填写当前密码与新密码');
            return;
          }
          if (newPassword !== confirmPassword) {
            showErr('两次输入的新密码不一致');
            return;
          }
          if (newPassword === currentPassword) {
            showErr('新密码不能与当前密码相同');
            return;
          }
          btn.disabled = true;
          try {
            const r = await Auth.changePassword(currentPassword, newPassword);
            toast((r.data && r.data.message) || '密码已修改');
            closeModal();
          } catch (err) {
            showErr(err.message || '修改失败');
            btn.disabled = false;
          }
        },
      },
    ],
  });
}

async function openSecurityModal(security = {}) {
  const catalog = await loadSecurityCatalog();
  const selected = (security.questions || []).map((q) => q.id);
  openModal({
    title: security.configured ? '修改密保问题' : '设置密保问题',
    bodyHtml: `
      <form id="security-form" class="stack" style="margin:0">
        <div class="field">
          <label>当前密码</label>
          <input name="currentPassword" type="password" autocomplete="current-password" minlength="8" maxlength="16" required />
        </div>
        ${securitySetupHtml(catalog, 'mine', selected)}
        <p class="error" id="security-error" hidden></p>
      </form>`,
    actions: [
      { id: 'cancel', label: '取消', ghost: true, onClick: () => closeModal() },
      {
        id: 'submit',
        label: '保存',
        onClick: async (btn) => {
          const form = document.getElementById('security-form');
          const errEl = document.getElementById('security-error');
          if (!form) return;
          const fd = new FormData(form);
          const currentPassword = String(fd.get('currentPassword') || '');
          const securityQuestions = collectSecurityAnswers(form, 'mine');
          const showErr = (msg) => {
            if (!errEl) return;
            errEl.hidden = !msg;
            errEl.textContent = msg || '';
          };
          if (!currentPassword) {
            showErr('请填写当前密码');
            return;
          }
          if (securityQuestions.some((q) => !q.questionId || !q.answer)) {
            showErr('请完整填写 3 个密保问题和答案');
            return;
          }
          if (new Set(securityQuestions.map((q) => q.questionId)).size !== 3) {
            showErr('3 个密保问题不能重复');
            return;
          }
          btn.disabled = true;
          try {
            const r = await Auth.updateSecurity(currentPassword, securityQuestions);
            toast((r.data && r.data.message) || '密保已保存');
            closeModal();
            renderMine();
          } catch (err) {
            showErr(err.message || '保存失败');
            btn.disabled = false;
          }
        },
      },
    ],
  });
  bindSecuritySelects(document.getElementById('security-form'));
}

function rulesSectionsHtml(sections) {
  return (sections || [])
    .map(
      (sec) => `
    <section class="rules-section">
      <h3>${esc(sec.title || '')}</h3>
      <ul>${(sec.lines || []).map((l) => `<li>${esc(l)}</li>`).join('')}</ul>
    </section>`,
    )
    .join('');
}

async function renderRules() {
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载规则…</p></div>`, '/rules');
  let sections = [];
  try {
    const res = await Api.getRulesSummary();
    const data = res.data;
    if (Array.isArray(data)) sections = data;
    else if (data?.sections) sections = data.sections;
  } catch {
    sections = [];
  }
  const looksLegacy =
    sections.length <= 2 &&
    sections.some(
      (s) =>
        String(s.title || '').includes('核心玩法') ||
        String(s.title || '').includes('当前版本'),
    );
  if (!sections.length || looksLegacy) {
    sections = [
      {
        title: '载入失败',
        lines: ['未能取得完整规则文本，请强制刷新后重试。'],
      },
    ];
  }
  app.innerHTML = shell(
    `
    <div class="page-head">
      <div>
        <h1>游戏规则</h1>
      </div>
    </div>
    <div class="panel rules-doc">
      ${rulesSectionsHtml(sections)}
    </div>`,
    '/rules',
  );
}

/* ---------- Router ---------- */
async function render() {
  const { path, params } = route();
  if (path === '/login') return renderLogin(params);
  if (path === '/' || path === '/home' || path === '/calendar') return renderCalendar(params);
  if (path === '/tournament') return renderTournament(params);
  if (path === '/pick-day') return renderPickDay(params);
  if (path === '/pick') return renderPick(params);
  if (path === '/doubles-pick') return renderDoublesPick(params);
  if (path === '/my-picks') return renderMyPicks(params);
  if (path === '/board') return renderBoard(params);
  if (path === '/rank') return renderRank(params);
  if (path === '/rank-detail') return renderRankDetail(params);
  if (path === '/bag' || path === '/items' || path === '/inventory') return go('/mine');
  if (path === '/shop') return renderShop();
  if (path === '/mine') return renderMine();
  if (path === '/rules') return renderRules();
  go('/');
}

window.addEventListener('hashchange', () => {
  stopPickRefresh();
  render().catch((err) => {
    console.error(err);
    toast(err.message || '页面错误');
  });
});

render().catch((err) => {
  console.error(err);
  app.innerHTML = `<div class="panel"><p class="error">${esc(err.message)}</p></div>`;
});
