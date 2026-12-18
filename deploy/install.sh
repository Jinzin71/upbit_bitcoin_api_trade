#!/usr/bin/env bash
# VM 에서 한 번에 설치: bash deploy/install.sh   (일반 사용자로 실행, sudo 비밀번호 필요할 수 있음)
set -euo pipefail
cd "$(dirname "$0")/.."
APP_DIR="$(pwd)"
[ "$APP_DIR" = "/home/magiciansace/upbit_bitcoin_api_trade" ] || \
  echo "경고: 서비스 파일은 /home/magiciansace/upbit_bitcoin_api_trade 경로를 가정합니다. 다르면 deploy/*.service 를 수정하세요."

sudo apt-get update -y && sudo apt-get install -y python3-venv python3-pip git
[ -d venv ] || python3 -m venv venv
venv/bin/pip install --upgrade pip
venv/bin/pip install -r requirements.txt

sudo bash deploy/setup_swap.sh 2
sudo cp deploy/upbit-agents.service /etc/systemd/system/
sudo cp deploy/upbit-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now upbit-agents.service
echo "에이전트 팀 서비스 시작됨. 대시보드는 필요할 때만: sudo systemctl enable --now upbit-dashboard"
systemctl --no-pager status upbit-agents.service | head -12
