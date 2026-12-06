# Oracle Cloud Always Free：部署后端

目标：在免费虚拟机上常驻跑 FastAPI，网页继续用 GitHub Pages。

```
浏览器 (GitHub Pages)
    │  JWT / HTTPS
    ▼
Nginx :443  →  uvicorn :8001  →  SQLite 文件
                  │
             live_poller → live-tennis.cn
```

---

## 第 0 步：你电脑上先准备好

1. 本机终端能用 `ssh`
2. 项目代码在本机（本仓库）
3. Oracle 控制台能登录：https://cloud.oracle.com/

下面用占位符：

- `USER`：SSH 用户（Ubuntu 镜像一般是 `ubuntu`）
- `VM_IP`：实例公网 IP
- `KEY`：你下载的私钥路径，如 `~/Downloads/ssh-key.key`
- `PAGES`：你的网页域名，如 `https://你的用户名.github.io` 或 `https://你的用户名.github.io/仓库名`

---

## 第 1 步：创建 Always Free 虚拟机

1. 控制台左上角选一个区域（亚太可试 `Japan Central (Osaka)` / `Japan East (Tokyo)` / `South Korea Central (Seoul)`；提示 Out of capacity 就换区）
2. **Compute → Instances → Create instance**
3. 建议选项：
   - **Name**：`survivor-api`
   - **Image**：`Ubuntu 22.04` 或 `24.04`
   - **Shape**：Always Free  
     - 优先 **VM.Standard.A1.Flex**（Ampere ARM）：OCPU `1`、内存 `6 GB` 即可  
     - 若 A1 没容量，再用 **VM.Standard.E2.1.Micro**
   - **Networking**：勾选分配公网 IP
   - **SSH keys**：上传或粘贴你的公钥；没有就用 `ssh-keygen -t ed25519` 生成，把 `.pub` 贴上去，私钥自己保存好
4. Create → 等状态变成 **Running** → 记下 **Public IP**

---

## 第 2 步：放行端口（安全列表）

1. 点进实例 → 主 VNIC → Subnet → **Security Lists** → Default Security List  
2. **Add Ingress Rules**（入站）至少加：

| Source | Protocol | Destination Port | 用途 |
|--------|----------|------------------|------|
| `0.0.0.0/0` | TCP | 22 | SSH |
| `0.0.0.0/0` | TCP | 80 | HTTP |
| `0.0.0.0/0` | TCP | 443 | HTTPS |

3. 若实例还开了 **Network Security Group**，同样规则也加一份。

---

## 第 3 步：本机 SSH 登录试一下

```bash
chmod 600 "$KEY"
ssh -i "$KEY" ubuntu@$VM_IP
```

能进去出现命令行即可。退出：`exit`

> Oracle Linux 镜像用户可能是 `opc`，不是 `ubuntu`。

---

## 第 4 步：把代码传到服务器

在**你自己的电脑**、仓库根目录执行（改占位符）：

```bash
# 只同步后端（够用）
rsync -avz -e "ssh -i $KEY" \
  --exclude '.venv' --exclude '__pycache__' --exclude '*.db' --exclude 'data/*.json' \
  services/api/ ubuntu@$VM_IP:~/survivor-api/

# 管理台静态页（可选，API 会挂 /admin-ui）
rsync -avz -e "ssh -i $KEY" \
  apps/admin/ ubuntu@$VM_IP:~/survivor-admin/
```

没有 `rsync` 可用 scp：

```bash
scp -i "$KEY" -r services/api ubuntu@$VM_IP:~/survivor-api-tmp
ssh -i "$KEY" ubuntu@$VM_IP 'rm -rf ~/survivor-api && mv ~/survivor-api-tmp ~/survivor-api'
```

把本仓库的 `deploy/oracle/` 也拷上去：

```bash
rsync -avz -e "ssh -i $KEY" deploy/oracle/ ubuntu@$VM_IP:~/survivor-api/deploy-oracle/
```

---

## 第 5 步：在服务器上安装并启动 API

SSH 进机器后：

```bash
cd ~/survivor-api
bash deploy-oracle/setup.sh
```

脚本会：

- 安装 Python3 / venv / Nginx
- 创建虚拟环境并 `pip install -r requirements.txt`
- 写入 `/etc/survivor-api.env`（请改里面的密钥）
- 安装 systemd 服务 `survivor-api`
- 配 Nginx 反代到 `127.0.0.1:8001`

然后**一定要改环境变量**：

```bash
sudo nano /etc/survivor-api.env
```

至少改：

```env
JWT_SECRET=请换成很长的随机字符串
ADMIN_PASSWORD=请换成强密码
CORS_ORIGINS=https://你的用户名.github.io,https://你的用户名.github.io/仓库名
DATABASE_URL=sqlite:////var/lib/survivor-api/survivor.db
```

保存后：

```bash
sudo systemctl restart survivor-api
sudo systemctl status survivor-api
curl -s http://127.0.0.1:8001/health
```

本机浏览器试（先 HTTP）：

```text
http://VM_IP/health
```

应看到 `{"ok":true,...}`。

---

## 第 6 步（推荐）：HTTPS

有域名时（把域名 A 记录指到 `VM_IP`）：

```bash
sudo apt-get update
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d api.你的域名.com
```

没有域名也行：可先用 `http://VM_IP` 联调（浏览器可能提示不安全；网页若是 HTTPS Pages，会因混合内容拦 HTTP API——这时**必须上 HTTPS**，或临时用 Pages 也走自定义域 HTTP，不推荐）。

**GitHub Pages 是 https 时，API 也必须是 https**，否则网页调不了接口。

临时无免费子域方案示例：DuckDNS / Cloudflare 等指到 `VM_IP`，再跑 certbot。

---

## 第 7 步：灌数据（可选）

新机器上是空库。需要赛历/模拟选人时，SSH 上执行：

```bash
cd ~/survivor-api
source .venv/bin/activate
# 抓全年赛历
python -m scripts.crawl_season --season 2026 --full-season
# 模拟到年终（耗时长）
python -m scripts.sim_season --season 2026 --users 400 --as-of 2026-11-30 --skip-crawl
```

或把本机已有的 `survivor_f3.db` 拷上去替换（先停服务）：

```bash
sudo systemctl stop survivor-api
# 本机执行：
# scp -i $KEY services/api/survivor_f3.db ubuntu@$VM_IP:/tmp/survivor.db
sudo mv /tmp/survivor.db /var/lib/survivor-api/survivor.db
sudo chown survivor:survivor /var/lib/survivor-api/survivor.db
sudo systemctl start survivor-api
```

---

## 第 8 步：打通网页

1. 仓库 Settings → Secrets and variables → Actions → **Variables**
2. 设 `VITE_API_BASE=https://你的API域名`（或暂时 `http://VM_IP`，仅当 Pages 也非强制 HTTPS 时）
3. 子路径部署再设 `VITE_BASE=/仓库名/`
4. 跑 workflow **Deploy player web**，或推送 `apps/web`
5. 打开 Pages 地址，注册账号，看赛历是否能加载

确认 `/etc/survivor-api.env` 里 `CORS_ORIGINS` 包含 Pages 的精确 Origin（含 `https://`，子路径站点 Origin 一般仍是 `https://user.github.io`，不要带仓库名路径）。

---

## 常用命令

```bash
sudo systemctl status survivor-api
sudo journalctl -u survivor-api -f          # 看日志
sudo systemctl restart survivor-api
sudo nginx -t && sudo systemctl reload nginx
```

更新代码后再发布：

```bash
# 本机 rsync 之后，在服务器：
cd ~/survivor-api
source .venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart survivor-api
```

---

## 常见问题

| 现象 | 处理 |
|------|------|
| Create instance 没容量 | 换区域 / 换 Shape / 过几天再试 |
| SSH 超时 | 查 Security List 是否放行 22；确认用了对的密钥和用户名 |
| Pages 能开但接口失败 | 看浏览器 F12 → Network；多半是 CORS 或 API 仍是 HTTP |
| `/health` 通但数据空 | 还没灌库，做第 7 步 |
| 重启 VM 后服务没了 | `sudo systemctl enable survivor-api`（setup.sh 已 enable） |
