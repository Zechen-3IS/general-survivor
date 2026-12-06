# 后端 API（0.8.0-web）

玩家网页见 [`apps/web`](../../apps/web)：昵称+密码注册/登录（`POST /auth/register`、`POST /auth/login`）。

## 独立管理台（与小程序分离）

浏览器打开：`http://127.0.0.1:8001/admin-ui/`  
登录：`admin` / `admin`（`ADMIN_USERNAME` / `ADMIN_PASSWORD`）

| 能力 | 路径 |
|------|------|
| 总览 | `GET /admin/overview` |
| 用户 | `GET/PATCH /admin/users…`、代发复活符 |
| 报名调剂 | `GET /admin/slots`、`…/registration`、`POST …/allocate`、`POST /admin/entries/register` |
| 全年模拟 | `POST /admin/dev/sim-season` 或 `python -m scripts.sim_season` |
| 每轮 S/P | `PUT /admin/tournaments/{id}/days` |
| 结算/赛果 | `/admin/dev/settle-day`、`sync-scores`、`fixture`…（需 admin） |

管理登录：`POST /auth/admin/login`

## 赛季巡回赛抓取（真实数据）

```bash
cd services/api
source .venv/bin/activate
python -m scripts.crawl_season --season 2026 --opened-only --as-of 2026-08-11
```

输出：`data/season_2026_opened.json`，并写入表 `season_events`。

| Tour | 源 | 说明 |
|------|----|------|
| ATP | 丘网 `calendar_list` | 级别 / drawId / 巡回赛周 |
| WTA | 丘网 `calendar_list` | 级别 / drawId / 巡回赛周 |

查询：`GET /calendar/season/2026?openedOnly=true`  
触发：`POST /admin/dev/crawl-season-calendar`（管理员）

> 赛季日历与签表/赛果一律走丘网 draw。

## 玩法接口

- `GET /me/inventory` / 复活商店
- `GET /rankings/tournament/current` 本站榜
- `GET /rankings/season?tour=ATP|WTA` 52 周总积分榜（按性别线分榜；大满贯强制计入 / 本线 1000 配额）
- `GET /rankings/season/users/{userId}?tour=ATP|WTA` 单用户各站得分明细
- `GET /tournaments/{id}/board?sync=true` 本站选人榜（丘网真实签表 + 模拟玩家按真结果结算）
- `POST /admin/dev/sync-tournament-replay` 同步并重放指定站

健康检查：`0.8.0-web`

## Fly.io 部署

见仓库根 [`README.md`](../../README.md)。镜像：`services/api/Dockerfile`（构建上下文为仓库根）。
