# 签表幸存者 · 玩家网页

Vite 静态站，替代微信小程序作为玩家入口。调用同一套 FastAPI。

## 本地开发

先启动 API（默认 `http://127.0.0.1:8001`），再：

```bash
cd apps/web
npm install
npm run dev
```

打开 `http://127.0.0.1:5174/`。开发态通过 Vite 代理 `/api` → `8001`。

## 登录

- 注册 / 登录：`POST /auth/register`、`POST /auth/login`（昵称 + 4–16 位密码）
- Token 存 `localStorage`

## 页面

- 默认 Tab 为**赛历**（按开赛时间倒序，最新在上）
- **物品**：复活卡按种类汇总数量 + 明细
- **商店**：虚拟币购买复活卡
- 无「去选人」页；点进站可报名 / 看本站榜 / 选人记录

## 生产构建

```bash
VITE_API_BASE=https://YOUR_APP.fly.dev npm run build
```

若站点挂在 GitHub Pages 子路径（`https://user.github.io/repo/`）：

```bash
VITE_BASE=/repo/ VITE_API_BASE=https://YOUR_APP.fly.dev npm run build
```

GitHub Actions：`.github/workflows/deploy-web.yml`（需仓库变量 `VITE_API_BASE`，可选 `VITE_BASE`）。
