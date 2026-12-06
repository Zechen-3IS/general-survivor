#!/usr/bin/env bash
# 在 Oracle 虚拟机上、~/survivor-api 目录执行：
#   bash deploy-oracle/setup.sh
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/survivor-api}"
ADMIN_SRC="${ADMIN_SRC:-$HOME/survivor-admin}"
DATA_DIR="/var/lib/survivor-api"
ENV_FILE="/etc/survivor-api.env"
SERVICE_DST="/etc/systemd/system/survivor-api.service"
NGINX_DST="/etc/nginx/sites-available/survivor-api"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if [[ ! -d "$APP_DIR/app" ]]; then
  echo "找不到 $APP_DIR/app。请先把 services/api 同步到 ~/survivor-api" >&2
  exit 1
fi

echo "==> 安装系统依赖"
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
  python3 python3-venv python3-pip nginx curl

echo "==> 系统用户 survivor"
if ! id survivor >/dev/null 2>&1; then
  sudo useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin survivor
fi
sudo mkdir -p "$DATA_DIR"
sudo chown -R survivor:survivor "$DATA_DIR"

# 让 survivor 能读代码目录（家目录默认常为 750；阿里云多为 root，Oracle 多为 ubuntu）
DEPLOY_USER="$(id -un)"
DEPLOY_GROUP="$(id -gn)"
sudo chmod 755 "$HOME"
sudo chown -R "$DEPLOY_USER:$DEPLOY_GROUP" "$APP_DIR"
sudo chmod -R a+rX "$APP_DIR"

if [[ -d "$ADMIN_SRC" ]]; then
  echo "==> 链接管理台到仓库期望路径 ../apps/admin"
  mkdir -p "$HOME/apps"
  ln -sfn "$ADMIN_SRC" "$HOME/apps/admin"
fi

echo "==> Python venv + 依赖"
cd "$APP_DIR"
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

if [[ ! -f "$ENV_FILE" ]]; then
  echo "==> 写入 $ENV_FILE（请随后修改密钥）"
  RAND="$(openssl rand -hex 32 2>/dev/null || python3 -c 'import secrets; print(secrets.token_hex(32))')"
  sudo tee "$ENV_FILE" >/dev/null <<EOF
DATABASE_URL=sqlite:////var/lib/survivor-api/survivor.db
JWT_SECRET=${RAND}
JWT_EXPIRE_HOURS=336
ADMIN_USERNAME=admin
ADMIN_PASSWORD=请立刻改掉
CORS_ORIGINS=http://127.0.0.1:5174,http://localhost:5174
LIVE_SYNC_ENABLED=true
LIVE_POLL_SECONDS=30
EOF
  sudo chmod 640 "$ENV_FILE"
  sudo chown root:survivor "$ENV_FILE"
else
  echo "==> 已存在 $ENV_FILE，跳过创建"
fi

echo "==> systemd"
# 按实际路径重写 WorkingDirectory / ExecStart
TMP_SERVICE="$(mktemp)"
sed \
  -e "s|/home/ubuntu/survivor-api|${APP_DIR}|g" \
  "$SCRIPT_DIR/survivor-api.service" > "$TMP_SERVICE"
sudo cp "$TMP_SERVICE" "$SERVICE_DST"
rm -f "$TMP_SERVICE"

echo "==> Nginx"
sudo cp "$SCRIPT_DIR/nginx-survivor-api.conf" "$NGINX_DST"
sudo ln -sfn "$NGINX_DST" /etc/nginx/sites-enabled/survivor-api
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl enable nginx
sudo systemctl restart nginx

echo "==> 启动 survivor-api"
sudo systemctl daemon-reload
sudo systemctl enable survivor-api
sudo systemctl restart survivor-api
sleep 2
sudo systemctl --no-pager --full status survivor-api || true

echo
echo "本机探测："
curl -sS http://127.0.0.1:8001/health || true
echo
echo
echo "下一步："
echo "  1) sudo nano $ENV_FILE   # 改 ADMIN_PASSWORD、CORS_ORIGINS"
echo "  2) sudo systemctl restart survivor-api"
echo "  3) 浏览器打开 http://<公网IP>/health"
echo "  4) 配 HTTPS 与 GitHub Pages 的 VITE_API_BASE（见 deploy/oracle/README.md）"
