import {
  Admin,
  Auth,
  clearSession,
  getToken,
  getUser,
  setSession
} from './api.js';

const app = document.getElementById('app');

function route() {
  const hash = location.hash.replace(/^#/, '') || '/';
  const [path, query = ''] = hash.split('?');
  const params = Object.fromEntries(new URLSearchParams(query));
  return { path, params };
}

function esc(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function pageHead(title, lead = '', actions = '') {
  return `
  <div class="page-head">
    <div>
      <h2>${esc(title)}</h2>
      ${lead ? `<p class="lead">${lead}</p>` : ''}
    </div>
    ${actions ? `<div class="row">${actions}</div>` : ''}
  </div>`;
}

const STATUS_ZH = {
  alive: '存活',
  eliminated: '出局',
  withdrawn: '退赛',
  open: '开放',
  closed: '已关闭',
  live: '进行中',
  scheduled: '未开赛',
  upcoming: '即将开始',
  open_for_pick: '可选人',
  locked: '已锁选',
  in_play: '比赛中',
  finished: '已完赛',
  pending_finish: '待确认完赛',
  unused: '未使用',
  used: '已使用',
  expired: '已过期',
  available: '可用',
  pending: '待处理',
  eligible: '可配对',
  pending_pair: '待配对',
  paired: '已配对',
  failed_pair: '配对失败'
};

const ROLE_ZH = {
  player: '玩家',
  admin: '管理员'
};

const LEVEL_ZH = {
  GS: '大满贯',
  '2000': '大满贯',
  Masters: '1000',
  '1000': '1000',
  '500': '500',
  '250': '250',
  WTA1000: '1000',
  WTA500: '500',
  WTA250: '250'
};

function zhStatus(status) {
  const raw = String(status || '');
  const key = raw.toLowerCase();
  return STATUS_ZH[key] || STATUS_ZH[raw] || raw || '—';
}

function zhRole(role) {
  const r = String(role || '');
  return ROLE_ZH[r] || r || '—';
}

function zhLevel(level) {
  const l = String(level || '');
  return LEVEL_ZH[l] || l || '—';
}

function zhReason(reason, nameById = {}) {
  const r = String(reason || '');
  if (!r) return '';
  if (r === 'within_candidate_capacity') return '在候选容量内 · 正赛';
  if (r === 'over_capacity_no_reassign') return '超容量且未服从调剂 · 资格赛';
  if (r === 'reassign_failed_no_seat') return '调剂失败 · 无空位';
  if (r === 'solo_gs_or_1000') return '独站大满贯/千禧 · 全进正赛';
  if (r === 'voluntary_start_from_qual') return '自愿从资格赛打起';
  if (r === 'reassigned_home_qual') return '调剂回本站资格赛';
  const m = r.match(/^reassigned_to_(.+)$/);
  if (m) {
    const name = nameById[m[1]] || m[1];
    return `调剂至「${name}」正赛`;
  }
  const mq = r.match(/^reassigned_qual_to_(.+)$/);
  if (mq) {
    const name = nameById[mq[1]] || mq[1];
    return `调剂至「${name}」资格赛`;
  }
  return r;
}

function stationLabel(id, nameById = {}) {
  if (!id) return '—';
  return nameById[id] || id;
}

function chipTour(tour, discipline) {
  const t = String(tour || '').toUpperCase();
  const doubles = String(discipline || '').toLowerCase() === 'doubles';
  if (t === 'WTA') return `<span class="chip wta">${doubles ? '女双' : '女单'}</span>`;
  if (t === 'ATP') return `<span class="chip atp">${doubles ? '男双' : '男单'}</span>`;
  return `<span class="chip">${esc(t || '—')}</span>`;
}

function chipDiscipline(discipline, label) {
  const d = String(discipline || 'singles').toLowerCase();
  if (d === 'doubles') return `<span class="chip doubles">${esc(label || '双打')}</span>`;
  return `<span class="chip singles">${esc(label || '单打')}</span>`;
}

function chipDraw(draw) {
  const d = String(draw || '').toLowerCase();
  if (d === 'main') return `<span class="chip draw-main">正赛</span>`;
  if (d === 'qual' || d === 'qualifying') return `<span class="chip qual">资格赛</span>`;
  if (d === 'mixed') return `<span class="chip mixed">资格赛+正赛</span>`;
  return `<span class="chip">${esc(draw || '—')}</span>`;
}

function chipDrawKind(kind, label) {
  const k = String(kind || '').toLowerCase();
  if (k === 'mixed') return `<span class="chip mixed">${esc(label || '资格赛+正赛')}</span>`;
  return chipDraw(k === 'qual' ? 'qual' : k === 'main' ? 'main' : label || k);
}

function pickWhenLabel(p) {
  const parts = [p.drawLabel, p.roundLabel, p.dateLabel].filter(Boolean);
  if (parts.length) return parts.join(' · ');
  return `D${p.dayIndex ?? ''}`;
}

function matchSideName(side, side2) {
  const names = [side && side.name, side2 && side2.name].filter(Boolean);
  return names.join(' / ') || '—';
}

function opsMatchTable(matches) {
  return `
    <div class="table-wrap">
      <table class="ops-match-table">
        <thead><tr><th>签表</th><th>项目</th><th>日期</th><th>轮次</th><th>对阵</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>
          ${
            matches
              .map(
                (m) => `<tr>
            <td>${chipDraw(m.draw || (m.isQualifying ? 'qual' : 'main'))}</td>
            <td>${esc(m.disciplineLabel || '单打')}</td>
            <td>${esc(m.dateLabel || '—')}${m.startAtLocal ? `<div class="muted">${esc(m.startAtLocal)}</div>` : ''}</td>
            <td>${esc(m.roundLabel || m.startHint || '—')}</td>
            <td>${esc(matchSideName(m.playerA, m.playerA2))} 对 ${esc(matchSideName(m.playerB, m.playerB2))}<div class="muted">${esc(m.id)}</div></td>
            <td>${chipStatus(m.status)} ${esc(m.scoreText || '')}</td>
            <td>
              <button class="btn secondary" data-lock="${esc(m.id)}">锁选</button>
              <button class="btn secondary" data-unlock="${esc(m.id)}">解锁</button>
              <button class="btn secondary" data-fin="${esc(m.id)}" data-side="a">主胜</button>
              <button class="btn secondary" data-fin="${esc(m.id)}" data-side="b">客胜</button>
            </td>
          </tr>`
              )
              .join('') || '<tr><td colspan="7" class="muted">暂无场次</td></tr>'
          }
        </tbody>
      </table>
    </div>`;
}

function chipStatus(status) {
  const s = String(status || '').toLowerCase();
  const cls =
    s === 'alive' || s === 'open' || s === 'live' || s === 'open_for_pick' || s === 'unused' || s === 'available'
      ? 'alive'
      : s === 'eliminated' || s === 'closed' || s === 'withdrawn' || s === 'expired'
        ? 'eliminated'
        : '';
  return `<span class="chip ${cls}">${esc(zhStatus(status))}</span>`;
}

function shell(active, bodyHtml) {
  const user = getUser() || {};
  return `
  <div class="layout">
    <aside class="side">
      <div class="brand">
        <div class="brand-mark">签表幸存者</div>
        <h1>管理台</h1>
        <div class="sub">${esc(user.nickname || '管理员')}</div>
      </div>
      <nav class="nav">
        <a href="#/" class="${active === 'home' ? 'active' : ''}">总览</a>
        <a href="#/users" class="${active === 'users' ? 'active' : ''}">用户</a>
        <a href="#/picks" class="${active === 'picks' ? 'active' : ''}">选人总览</a>
        <a href="#/registration" class="${active === 'registration' ? 'active' : ''}">报名调剂</a>
        <a href="#/tournaments" class="${active === 'tournaments' ? 'active' : ''}">赛事分档</a>
        <a href="#/ops" class="${active === 'ops' ? 'active' : ''}">结算运营</a>
      </nav>
      <button class="logout" id="btn-logout">退出登录</button>
    </aside>
    <main class="main">${bodyHtml}</main>
  </div>`;
}

async function renderLogin() {
  app.innerHTML = `
  <div class="login-wrap">
    <form class="login-card" id="login-form">
      <div class="brand-mark">签表幸存者 · 运营台</div>
      <h1>管理员登录</h1>
      <p class="muted">仅运营账号可进入 · 与玩家端完全分离</p>
      <label>账号</label>
      <input name="username" autocomplete="username" autofocus />
      <label>密码</label>
      <input name="password" type="password" autocomplete="current-password" />
      <button class="btn" type="submit">进入管理台</button>
      <div class="error" id="login-error" hidden></div>
    </form>
  </div>`;
  document.getElementById('login-form').onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const err = document.getElementById('login-error');
    err.hidden = true;
    try {
      const data = await Auth.login(fd.get('username'), fd.get('password'));
      setSession(data.token, data.user);
      location.hash = '#/';
      render();
    } catch (ex) {
      err.hidden = false;
      err.textContent = ex.message || '登录失败';
    }
  };
}

async function renderHome() {
  const data = await Admin.overview();
  app.innerHTML = shell(
    'home',
    `
    ${pageHead('总览', '赛季人数、存活对局与当前局内赛事一览。')}
    <div class="panel">
      <div class="stats">
        <div class="stat"><span class="muted">用户</span><b>${data.users}</b></div>
        <div class="stat"><span class="muted">管理员</span><b>${data.admins}</b></div>
        <div class="stat"><span class="muted">进行中对局</span><b>${data.aliveEntries}</b></div>
        <div class="stat"><span class="muted">局内赛事</span><b>${(data.tournaments || []).length}</b></div>
      </div>
    </div>
    <div class="panel">
      <h2>当前赛事</h2>
      <div class="table-wrap">
      <table>
        <thead><tr><th>名称</th><th>线</th><th>级别</th><th>状态</th><th>报名</th><th></th></tr></thead>
        <tbody>
          ${(data.tournaments || [])
            .map(
              (t) => `<tr>
            <td>${esc(t.name)}</td>
            <td>${chipTour(t.tour)}</td>
            <td>${esc(zhLevel(t.level))}</td>
            <td>${chipStatus(t.status)}</td>
            <td>${esc(t.entryCount)}</td>
            <td><a href="#/tournaments/${esc(t.id)}">编辑分档</a> · <a href="#/ops?tournamentId=${esc(t.id)}">运营</a></td>
          </tr>`
            )
            .join('') || '<tr><td colspan="6" class="muted">暂无赛事</td></tr>'}
        </tbody>
      </table>
      </div>
    </div>`
  );
  wireLogout();
}

async function renderUsers() {
  const { path } = route();
  const m = path.match(/^\/users\/(\d+)$/);
  if (m) return renderUserDetail(Number(m[1]));

  const data = await Admin.users('');
  app.innerHTML = shell(
    'users',
    `
    ${pageHead('用户管理', '检索玩家、改钱包与角色，或进入详情查看对局与选人。')}
    <div class="panel">
      <div class="panel-toolbar">
        <label>搜索
          <input id="user-q" placeholder="昵称 / 账号标识" style="min-width:240px" />
        </label>
        <button class="btn secondary" id="user-search">搜索</button>
      </div>
      <div id="user-table" style="margin-top:12px"></div>
    </div>`
  );
  const paint = (payload) => {
    document.getElementById('user-table').innerHTML = `
      <p class="muted">共 ${payload.total} 人，当前显示 ${(payload.users || []).length} 人（新注册在前）</p>
      <div class="table-wrap">
      <table>
        <thead><tr><th>编号</th><th>昵称</th><th>账号标识</th><th>角色</th><th>钱包</th><th></th></tr></thead>
        <tbody>
          ${(payload.users || [])
            .map(
              (u) => `<tr>
            <td>${u.id}</td>
            <td>${esc(u.nickname)}</td>
            <td class="muted">${esc(u.openid)}</td>
            <td><span class="chip">${esc(zhRole(u.role))}</span></td>
            <td>${esc(u.wallet)}</td>
            <td><a href="#/users/${u.id}">详情</a></td>
          </tr>`
            )
            .join('')}
        </tbody>
      </table>
      </div>`;
  };
  paint(data);
  document.getElementById('user-search').onclick = async () => {
    const q = document.getElementById('user-q').value.trim();
    paint(await Admin.users(q));
  };
  wireLogout();
}

async function renderUserDetail(id) {
  const data = await Admin.user(id);
  const u = data.user;
  app.innerHTML = shell(
    'users',
    `
    ${pageHead(u.nickname || '用户', `${esc(u.openid)} · #${u.id}`, `<a class="btn secondary" href="#/users">返回列表</a>`)}
    <div class="panel">
      <h2>基本资料</h2>
      <div class="row">
        <label>昵称 <input id="nick" value="${esc(u.nickname)}" /></label>
        <label>钱包 <input id="wallet" type="number" value="${esc(u.wallet)}" /></label>
        <label>角色
          <select id="role">
            <option value="player" ${u.role === 'player' ? 'selected' : ''}>玩家</option>
            <option value="admin" ${u.role === 'admin' ? 'selected' : ''}>管理员</option>
          </select>
        </label>
        <button class="btn" id="save-user">保存</button>
      </div>
      <div class="ok" id="user-msg" hidden></div>
      <div class="error" id="user-err" hidden></div>
    </div>
    <div class="panel">
      <h2>对局</h2>
      <div class="table-wrap">
      <table>
        <thead><tr><th>站</th><th>签表</th><th>状态</th><th>日</th><th>分</th><th>奖</th><th>纠错</th></tr></thead>
        <tbody>
          ${(data.entries || [])
            .map(
              (e) => `<tr>
            <td>${esc(e.tournamentName)}（${e.tour === 'WTA' ? '女单' : '男单'}）</td>
            <td>${chipDraw(e.draw)}</td>
            <td>${chipStatus(e.status)}</td>
            <td>${esc(e.dayLabel || e.dayIndex)}</td>
            <td>${esc(e.tournamentPoints)}</td>
            <td>${esc(e.tournamentPrize || 0)}</td>
            <td>
              <button class="btn secondary force" data-entry="${esc(e.id)}" data-status="alive">存活</button>
              <button class="btn secondary force" data-entry="${esc(e.id)}" data-status="eliminated">出局</button>
              <button class="btn secondary force" data-entry="${esc(e.id)}" data-status="withdrawn">退赛</button>
            </td>
          </tr>`
            )
            .join('') || '<tr><td colspan="7" class="muted">无对局</td></tr>'}
        </tbody>
      </table>
      </div>
    </div>
    <div class="panel">
      <h2>双打对局</h2>
      <div class="table-wrap">
      <table>
        <thead><tr><th>站</th><th>配对</th><th>搭档</th><th>状态</th><th>日</th><th>分</th><th>奖</th></tr></thead>
        <tbody>
          ${(data.doublesEntries || [])
            .map(
              (e) => `<tr>
            <td>${esc(e.tournamentName)}（${e.tour === 'WTA' ? '女双' : '男双'}）</td>
            <td>${chipStatus(e.status)}</td>
            <td>${esc(e.partnerNickname || '—')}</td>
            <td>${chipStatus(e.playStatus || e.status)}</td>
            <td>${esc(e.dayIndex ?? '—')}</td>
            <td>${esc(e.personalPoints || 0)}</td>
            <td>${esc(e.tournamentPrize || 0)}</td>
          </tr>`
            )
            .join('') || '<tr><td colspan="7" class="muted">无双打对局</td></tr>'}
        </tbody>
      </table>
      </div>
    </div>
    <div class="panel">
      <h2>选人记录</h2>
      <div class="table-wrap">
      <table class="picks-table">
        <thead><tr><th>站</th><th>项目</th><th>签表</th><th>场次</th><th>主选</th><th>备选</th><th>搭档</th><th>锁定</th><th>结果</th></tr></thead>
        <tbody>
          ${[
            ...(data.entries || []).flatMap((e) =>
              (e.picks || []).map((p) => ({ e, p, discipline: 'singles' }))
            ),
            ...(data.doublesEntries || []).flatMap((e) =>
              (e.picks || []).map((p) => ({ e, p, discipline: 'doubles' }))
            )
          ]
            .map(
              ({ e, p, discipline }) => `<tr>
            <td>${esc(e.tournamentName)}</td>
            <td>${chipDiscipline(p.discipline || discipline, p.disciplineLabel)}</td>
            <td>${chipDraw(p.draw || e.draw || 'main')}</td>
            <td>${esc(pickWhenLabel(p))}</td>
            <td>${esc(p.mainPlayerName || p.mainPlayerId || '—')}</td>
            <td>${esc(p.altPlayerName || p.altPlayerId || '—')}</td>
            <td>${esc(p.partnerNickname || '—')}</td>
            <td>${p.locked ? '是' : '否'}</td>
            <td>${esc(p.outcome || '—')}${p.effectivePlayerName ? ` · ${esc(p.effectivePlayerName)}` : ''}</td>
          </tr>`
            )
            .join('') || '<tr><td colspan="9" class="muted">暂无选人</td></tr>'}
        </tbody>
      </table>
      </div>
    </div>
    <div class="panel">
      <h2>复活符背包</h2>
      <div class="table-wrap">
      <table>
        <thead><tr><th>图标</th><th>名称</th><th>规格</th><th>状态</th></tr></thead>
        <tbody>
          ${(data.reviveCards || [])
            .map(
              (c) => `<tr>
            <td>${esc(c.icon || '')}</td>
            <td>${esc(c.title || c.label)}</td>
            <td>${esc(c.label)}</td>
            <td>${chipStatus(c.status)}</td>
          </tr>`
            )
            .join('') || '<tr><td colspan="4" class="muted">无卡</td></tr>'}
        </tbody>
      </table>
      </div>
    </div>`
  );
  const msg = document.getElementById('user-msg');
  const err = document.getElementById('user-err');
  document.getElementById('save-user').onclick = async () => {
    msg.hidden = true;
    err.hidden = true;
    try {
      await Admin.patchUser(id, {
        nickname: document.getElementById('nick').value,
        wallet: Number(document.getElementById('wallet').value),
        role: document.getElementById('role').value
      });
      msg.hidden = false;
      msg.textContent = '已保存';
      render();
    } catch (ex) {
      err.hidden = false;
      err.textContent = ex.message;
    }
  };
  document.querySelectorAll('.force').forEach((btn) => {
    btn.onclick = async () => {
      try {
        await Admin.forceEntry(id, btn.dataset.entry, btn.dataset.status);
        render();
      } catch (ex) {
        err.hidden = false;
        err.textContent = ex.message;
      }
    };
  });
  wireLogout();
}

async function renderPicks() {
  const slotsPayload = await Admin.slots();
  const slots = slotsPayload.slots || [];
  const toursPayload = await Admin.tournaments();
  const tours = toursPayload.tournaments || [];
  const { params } = route();
  const slotId = params.slotId || '';
  const tournamentId = params.tournamentId || '';
  const userId = params.userId || '';
  const drawFilter = params.draw || '';
  const discFilter = params.discipline || '';
  const data = await Admin.picks({ slotId, tournamentId, userId, limit: 800 });
  const pickRows = (data.picks || []).filter((p) => {
    if (drawFilter && p.draw !== drawFilter) return false;
    if (discFilter && (p.discipline || 'singles') !== discFilter) return false;
    return true;
  });

  app.innerHTML = shell(
    'picks',
    `
    ${pageHead('选人总览', '查看全部用户的每段主选 / 备选与结算结果。')}
    <div class="panel">
      <div class="panel-toolbar">
        <label>时段
          <select id="pick-slot">
            <option value="">全部时段</option>
            ${slots
              .map(
                (s) =>
                  `<option value="${esc(s.id)}" ${s.id === slotId ? 'selected' : ''}>${esc(s.label || s.id)}</option>`
              )
              .join('')}
          </select>
        </label>
        <label>赛事
          <select id="pick-tour">
            <option value="">全部赛事</option>
            ${tours
              .map(
                (t) =>
                  `<option value="${esc(t.id)}" ${t.id === tournamentId ? 'selected' : ''}>${esc(t.name)}（${t.tour === 'WTA' ? '女单' : '男单'}）</option>`
              )
              .join('')}
          </select>
        </label>
        <label>用户编号
          <input id="pick-user" class="narrow" value="${esc(userId)}" placeholder="可选" />
        </label>
        <label>项目
          <select id="pick-disc">
            <option value="" ${!discFilter ? 'selected' : ''}>全部</option>
            <option value="singles" ${discFilter === 'singles' ? 'selected' : ''}>单打</option>
            <option value="doubles" ${discFilter === 'doubles' ? 'selected' : ''}>双打</option>
          </select>
        </label>
        <label>签表
          <select id="pick-draw">
            <option value="" ${!drawFilter ? 'selected' : ''}>全部</option>
            <option value="qual" ${drawFilter === 'qual' ? 'selected' : ''}>资格赛</option>
            <option value="main" ${drawFilter === 'main' ? 'selected' : ''}>正赛</option>
          </select>
        </label>
        <button class="btn secondary" id="pick-reload">筛选</button>
      </div>
      <p class="muted">共 ${pickRows.length} 条选人记录${
        discFilter || drawFilter
          ? `（已按${[discFilter === 'doubles' ? '双打' : discFilter === 'singles' ? '单打' : '', drawFilter === 'qual' ? '资格赛' : drawFilter === 'main' ? '正赛' : ''].filter(Boolean).join(' · ')}筛选）`
          : ''
      }</p>
      <div class="table-wrap">
      <table class="picks-table">
        <thead>
          <tr>
            <th>用户</th><th>站</th><th>线</th><th>项目</th><th>签表</th><th>状态</th><th>场次</th>
            <th>主选</th><th>备选</th><th>搭档</th><th>锁定</th><th>结果</th><th>分</th>
          </tr>
        </thead>
        <tbody>
          ${pickRows
            .map(
              (p) => `<tr>
            <td><a href="#/users/${p.userId}">${esc(p.nickname)}</a> <span class="muted">#${p.userId}</span></td>
            <td>${esc(p.tournamentName)}</td>
            <td>${chipTour(p.tour, p.discipline)}</td>
            <td>${chipDiscipline(p.discipline, p.disciplineLabel)}</td>
            <td>${chipDraw(p.draw)}</td>
            <td>${chipStatus(p.entryStatus)}</td>
            <td>${esc(pickWhenLabel(p))}</td>
            <td>${esc(p.mainPlayerName || p.mainPlayerId || '—')}</td>
            <td>${esc(p.altPlayerName || p.altPlayerId || '—')}</td>
            <td>${esc(p.partnerNickname || '—')}</td>
            <td>${p.locked ? '是' : '否'}</td>
            <td>${esc(p.outcome || '—')}${p.effectivePlayerName ? ` · ${esc(p.effectivePlayerName)}` : ''}</td>
            <td>${p.points != null ? esc(p.points) : '—'}</td>
          </tr>`
            )
            .join('') || '<tr><td colspan="13" class="muted">暂无选人数据</td></tr>'}
        </tbody>
      </table>
      </div>
    </div>`
  );
  document.getElementById('pick-reload').onclick = () => {
    const s = document.getElementById('pick-slot').value;
    const t = document.getElementById('pick-tour').value;
    const u = document.getElementById('pick-user').value.trim();
    const d = document.getElementById('pick-draw').value;
    const disc = document.getElementById('pick-disc').value;
    const q = new URLSearchParams();
    if (s) q.set('slotId', s);
    if (t) q.set('tournamentId', t);
    if (u) q.set('userId', u);
    if (d) q.set('draw', d);
    if (disc) q.set('discipline', disc);
    const qs = q.toString();
    location.hash = `#/picks${qs ? `?${qs}` : ''}`;
  };
  wireLogout();
}

async function renderRegistration() {
  const slotsPayload = await Admin.slots();
  const slots = slotsPayload.slots || [];
  const { params } = route();
  const slotId = params.slotId || (slots[0] && slots[0].id) || '';
  const tourLine = (params.tour || 'ATP').toUpperCase();
  const board = slotId ? await Admin.registration(slotId, tourLine) : null;
  const usersPayload = await Admin.users('');
  const tourOptions = (board && board.tournaments) || [];
  const nameById = Object.fromEntries(tourOptions.map((t) => [t.id, t.name]));
  const closed =
    (board && board.slot && board.slot.registrationClosed) ||
    (slots.find((s) => s.id === slotId) || {}).registrationClosed;

  app.innerHTML = shell(
    'registration',
    `
    ${pageHead(
      '报名与调剂',
      '按赛历时段与性别线计算候选容量；可结束报名并强制执行调剂。'
    )}
    <div class="panel">
      <div class="panel-toolbar">
        <label>时段
          <select id="reg-slot">
            ${slots
              .map(
                (s) =>
                  `<option value="${esc(s.id)}" ${s.id === slotId ? 'selected' : ''}>${esc(s.label || s.id)}${s.registrationClosed ? ' · 已截止' : ''}</option>`
              )
              .join('')}
          </select>
        </label>
        <label>性别线
          <select id="reg-tour">
            <option value="ATP" ${tourLine === 'ATP' ? 'selected' : ''}>男单（ATP）</option>
            <option value="WTA" ${tourLine === 'WTA' ? 'selected' : ''}>女单（WTA）</option>
          </select>
        </label>
        <button class="btn secondary" id="reg-reload">刷新</button>
        <button class="btn secondary" id="reg-preview">预览调剂</button>
        <button class="btn" id="reg-apply">执行调剂</button>
        ${
          closed
            ? `<button class="btn ghost" id="reg-open">重新开放报名</button>`
            : `<button class="btn" id="reg-close">结束报名并调剂</button>`
        }
      </div>
      <div class="ok" id="reg-msg" hidden></div>
      <div class="error" id="reg-err" hidden></div>
      ${
        board
          ? `<div class="metric-strip">
              <span class="metric">报名人数 <b>${board.n}</b></span>
              <span class="metric">正赛总容量 <b>${board.m}</b></span>
              <span class="metric">报名状态 <b>${closed ? '已截止' : '开放中'}</b></span>
              ${board.soloAutoMain ? '<span class="metric">独站大满贯/千禧 · 全进正赛</span>' : ''}
            </div>
            ${(board.notes || []).map((n) => `<p class="muted" style="margin-top:8px">${esc(n)}</p>`).join('')}`
          : ''
      }
    </div>
    <div class="panel">
      <h2>代报名</h2>
      <div class="row">
        <label>用户
          <select id="reg-user">
            ${(usersPayload.users || [])
              .map((u) => `<option value="${u.id}">#${u.id} ${esc(u.nickname)}</option>`)
              .join('')}
          </select>
        </label>
        <label>赛事
          <select id="reg-tourney">
            ${tourOptions
              .map(
                (t) =>
                  `<option value="${esc(t.id)}">${esc(t.name)}（${esc(zhLevel(t.level))}）· 容量 ${esc(t.capacity)}</option>`
              )
              .join('') || '<option value="">本线无赛事</option>'}
          </select>
        </label>
        <label class="inline"><input type="checkbox" id="reg-accept" checked /> 服从调剂</label>
        <label class="inline"><input type="checkbox" id="reg-start-qual" /> 从资格赛打起</label>
        <button class="btn" id="reg-submit">报名</button>
      </div>
    </div>
    <div class="panel">
      <h2>本线赛事</h2>
      <div class="table-wrap">
      <table>
        <thead><tr><th>站</th><th>级别</th><th>正赛容量</th><th>权重 α</th><th>正赛候选</th><th>资候选</th><th>报名</th><th>正赛</th><th>资格赛</th></tr></thead>
        <tbody>
          ${(tourOptions || [])
            .map(
              (t) => `<tr>
            <td>${esc(t.name)}</td>
            <td>${esc(zhLevel(t.level))}</td>
            <td>${esc(t.capacity)}</td>
            <td>${Number(t.alpha || 0).toFixed(3)}</td>
            <td>${esc(t.candidateCapacity)}</td>
            <td>${esc(t.qualCandidateCapacity ?? 0)}</td>
            <td>${esc(t.alive)}</td>
            <td>${esc(t.main)}</td>
            <td>${esc(t.qual)}</td>
          </tr>`
            )
            .join('') || '<tr><td colspan="9" class="muted">无</td></tr>'}
        </tbody>
      </table>
      </div>
    </div>
    <div class="panel">
      <h2>报名名单（含调剂预案）</h2>
      <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>用户</th><th>积分</th><th>报名站</th><th>当前站</th><th>签表</th><th>调剂</th><th>自愿资</th>
            <th>预案排名</th><th>预案去向</th><th>预案签表</th><th>原因</th>
          </tr>
        </thead>
        <tbody>
          ${
            board && board.entries && board.entries.length
              ? board.entries
                  .map((e) => {
                    const p = e.proposed || {};
                    return `<tr>
              <td>${esc(e.nickname)} <span class="muted">#${e.userId}</span></td>
              <td>${esc(e.rankPoints)}</td>
              <td>${esc(stationLabel(e.registeredTournamentId, nameById))}</td>
              <td>${esc(stationLabel(e.currentTournamentId, nameById))}</td>
              <td>${chipDraw(e.draw)}</td>
              <td>${e.acceptReassign ? '是' : '否'}</td>
              <td>${e.startFromQual ? '是' : '否'}</td>
              <td>${esc(p.rank ?? '')}</td>
              <td>${esc(stationLabel(p.toTournamentId, nameById))}</td>
              <td>${p.draw ? chipDraw(p.draw) : ''}</td>
              <td class="muted">${esc(zhReason(p.reason, nameById))}</td>
            </tr>`;
                  })
                  .join('')
              : '<tr><td colspan="11" class="muted">暂无报名</td></tr>'
          }
        </tbody>
      </table>
      </div>
      <pre class="log" id="reg-log" style="display:none"></pre>
    </div>`
  );

  const go = () => {
    const s = document.getElementById('reg-slot').value;
    const t = document.getElementById('reg-tour').value;
    location.hash = `#/registration?slotId=${encodeURIComponent(s)}&tour=${encodeURIComponent(t)}`;
  };
  document.getElementById('reg-slot').onchange = go;
  document.getElementById('reg-tour').onchange = go;
  document.getElementById('reg-reload').onclick = () => render();

  const msg = document.getElementById('reg-msg');
  const err = document.getElementById('reg-err');
  const logEl = document.getElementById('reg-log');

  document.getElementById('reg-submit').onclick = async () => {
    msg.hidden = true;
    err.hidden = true;
    try {
      const res = await Admin.registerUser({
        userId: Number(document.getElementById('reg-user').value),
        tournamentId: document.getElementById('reg-tourney').value,
        acceptReassign: document.getElementById('reg-accept').checked,
        startFromQual: document.getElementById('reg-start-qual').checked,
      });
      msg.hidden = false;
      msg.textContent = res.message || '报名成功';
      setTimeout(render, 400);
    } catch (ex) {
      err.hidden = false;
      err.textContent = ex.message;
    }
  };

  document.getElementById('reg-preview').onclick = async () => {
    msg.hidden = true;
    err.hidden = true;
    try {
      const res = await Admin.allocatePreview(slotId, tourLine);
      logEl.style.display = 'block';
      logEl.textContent = JSON.stringify(res, null, 2);
      msg.hidden = false;
      msg.textContent = `预览完成：${(res.plans || []).length} 条预案（未落库）`;
    } catch (ex) {
      err.hidden = false;
      err.textContent = ex.message;
    }
  };

  document.getElementById('reg-apply').onclick = async () => {
    if (!confirm('确认对本线报名执行调剂并写入数据库？（将强制执行，不受自动窗口限制）')) return;
    msg.hidden = true;
    err.hidden = true;
    try {
      const res = await Admin.allocate(slotId, tourLine, false, true);
      logEl.style.display = 'block';
      logEl.textContent = JSON.stringify(res, null, 2);
      msg.hidden = false;
      msg.textContent = `已执行：写入 ${(res.applied || []).length} 条`;
      setTimeout(render, 500);
    } catch (ex) {
      err.hidden = false;
      err.textContent = ex.message;
    }
  };

  const closeBtn = document.getElementById('reg-close');
  if (closeBtn) {
    closeBtn.onclick = async () => {
      if (
        !confirm(
          '确认结束本时段报名？玩家将无法再报名；同时对男单/女单强制执行调剂。'
        )
      )
        return;
      msg.hidden = true;
      err.hidden = true;
      try {
        const res = await Admin.closeRegistration(slotId, {
          allocate: true,
          tours: ['ATP', 'WTA']
        });
        logEl.style.display = 'block';
        logEl.textContent = JSON.stringify(res, null, 2);
        const okN = (res.allocations || []).filter((a) => a.ok).length;
        msg.hidden = false;
        msg.textContent = `报名已截止；调剂完成 ${okN} 条线`;
        setTimeout(render, 500);
      } catch (ex) {
        err.hidden = false;
        err.textContent = ex.message;
      }
    };
  }

  const openBtn = document.getElementById('reg-open');
  if (openBtn) {
    openBtn.onclick = async () => {
      if (!confirm('重新开放本时段报名？（不撤销已写入的调剂结果）')) return;
      msg.hidden = true;
      err.hidden = true;
      try {
        await Admin.openRegistration(slotId);
        msg.hidden = false;
        msg.textContent = '报名已重新开放';
        setTimeout(render, 400);
      } catch (ex) {
        err.hidden = false;
        err.textContent = ex.message;
      }
    };
  }

  wireLogout();
}

async function renderTournaments() {
  const { path } = route();
  const m = path.match(/^\/tournaments\/(.+)$/);
  if (m) return renderTournamentEdit(decodeURIComponent(m[1]));

  const data = await Admin.tournaments();
  app.innerHTML = shell(
    'tournaments',
    `
    ${pageHead('赛事分档', '编辑各站选人段积分与奖金梯子。')}
    <div class="panel">
      <div class="table-wrap">
      <table>
        <thead><tr><th>名称</th><th>线</th><th>级别</th><th>天数</th><th></th></tr></thead>
        <tbody>
          ${(data.tournaments || [])
            .map(
              (t) => `<tr>
            <td>${esc(t.name)}</td>
            <td>${chipTour(t.tour)}</td>
            <td>${esc(zhLevel(t.level))}</td>
            <td>${esc(t.days)}</td>
            <td><a href="#/tournaments/${esc(t.id)}">编辑</a></td>
          </tr>`
            )
            .join('')}
        </tbody>
      </table>
      </div>
    </div>`
  );
  wireLogout();
}

async function renderTournamentEdit(id) {
  const data = await Admin.tournament(id);
  const t = data.tournament;
  const days = t.dayTimeline || [];
  app.innerHTML = shell(
    'tournaments',
    `
    ${pageHead(t.name, `${t.tour === 'WTA' ? '女单' : '男单'} · ${esc(zhLevel(t.level))} · 选人段按轮次拆分 · 存活 ${data.stats.alive} / 出局 ${data.stats.eliminated}`, `<a class="btn secondary" href="#/tournaments">返回</a>`)}
    <div class="panel">
      <h2>每轮分数</h2>
      <div class="table-wrap">
      <table class="narrow">
        <thead><tr><th>段次</th><th>签表</th><th>日期</th><th>轮次</th><th>积分 S</th><th>奖金 P</th><th>拆段</th></tr></thead>
        <tbody>
          ${days
            .map(
              (d, i) => `<tr data-i="${i}">
            <td>${d.t}<input type="hidden" class="d-t" value="${d.t}" /></td>
            <td>${chipDrawKind(d.drawKind, d.drawLabel)}${
              d.qualMatchCount || d.mainMatchCount
                ? `<div class="muted">资${d.qualMatchCount || 0} / 正${d.mainMatchCount || 0}</div>`
                : ''
            }</td>
            <td><input class="d-date" value="${esc(d.date)}" /></td>
            <td><input class="d-round" value="${esc(d.roundLabel)}" /></td>
            <td><input class="d-s" type="number" value="${esc(d.S)}" /></td>
            <td><input class="d-p" type="number" value="${esc(d.P)}" /></td>
            <td><input class="d-note" value="${esc(d.note || '')}" style="min-width:160px" /></td>
          </tr>`
            )
            .join('')}
        </tbody>
      </table>
      </div>
      <div class="row" style="margin-top:14px">
        <button class="btn" id="save-days">保存分档</button>
        <a class="btn secondary" href="#/ops?tournamentId=${esc(id)}">去运营台</a>
      </div>
      <div class="ok" id="day-msg" hidden></div>
      <div class="error" id="day-err" hidden></div>
    </div>`
  );
  document.getElementById('save-days').onclick = async () => {
    const msg = document.getElementById('day-msg');
    const err = document.getElementById('day-err');
    msg.hidden = true;
    err.hidden = true;
    const rows = [...document.querySelectorAll('tbody tr')].map((tr) => ({
      t: Number(tr.querySelector('.d-t').value),
      date: tr.querySelector('.d-date').value,
      roundLabel: tr.querySelector('.d-round').value,
      S: Number(tr.querySelector('.d-s').value),
      P: Number(tr.querySelector('.d-p').value),
      note: tr.querySelector('.d-note').value
    }));
    try {
      await Admin.updateDays(id, rows);
      msg.hidden = false;
      msg.textContent = '已保存，并同步积分/奖金梯子';
    } catch (ex) {
      err.hidden = false;
      err.textContent = ex.message;
    }
  };
  wireLogout();
}

async function renderOps() {
  const { params } = route();
  const list = await Admin.tournaments();
  const tid =
    params.tournamentId ||
    (list.tournaments && list.tournaments[0] && list.tournaments[0].id) ||
    '';
  const detail = tid ? await Admin.tournament(tid) : null;
  app.innerHTML = shell(
    'ops',
    `
    ${pageHead('结算运营', '按选人段同步赛果、手动结算、剧本演练与场次纠错。')}
    <div class="panel">
      <div class="panel-toolbar">
        <label>赛事
          <select id="ops-tour">
            ${(list.tournaments || [])
              .map(
                (t) =>
                  `<option value="${esc(t.id)}" ${t.id === tid ? 'selected' : ''}>${esc(t.name)}（${t.tour === 'WTA' ? '女单' : '男单'}）</option>`
              )
              .join('')}
          </select>
        </label>
        <button class="btn secondary" id="ops-reload">刷新</button>
      </div>
      ${
        detail
          ? `<div class="metric-strip">
              <span class="metric">存活 <b>${detail.stats.alive}</b></span>
              <span class="metric">出局 <b>${detail.stats.eliminated}</b></span>
              <span class="metric">未完赛 <b>${detail.stats.unfinishedMatches}/${detail.stats.matches}</b></span>
              <span class="metric">资格赛 <b>${detail.stats.unfinishedQualMatches ?? 0}/${detail.stats.qualMatches ?? 0}</b></span>
              <span class="metric">正赛 <b>${detail.stats.unfinishedMainMatches ?? 0}/${detail.stats.mainMatches ?? 0}</b></span>
            </div>`
          : ''
      }
    </div>
    <div class="panel">
      <h2>快捷操作</h2>
      <div class="row">
        <button class="btn" data-act="settle">手动结算当日</button>
        <button class="btn secondary" data-act="sync">同步赛果并结算</button>
        <button class="btn secondary" data-act="fix-m1">演练：主选开赛</button>
        <button class="btn secondary" data-act="win">演练：主选胜</button>
        <button class="btn secondary" data-act="lose">演练：主选负</button>
        <button class="btn danger" data-act="reset">演练：重置</button>
        <button class="btn ghost" data-act="sim">生成全年模拟数据</button>
      </div>
      <div class="log" id="ops-log">待命…</div>
    </div>
    <div class="panel">
      <h2>资格赛场次</h2>
      ${
        detail
          ? opsMatchTable((detail.matches || []).filter((m) => m.isQualifying))
          : '<p class="muted">无赛事</p>'
      }
    </div>
    <div class="panel">
      <h2>正赛场次</h2>
      ${
        detail
          ? opsMatchTable((detail.matches || []).filter((m) => !m.isQualifying))
          : '<p class="muted">无赛事</p>'
      }
    </div>`
  );

  const log = (x) => {
    document.getElementById('ops-log').textContent =
      typeof x === 'string' ? x : JSON.stringify(x, null, 2);
  };
  const currentTid = () => document.getElementById('ops-tour').value;

  document.getElementById('ops-tour').onchange = () => {
    location.hash = `#/ops?tournamentId=${encodeURIComponent(currentTid())}`;
  };
  document.getElementById('ops-reload').onclick = () => render();

  document.querySelectorAll('[data-act]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        const act = btn.dataset.act;
        let res;
        if (act === 'settle') res = await Admin.settleDay(currentTid());
        else if (act === 'sync') res = await Admin.syncScores();
        else if (act === 'fix-m1') res = await Admin.fixture('start-m1', false);
        else if (act === 'win') res = await Admin.fixture('finish-m1-a', true);
        else if (act === 'lose') res = await Admin.fixture('finish-m1-b', true);
        else if (act === 'reset') res = await Admin.fixture('reset-m1', false);
        else if (act === 'sim') {
          log('正在抓取赛历并生成模拟数据，可能需要 1–3 分钟…');
          res = await Admin.simSeason({
            season: 2026,
            users: 400,
            openedOnly: true,
            asOf: new Date().toISOString().slice(0, 10)
          });
        }
        log(res);
        if (act !== 'reset') setTimeout(render, 400);
      } catch (ex) {
        log(ex.message);
      }
    };
  });

  document.querySelectorAll('[data-lock]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        log(await Admin.lockMatch(btn.dataset.lock));
      } catch (ex) {
        log(ex.message);
      }
    };
  });
  document.querySelectorAll('[data-unlock]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        log(await Admin.unlockMatch(btn.dataset.unlock));
      } catch (ex) {
        log(ex.message);
      }
    };
  });
  document.querySelectorAll('[data-fin]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        log(
          await Admin.overrideMatch({
            matchId: btn.dataset.fin,
            status: 'finished',
            winnerSide: btn.dataset.side,
            scoreText: '6-3 6-4',
            settle: true
          })
        );
        setTimeout(render, 400);
      } catch (ex) {
        log(ex.message);
      }
    };
  });
  wireLogout();
}

function wireLogout() {
  const btn = document.getElementById('btn-logout');
  if (btn) {
    btn.onclick = () => {
      clearSession();
      location.hash = '#/login';
      render();
    };
  }
}

async function render() {
  const { path } = route();
  if (!getToken() || path === '/login') {
    if (path !== '/login' && !getToken()) {
      location.hash = '#/login';
    }
    return renderLogin();
  }
  try {
    if (path === '/' || path === '') await renderHome();
    else if (path.startsWith('/users')) await renderUsers();
    else if (path.startsWith('/picks')) await renderPicks();
    else if (path.startsWith('/registration')) await renderRegistration();
    else if (path.startsWith('/tournaments')) await renderTournaments();
    else if (path.startsWith('/ops')) await renderOps();
    else await renderHome();
  } catch (ex) {
    if (ex.status === 401 || ex.status === 403) {
      clearSession();
      location.hash = '#/login';
      return renderLogin();
    }
    app.innerHTML = shell(
      'home',
      `<div class="panel"><h2>加载失败</h2><p class="error">${esc(ex.message)}</p></div>`
    );
    wireLogout();
  }
}

window.addEventListener('hashchange', render);
render();
