# 签表幸存者 · 独立管理台

与玩家微信小程序分离。

## 推荐：随 API 同域打开（无需 Node）

1. 启动 API：`uvicorn app.main:app --reload --host 0.0.0.0 --port 8001`
2. 浏览器打开：**http://127.0.0.1:8001/admin-ui/**
3. 登录：默认 **admin / admin**（环境变量 `ADMIN_USERNAME` / `ADMIN_PASSWORD`）

## 可选：Vite 开发热更新

若本机有 Node：

```bash
npm install
npm run dev
```

打开 http://127.0.0.1:5173 （已代理 `/api` → 8001）。

## 能力

- 用户：搜列表、改钱包/角色、代发复活符、纠错对局状态
- **报名调剂**：按时段+性别线查看候选容量、代报名、预览/执行调剂（正赛·资格赛·迁站）
- 赛事：编辑每日 S（积分）/ P（奖金）
- 运营：手动结算、同步赛果、fixture、改单场胜负、锁选
- **全年模拟**：运营台「生成全年模拟数据」或 `python -m scripts.sim_season`（真实赛历 + 模拟玩家/选人/积分）
