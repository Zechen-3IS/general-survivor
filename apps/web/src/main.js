import { Api, Auth, getUser } from './api.js';
import { clearSession, getToken } from './auth.js';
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

function requireAuth(path) {
  if (getToken()) return true;
  go(`/login?next=${encodeURIComponent(path)}`);
  return false;
}

function shell(content, activeTab) {
  const user = getUser();
  const tabs = [
    ['/', '赛历'],
    ['/bag', '物品'],
    ['/shop', '商店'],
    ['/rank', '排名'],
    ['/mine', '我的'],
  ];
  const tabActive = activeTab === '/calendar' ? '/' : activeTab;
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
function renderLogin(params) {
  const mode = params.mode === 'register' ? 'register' : 'login';
  const next = params.next || '/';
  app.innerHTML = `
  <div class="login-wrap">
    <div class="panel login-card">
      <h1>签表<em>幸存者</em></h1>
      <p class="lead">${mode === 'register' ? '创建账号后即可报名参赛' : '使用昵称与密码登录你的账号'}</p>
      <form id="auth-form" class="stack">
        <div class="field">
          <label>昵称</label>
          <input name="nickname" autocomplete="username" maxlength="32" required />
        </div>
        <div class="field">
          <label>密码（8–16 位，字母+数字）</label>
          <input name="password" type="password" autocomplete="${mode === 'register' ? 'new-password' : 'current-password'}" minlength="8" maxlength="16" pattern="(?=.*[A-Za-z])(?=.*\\d).{8,16}" title="8–16 位，须同时包含字母和数字" required />
        </div>
        <p class="error" id="auth-error" hidden></p>
        <button class="btn" type="submit">${mode === 'register' ? '注册并进入' : '登录'}</button>
      </form>
      <div class="switch-auth">
        ${
          mode === 'register'
            ? '已有账号？ <button type="button" id="to-login">去登录</button>'
            : '还没有账号？ <button type="button" id="to-register">注册</button>'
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
  document.getElementById('auth-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const nickname = String(fd.get('nickname') || '').trim();
    const password = String(fd.get('password') || '');
    const errEl = document.getElementById('auth-error');
    errEl.hidden = true;
    try {
      if (mode === 'register') await Auth.register(nickname, password);
      else await Auth.login(nickname, password);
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
    const doneN = tournaments.filter((t) => t.finished).length;

    let html = `
      <div class="page-head">
        <div>
          <h1>2027 赛季赛历</h1>
          <p class="lead">${esc(data.counts?.total ?? tournaments.length)} 站 · 未结束按时间顺序 · 已结束 ${doneN} 站沉底 · ${tour}</p>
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
          <p class="lead">全年赛历为空，回退本周</p>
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
    const name =
      (pick && (pick.playerName || pick.playerId)) ||
      (result && result.playerName) ||
      '';
    let mark = '—';
    let markClass = 'mark-empty';
    if (outcome === 'survived') {
      mark = '幸存';
      markClass = 'mark-ok';
    } else if (outcome === 'eliminated') {
      mark = '出局';
      markClass = 'mark-out';
    } else if (name) {
      mark = '未结算';
      markClass = 'mark-muted';
    }
    return {
      dayLabel: cell.dayLabel || `D${cell.dayIndex}`,
      playerName: name || (mark === '—' ? '未选' : '—'),
      mark,
      markClass,
      hasPick: !!name,
      outcome,
    };
  });
  const pickTrail = timeline.filter((c) => c.outcome || c.hasPick);
  let summary = '';
  const drawTag = row.draw === 'qual' ? '资格赛' : '正赛';
  if (row.status === 'eliminated') {
    const out = pickTrail.find((c) => c.outcome === 'eliminated');
    summary = out ? `${out.dayLabel} 出局` : '已出局';
  } else if (row.status === 'alive') {
    const last = pickTrail[pickTrail.length - 1];
    summary = last ? `坚持到 ${last.dayLabel}` : '仍在赛';
  } else {
    summary = row.status || '';
  }
  return {
    ...row,
    drawTag,
    summary,
    pickTrail,
    trailText: pickTrail
      .map(
        (c) =>
          `${c.dayLabel} ${c.playerName}${c.outcome === 'eliminated' ? '✗' : c.outcome === 'survived' ? '✓' : ''}`,
      )
      .join(' → '),
  };
}

function boardListHtml(rows) {
  if (!rows.length) return '<p class="empty">暂无模拟选人数据</p>';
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
              <span class="board-summary">${esc(r.drawTag)} · ${esc(r.summary)}</span>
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
            ${r.trailText ? `<p class="trail-flat muted">${esc(r.trailText)}</p>` : ''}
          </div>
        </details>`,
        )
        .join('')}
    </div>`;
}

/* ---------- Tournament ---------- */
async function renderTournament(params) {
  if (!requireAuth(`/tournament?id=${params.id || ''}`)) return;
  const id = params.id;
  if (!id) {
    go('/');
    return;
  }
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载赛事与选人榜…</p></div>`, '/');
  try {
    const [tourRes, boardRes] = await Promise.all([
      Api.getTournament(id).catch((err) => ({ ok: false, message: err.message })),
      Api.getTournamentBoard(id, true).catch((err) => ({ ok: false, message: err.message })),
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
    const canRegister =
      tourRes.ok && !entry && (t.status === 'open' || t.canRegister !== false);
    const rawBoard = boardData.board || boardData.rows || [];
    const rows = rawBoard.map(formatBoardRow);
    const entryTotal = boardData.entryTotal ?? rows.length;
    const syncNote = boardData.syncError
      ? `同步告警：${boardData.syncError}`
      : boardData.note || '';

    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <p class="muted" style="margin:0 0 8px"><a href="#/">赛历</a> / 赛事</p>
          <h1>${esc(name)}</h1>
          <p class="lead">${esc(tour)} · ${esc(level)}${city ? ` · ${esc(city)}` : ''}</p>
        </div>
        <div class="row">
          <span class="pill">${esc(t.statusLabel || t.status || tourMeta.status || '')}</span>
          <span class="muted">报名 ${esc(t.entryCount ?? entryTotal)} / ${esc(t.capacity ?? '—')}</span>
        </div>
      </div>
      <div class="panel">
        ${t.blurb ? `<p class="lead" style="margin-top:0">${esc(t.blurb)}</p>` : ''}
        ${
          entry
            ? `<p>已报名 · ${esc(entry.draw || '')} · ${esc(entry.status || '')}</p>
               <div class="row" style="margin-top:12px">
                 <a class="btn ghost" href="#/my-picks?tournamentId=${encodeURIComponent(id)}&entryId=${encodeURIComponent(entry.id || '')}">我的选人记录</a>
                 <button class="btn danger" id="withdraw">退赛</button>
               </div>`
            : canRegister
              ? `<label class="row" style="margin:0 0 12px"><input type="checkbox" id="reassign" checked /> 服从调剂</label>
                 <button class="btn" id="register">报名本站</button>`
              : tourRes.ok
                ? `<p class="muted">${esc(t.registerBlockedReason || '当前不可报名')}</p>`
                : ''
        }
      </div>
      <div class="panel" id="revive-panel" hidden>
        <h3 style="margin-top:0">使用复活卡</h3>
        ${reviveRulesBoxHtml()}
        <p class="muted" id="revive-hint" style="margin-top:12px">加载复活资格…</p>
        <div class="revive-grid" id="revive-cards"></div>
      </div>
      <div class="panel">
        <div class="row" style="justify-content:space-between;margin-bottom:8px">
          <h3 style="margin:0">模拟选人榜</h3>
          <span class="muted">共 ${esc(entryTotal)} 人 · 点击展开轨迹</span>
        </div>
        ${syncNote ? `<p class="muted">${esc(syncNote)}</p>` : ''}
        ${
          boardRes.ok
            ? boardListHtml(rows)
            : `<p class="error">${esc(boardRes.message || '选人榜加载失败')}</p>`
        }
      </div>
    `,
      '/',
    );

    document.getElementById('register')?.addEventListener('click', async () => {
      const accept = document.getElementById('reassign')?.checked !== false;
      try {
        const r = await Api.registerTournament(id, accept);
        toast((r.data && r.data.message) || '报名成功');
        renderTournament(params);
      } catch (err) {
        toast(err.message || '报名失败');
      }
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
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载选人轨迹…</p></div>`, '/');
  try {
    const res = await Api.getPickHistory(params.entryId, params.tournamentId);
    const data = res.data || {};
    const days = data.timeline || data.days || data.history || [];
    const tourName = data.tournament?.name || data.tournamentName || '我的选人';
    const entryStatus = data.entry?.status || data.entryStatus || '';
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <h1>${esc(tourName)}</h1>
          <p class="lead">${esc(entryStatus) || '选人记录'}</p>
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
                ${result.outcome ? ` · ${esc(result.outcome)}` : ''}</div>
              <div class="meta">主选 ${esc(pick.playerName || result.playerName || '—')}
                ${result.points != null ? ` · ${esc(result.points)} 分` : ''}</div>
            </div>`;
                  })
                  .join('')
              : '<p class="empty">暂无记录</p>'
          }
        </div>
      </div>`,
      '/',
    );
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/',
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

/* ---------- Rank ---------- */
async function renderRank(params) {
  if (!requireAuth('/rank')) return;
  const tour = (params.tour || 'ATP').toUpperCase();
  const mode = (params.mode || 'world').toLowerCase();
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载排名…</p></div>`, '/rank');
  try {
    const res = await Api.getSeasonRank(tour, mode);
    const data = res.data || {};
    const rows = data.rows || data.ranking || data.users || [];
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <h1>赛季排名</h1>
          <p class="lead">${tour} · ${mode === 'champion' ? '冠军积分' : '世界积分'}</p>
        </div>
        <div class="row">
          <div class="seg" id="tour-seg">
            <button type="button" data-tour="ATP" class="${tour === 'ATP' ? 'active' : ''}">ATP</button>
            <button type="button" data-tour="WTA" class="${tour === 'WTA' ? 'active' : ''}">WTA</button>
          </div>
          <div class="seg" id="mode-seg">
            <button type="button" data-mode="world" class="${mode === 'world' ? 'active' : ''}">世界</button>
            <button type="button" data-mode="champion" class="${mode === 'champion' ? 'active' : ''}">冠军</button>
          </div>
        </div>
      </div>
      <div class="panel">
        <table class="table">
          <thead><tr><th>#</th><th>玩家</th><th>积分</th></tr></thead>
          <tbody>
            ${
              rows
                .map(
                  (r, i) => `
              <tr>
                <td>${esc(r.rank || i + 1)}</td>
                <td><a href="#/rank-detail?userId=${encodeURIComponent(r.userId || r.id)}&tour=${tour}&mode=${mode}">${esc(r.nickname || r.name)}</a></td>
                <td>${esc(r.points ?? r.total ?? '—')}</td>
              </tr>`,
                )
                .join('') || '<tr><td colspan="3">暂无排名</td></tr>'
            }
          </tbody>
        </table>
      </div>`,
      '/rank',
    );
    document.getElementById('tour-seg')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () =>
        go(`/rank?tour=${b.getAttribute('data-tour')}&mode=${mode}`),
      );
    });
    document.getElementById('mode-seg')?.querySelectorAll('button').forEach((b) => {
      b.addEventListener('click', () =>
        go(`/rank?tour=${tour}&mode=${b.getAttribute('data-mode')}`),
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
        <p class="lead">${tour} · ${mode === 'champion' ? '冠军积分' : '世界积分'} · 总分 ${esc(data.points ?? data.total ?? '—')}</p>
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
    const key = `${c.level || 0}|${c.maxRound || 'QF'}|${c.title || ''}`;
    if (!map.has(key)) {
      map.set(key, {
        title: c.title || '复活卡',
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
  return Array.from(map.values()).sort((a, b) => Number(b.level || 0) - Number(a.level || 0));
}

const STATUS_ZH = {
  available: '可用',
  unused: '可用',
  used: '已用',
  expired: '过期',
};

function reviveRulesBoxHtml() {
  return `
  <aside class="rules-callout" aria-label="复活卡规则">
    <h3>复活卡怎么用</h3>
    <ul>
      <li>只在<strong>本站出局之后</strong>、赛事还在进行中时使用；每站最多用一次。使用入口在<strong>对应赛事页</strong>。</li>
      <li>须等<strong>出局次日</strong>起才能用，并在<strong>下一比赛日当天结束前</strong>用掉；错过窗口或赛事已结束，就不能再复活。</li>
      <li>卡面标明可用的<strong>赛事级别</strong>（该级别及更低级别可用）和<strong>最晚轮次</strong>（该轮及更早可用）。最高只能用到四分之一决赛对应日，半决赛、决赛日不能用。</li>
      <li>使用后由系统在出局当天自动代选一名「当天获胜、排名最高、且你还没用过」的球员；代选成功则当天改为幸存，原消耗池保留。因无人可选被迫出局时不能复活。</li>
      <li>复活后本站<strong>不再分奖金</strong>。之后再出局时，出局前已拿到的分照算，复活后多活出来的那一段积分按卡面折扣折算（当前卡统一为八折）。</li>
      <li>新账号默认没有复活卡，可在商店用虚拟币购买；夺冠等途径也可能获得，细则以商店与赛果为准。</li>
    </ul>
  </aside>`;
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

async function renderBag() {
  if (!requireAuth('/bag')) return;
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载物品…</p></div>`, '/bag');
  try {
    const invRes = await Api.getInventory();
    const inv = invRes.data || {};
    const cards = inventoryCards(inv);
    const groups = groupCardCounts(cards);
    const available = Number(inv.availableCount ?? cards.filter((c) => c.status === 'available').length);
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <h1>物品</h1>
          <p class="lead">钱包 ${esc(inv.wallet ?? 0)} · 可用复活卡 ${esc(available)} 张 · <a href="#/shop">去商店</a></p>
        </div>
      </div>
      ${reviveRulesBoxHtml()}
      <div class="panel">
        <h3>复活卡数量</h3>
        <p class="muted" style="margin-top:0">使用请到对应赛事页（出局后）</p>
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
      </div>
      <div class="panel">
        <h3>明细</h3>
        <div class="revive-grid">
          ${
            cards.length
              ? cards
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
                  .join('')
              : '<p class="empty">无明细</p>'
          }
        </div>
      </div>`,
      '/bag',
    );
  } catch (err) {
    app.innerHTML = shell(
      `<div class="panel"><p class="error">${esc(err.message)}</p></div>`,
      '/bag',
    );
  }
}

async function renderShop() {
  if (!requireAuth('/shop')) return;
  app.innerHTML = shell(`<div class="panel"><p class="muted">加载商店…</p></div>`, '/shop');
  try {
    const shopRes = await Api.getReviveShop();
    const shop = shopRes.data || {};
    const skus = enrichCards(shop.items || shop.skus || []);
    const wallet = shop.wallet ?? 0;
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <h1>商店</h1>
          <p class="lead">余额 ${esc(wallet)} 虚拟币 · <a href="#/bag">看物品</a></p>
        </div>
      </div>
      ${reviveRulesBoxHtml()}
      <div class="panel">
        <p class="muted" style="margin-top:0">${esc(shop.note || '用虚拟币购买复活卡')}</p>
        <div class="revive-grid" style="margin-top:12px">
          ${
            skus
              .map(
                (s) => `
            <button class="revive-card" data-sku="${esc(s.skuId || s.id)}" ${s.affordable === false ? 'data-poor="1"' : ''}>
              <img src="${esc(s.imageUrl)}" alt="" />
              <div class="body">
                <div class="title">${esc(s.title || s.name || s.label)}</div>
                <div class="meta">${esc(s.price ?? '—')} 币${s.affordable === false ? ' · 余额不足' : ''}</div>
              </div>
            </button>`,
              )
              .join('') || '<p class="empty">暂无商品</p>'
          }
        </div>
      </div>`,
      '/shop',
    );
    app.querySelectorAll('[data-sku]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (btn.getAttribute('data-poor') === '1') {
          toast('虚拟币不足');
          return;
        }
        const skuId = btn.getAttribute('data-sku');
        const title =
          btn.querySelector('.title')?.textContent || '复活卡';
        if (!confirm(`确认购买「${title}」？`)) return;
        try {
          const r = await Api.buyReviveCard(skuId);
          toast((r.data && r.data.message) || '购买成功');
          renderShop();
        } catch (err) {
          toast(err.message || '购买失败');
        }
      });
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
    const [mineRes, invRes] = await Promise.all([Api.getMine(), Api.getInventory()]);
    const mine = mineRes.data || {};
    const inv = invRes.data || {};
    const available = Number(
      inv.availableCount ??
        inventoryCards(inv).filter((c) => c.status === 'available').length,
    );
    const entries = []
      .concat(mine.entries || [])
      .concat(mine.eliminatedEntries || []);
    app.innerHTML = shell(
      `
      <div class="page-head">
        <div>
          <h1>${esc(mine.nickname || getUser()?.nickname || '我的')}</h1>
          <p class="lead">钱包 ${esc(mine.wallet ?? inv.wallet ?? 0)} · 可用复活卡 ${esc(available)} 张</p>
        </div>
        <div class="row">
          <a class="btn sm" href="#/bag">物品</a>
          <a class="btn ghost sm" href="#/shop">商店</a>
          <a class="btn ghost sm" href="#/rules">规则</a>
          <button class="btn ghost sm" id="logout">退出登录</button>
        </div>
      </div>
      ${reviveRulesBoxHtml()}
      <div class="panel">
        <h3>我的报名</h3>
        <div class="card-list">
          ${
            entries
              .map(
                (e) => `
            <a class="card" href="#/tournament?id=${encodeURIComponent(e.tournamentId)}">
              <div class="title">${esc(e.tournamentName || e.name || e.tournamentId)}</div>
              <div class="meta">${esc(e.status)} · ${esc(e.draw || '')}</div>
            </a>`,
              )
              .join('') || '<p class="empty">暂无</p>'
          }
        </div>
      </div>`,
      '/mine',
    );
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

function fullRulesHtml() {
  const sections = [
    {
      title: '这是在玩什么',
      lines: [
        '签表幸存者：跟着 ATP / WTA 真实赛历开站。每一站里，你每天从当天比赛里挑一名球员；他赢了你就继续活，输了你就出局。',
        '活得越久，这一站分数越高。赛季总榜按各站成绩汇总。目前以网球为主。',
      ],
    },
    {
      title: '每天怎么选人',
      lines: [
        '每天选一场比赛里的一名球员，叫做「主选」。到官网显示这场比赛开始后，就不能再改。',
        '同一站里，每名球员最多只能被你选中一次。主选帮你活下来之后，这名球员进「已用过」名单，后面不能再选。',
        '你还可以另选一场不同的比赛作为「备选」。备选平时不算占用；只有真正用上、并靠它活下来时，备选球员才会进已用过名单。',
        '主选球员赛前退赛，或开打后第一盘之内退赛：自动改用备选。',
        '若是对手退赛、主选直接晋级且没有新对手：算你主选赢了，不用备选。若换了新对手：默认仍看主选；若你想改用备选，提交备选时要一并说明。',
        '主选和备选都救不了你时，按出局处理。',
      ],
    },
    {
      title: '怎么算赢、怎么算分',
      lines: [
        '当天生效的那名球员（主选，或已启用的备选）赢了 → 你幸存进下一天；输了（含第一盘之后自己退赛）→ 你出局。当天比赛没打完，等打完再判定。',
        '每一站有一串随比赛日升高的积分档。你活到哪一天，就按「活过的最后一天」那一档拿本站分；第一天就出局拿最低档。一路活到结束拿最高档。',
        '当地赛程结束后统一结算当天生死、分数和奖金；未完赛场次结束后再补。',
        '若当天所有出战球员你都已经用过、没法再选，叫做「无人可选」。此时出局，本站分会按「前几天分数」打个折结算，且不会高于你前一天本可拿到的分。这种情况不能用复活卡。',
      ],
    },
    {
      title: '赛季总榜怎么计',
      lines: [
        '按最近约 52 周排名，通常计入 18 站，年终赛事可多计一站；大满贯必须计入。',
        '若规则要求某站占位而你没报名，该站记 0 分。复活折扣、无人可选折扣等，只先改「这一站的分」，再拿去算总榜。',
        'ATP：除蒙特卡洛外的 8 站强制 1000，须从中计入 5 站；这 8 站不因「没报」被强制记 0。',
        'WTA：多哈、迪拜、武汉这 3 站非合赛 1000 须计入至少 1 站；其余 7 站合赛 1000 须计入 6 站；上述 10 站强制 1000 同样不因没报被强制记 0。',
      ],
    },
    {
      title: '轮空',
      lines: [
        '轮空给的是玩家，不是球员。正赛、资格赛都可能有：按该签表报名排名，靠前的若干人首日轮空。人数由签表决定，也可以是 0。',
        '首日轮空当天不用选人，系统直接算你幸存，并按首日积分（以及若有奖池则按首日奖金规则）结算。',
      ],
    },
    {
      title: '怎么报名、会不会被调剂',
      lines: [
        '开哪些站、打多久，一律跟官方赛历。跨两周的大赛算一站，整站只报一次，并选择是否「服从调剂」。',
        '同一周里：男子线（ATP）最多报 1 站，女子线（WTA）最多报 1 站。所以同周可以各打一站男女，但不能在同一条性别线上报两站。',
        '同周同性别有多站时，系统按各站正赛容量和报名人数，算出每站「优先入围」名额。排进名额内的进正赛；排在外面的：勾了服从调剂，会尽量调到同性别其他还没报满的正赛（高等级站优先）；不服从调剂则进本站资格赛。',
        '大满贯或 1000 赛若当周没有同级别其他巡回赛并行，报名该站的人一般直接进正赛。',
      ],
    },
    {
      title: '资格赛',
      lines: [
        '资格赛玩法与正赛相同：选人、消耗、备选、胜负、轮空、积分结构都一样，只是分数档位按资格赛自己的表来。',
        '资格赛和正赛的「已用过球员」名单是分开的。从资格赛打进正赛后，正赛第一天名单重新清空。',
      ],
    },
    {
      title: '奖金',
      lines: [
        '每站有固定奖池，越往后比赛日当天可分的总奖金越高。',
        '当天判定为幸存的人，平分当天那笔奖金。出局的人当天不分钱。',
        '一旦使用了复活卡（含使用当天起），本站后面也不再参与分奖金，只按复活规则拿积分。',
      ],
    },
    {
      title: '复活卡（完整说明）',
      lines: [
        '只在本站出局后、赛事还在打的时候用；每站最多一次。请到对应赛事页使用，不要在物品页点使用。',
        '须从「出局日的第二天」起才能用，并且要在「下一比赛日当天」结束前用完。赛事结束了、后面没有比赛日了、或错过窗口，都不能再复活。复活后，你原来用过的球员名单仍然保留。',
        '卡上会写可用级别（该级别及更低站可用）和最晚轮次（该轮及更早可用）。最高只能用到四分之一决赛对应的那天；半决赛、决赛那天不能用。',
        '用卡后，系统在你出局当天自动挑一名「当天赢了、排名最高、且你还没用过」的球员，当作你当天其实选对了。挑成功你就改回幸存；若挑不到合格球员，卡也用不了，仍算出局。因无人可选出局时不能用卡。',
        '复活后本站不再分奖金。积分上：出局前已经拿到的分保留；复活之后又多活出来的那一段，只按卡面折扣折算（目前商店卡统一按八折）。例如你中途出局再复活，后来又出局：先算「复活前已到手的分」，再加上「后面多出来的分 × 八折」，再向下取整。',
        '新账号默认没有卡，可在商店用虚拟币买。某站夺冠也可获得一张对应级别、可用到四分之一决赛、九折的卡；其他发放方式以实际活动为准。',
      ],
    },
  ];
  return sections
    .map(
      (sec) => `
    <section class="rules-section">
      <h3>${esc(sec.title)}</h3>
      <ul>${sec.lines.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>
    </section>`,
    )
    .join('');
}

async function renderRules() {
  if (!requireAuth('/rules')) return;
  app.innerHTML = shell(
    `
    <div class="page-head">
      <div>
        <h1>游戏规则</h1>
        <p class="lead">完整玩法说明 · 用大白话写清</p>
      </div>
    </div>
    ${reviveRulesBoxHtml()}
    <div class="panel rules-doc">
      ${fullRulesHtml()}
    </div>`,
    '/mine',
  );
}

/* ---------- Router ---------- */
async function render() {
  const { path, params } = route();
  if (path === '/login') return renderLogin(params);
  if (path === '/' || path === '/home' || path === '/calendar') return renderCalendar(params);
  if (path === '/tournament') return renderTournament(params);
  if (path === '/pick') return go('/');
  if (path === '/my-picks') return renderMyPicks(params);
  if (path === '/board') return renderBoard(params);
  if (path === '/rank') return renderRank(params);
  if (path === '/rank-detail') return renderRankDetail(params);
  if (path === '/bag' || path === '/items' || path === '/inventory') return renderBag();
  if (path === '/shop') return renderShop();
  if (path === '/mine') return renderMine();
  if (path === '/rules') return renderRules();
  go('/');
}

window.addEventListener('hashchange', () => {
  render().catch((err) => {
    console.error(err);
    toast(err.message || '页面错误');
  });
});

render().catch((err) => {
  console.error(err);
  app.innerHTML = `<div class="panel"><p class="error">${esc(err.message)}</p></div>`;
});
