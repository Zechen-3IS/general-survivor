# 签表幸存者 · 独立运营台

与玩家网页完全分离；生产走隐藏路径 `/gs-ops/`，需 `ADMIN_USERNAME` / `ADMIN_PASSWORD`。

## 推荐：随 API 同域打开（无需 Node）

1. 启动 API：`uvicorn app.main:app --reload --host 0.0.0.0 --port 8001`
2. 浏览器打开：**http://127.0.0.1:8001/gs-ops/**（兼容 `/admin-ui/`）
3. 登录：环境变量 `ADMIN_USERNAME` / `ADMIN_PASSWORD`（生产务必改掉默认值）

## 可选：Vite 开发热更新

```bash
npm install
npm run dev
```

打开 http://127.0.0.1:5173 （已代理 `/api` → 8001）。

## 能力

- 用户：搜列表、改钱包/角色、纠错对局状态、查看该用户选人
- **选人总览**：按时段 / 赛事 / 用户筛选全部主选·备选·结算
- **报名调剂**：结束报名、重新开放、预览/强制执行调剂、代报名
- 赛事：编辑每日 S（积分）/ P（奖金）
- 运营：手动结算、同步赛果、fixture、改单场胜负、锁选
