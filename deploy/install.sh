#!/usr/bin/env bash
# deploy/install.sh — GCP VM(리눅스)에 추세추종 엔진 설치 · systemd 서비스 등록
#
# 사용법 (저장소 폴더에서):
#   bash deploy/install.sh                    # 설치 + 모의투자 1회 점검 + 서비스 시작 (서비스명: upbit-trend)
#   bash deploy/install.sh --no-start         # 설치만 (서비스는 등록만, 시작 안 함)
#   SERVICE_NAME=upbit-trend-2 bash deploy/install.sh   # 같은 VM에 두 번째 계정용 엔진을 다른 이름으로 설치
#
# 같은 VM에서 계정을 여러 개 돌리려면 이 저장소를 별도 폴더로 각각 clone 하고
# (예: ~/upbit_bitcoin_api_trade, ~/upbit_bitcoin_api_trade_2), 폴더마다 SERVICE_NAME 을 다르게 지정하세요.
# 처음 실행 시 .env 가 없으면 .env.example 을 복사하고 멈춥니다 → 값을 채운 뒤 다시 실행하세요.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE="${SERVICE_NAME:-upbit-trend}"
RUN_USER="${SUDO_USER:-$(id -un)}"
START=1
[[ "${1:-}" == "--no-start" ]] && START=0

cd "$APP_DIR"
echo "▶ 설치 경로: $APP_DIR (실행 사용자: $RUN_USER)"

# 1) Python 3.10+ 확인
PY="$(command -v python3 || true)"
if [[ -z "$PY" ]] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "✖ Python 3.10 이상이 필요합니다. (예: sudo apt install -y python3 python3-venv)"; exit 1
fi

# 2) 가상환경 + 패키지
if [[ ! -x .venv/bin/python ]]; then
  "$PY" -m venv .venv || { echo "✖ venv 생성 실패 — sudo apt install -y python3-venv 후 다시 실행"; exit 1; }
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements-dev.txt
echo "✔ 패키지 설치 완료"

# 3) .env
if [[ ! -f .env ]]; then
  cp .env.example .env
  chmod 600 .env
  echo "✖ .env 를 만들었습니다. 업비트 키 · 텔레그램 값을 채운 뒤 다시 실행하세요:  nano $APP_DIR/.env"
  exit 1
fi
chmod 600 .env

# 4) 테스트 (네트워크 불필요)
.venv/bin/python -m pytest -q -p no:cacheprovider
echo "✔ 테스트 통과"

# 5) 1회 점검: 실제 업비트 시세로 리밸런싱 1회 (PAPER_TRADING=true 면 주문 없음)
if grep -qiE '^PAPER_TRADING=(false|0|no|off)' .env; then
  echo "⚠ .env 가 실거래(PAPER_TRADING=false) 입니다 — 1회 점검을 건너뜁니다."
else
  .venv/bin/python main.py --once || true
  echo "✔ 모의투자 1회 점검 완료 (텔레그램 메시지와 logs/trade.log 를 확인하세요)"
fi

# 6) systemd 서비스 등록
UNIT="/etc/systemd/system/${SERVICE}.service"
sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=Upbit trend-following engine
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python main.py
Restart=always
RestartSec=30
User=${RUN_USER}

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE" >/dev/null
echo "✔ 서비스 등록: $UNIT"

if [[ "$START" == 1 ]]; then
  sudo systemctl restart "$SERVICE"
  sleep 3
  sudo systemctl --no-pager --lines=15 status "$SERVICE" || true
  echo "✔ 실행 중 — 로그 보기: journalctl -u $SERVICE -f"
fi
