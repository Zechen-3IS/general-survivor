# 阿里云 ECS（99 计划）：部署后端

目标机器示例：`121.199.6.27`，Ubuntu 24.04，杭州。

```
浏览器 (GitHub Pages)
    │  JWT / HTTPS
    ▼
Nginx :80/:443  →  uvicorn :8001  →  SQLite
                      │
                 live_poller → live-tennis.cn
```

脚本复用 `deploy/oracle/`（`setup.sh` 已兼容 root / ubuntu）。

---

## 0. 控制台先确认

安全组入方向放行：**22 / 80 / 443**（源 `0.0.0.0/0`）。

---

## 1. 本机 SSH

阿里云自定义密码登录一般是 **root**：

```bash
ssh root@121.199.6.27
```

能进命令行即可。退出：`exit`。

---

## 2. 本机上传代码（在仓库根目录）

```bash
VM=root@121.199.6.27

rsync -avz --exclude '.venv' --exclude '__pycache__' --exclude '*.db' --exclude 'data/*.json' \
  services/api/ "$VM:~/survivor-api/"

rsync -avz deploy/oracle/ "$VM:~/survivor-api/deploy-oracle/"

# 可选：管理台
rsync -avz apps/admin/ "$VM:~/survivor-admin/"
```

没有 rsync 时用 scp 整目录拷贝亦可。

---

## 3. 服务器上安装

```bash
ssh root@121.199.6.27
cd ~/survivor-api
bash deploy-oracle/setup.sh
```

改环境变量：

```bash
sudo nano /etc/survivor-api.env
```

至少设置：

```env
CORS_ORIGINS=https://你的用户名.github.io
ADMIN_PASSWORD=强密码
JWT_SECRET=很长的随机串
```

```bash
sudo systemctl restart survivor-api
curl -s http://127.0.0.1:8001/health
```

外网试：`http://121.199.6.27/health`

---

## 4. HTTPS 与 Pages

有域名把 A 记录指到该 IP 后：

```bash
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d api.你的域名.com
```

GitHub Pages 的 `VITE_API_BASE` 必须是 **https** API 地址（Pages 本身是 https，不能调 http API）。

---

## 5. 灌库（可选）

空库无爬取/模拟，或把本机 `survivor_f3.db` 拷到 `/var/lib/survivor-api/survivor.db`（先 `systemctl stop survivor-api`，拷完 `chown survivor:survivor` 再启动）。详见 `deploy/oracle/README.md` 第 7 步。
