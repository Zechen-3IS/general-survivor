# 签表幸存者（旧纳版）

网球签表幸存者游戏：玩家按赛历报名，每日从签表选人，幸存得分；支持备选、调剂、复活卡与 52 周排名。

## 架构

| 组件 | 路径 | 说明 |
|------|------|------|
| 玩家网页 | [`apps/web`](apps/web) | Vite 静态站 → GitHub Pages |
| FastAPI | [`services/api`](services/api) | 报名 / 选人 / 结算 / 商店；推荐 Oracle Always Free / 也可 Fly.io |
| 管理台 | [`apps/admin`](apps/admin) | 运维 UI（也可由 API 挂 `/admin-ui`） |
| 小程序 | [`apps/miniprogram`](apps/miniprogram) | 遗留客户端，不再作为主入口 |
| 规则 | [`rule.md`](rule.md) | 玩法全文 |

```
Browser (GitHub Pages)  --JWT-->  FastAPI (Oracle / Fly)  -->  SQLite
                                      |
                                 live_poller → live-tennis.cn
```

## 本地快速开始

```bash
# API
cd services/api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8001

# 网页（另开终端）
cd apps/web
npm install
npm run dev
```

打开 `http://127.0.0.1:5174/`，注册昵称+密码后即可玩。

管理台：`http://127.0.0.1:8001/admin-ui/`（默认 `admin` / `admin`）。

## 部署（免费向）

### API → Oracle Cloud Always Free（推荐）

逐步说明与脚本见 [`deploy/oracle/README.md`](deploy/oracle/README.md)：

1. 控制台创建 Ubuntu Always Free 实例，放行 22/80/443  
2. 本机 `rsync` 上传 `services/api`  
3. 服务器执行 `bash deploy-oracle/setup.sh`  
4. 改 `/etc/survivor-api.env` 的密钥与 `CORS_ORIGINS`  
5. 配 HTTPS，再把 Pages 的 `VITE_API_BASE` 指到该地址  

### API → Fly.io（备选）

```bash
cd services/api
fly apps create general-survivor-api
fly volumes create survivor_data --size 1 -a general-survivor-api
fly secrets set JWT_SECRET='...' ADMIN_PASSWORD='...' \
  CORS_ORIGINS='https://YOUR_USER.github.io' -a general-survivor-api
fly deploy --ha=false
```

### 网页 → GitHub Pages

1. 仓库 Settings → Pages → Source: GitHub Actions  
2. 设变量 `VITE_API_BASE=https://你的API域名`  
3. 若站点在子路径，再设 `VITE_BASE=/REPO_NAME/`  
4. 推送 `apps/web` 或手动跑 workflow `Deploy player web`

## 环境变量（API）

| 变量 | 含义 |
|------|------|
| `DATABASE_URL` | 默认本地 `sqlite:///./survivor_f3.db`；Fly 用 `sqlite:////data/survivor.db` |
| `JWT_SECRET` | 生产必改 |
| `CORS_ORIGINS` | 逗号分隔前端源 |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | 管理台 |
| `LIVE_SYNC_ENABLED` | 丘网直播同步（默认开） |
