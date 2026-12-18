#!/usr/bin/env bash
# 2GB 스왑 파일 생성 (재부팅 후에도 유지). 사용법: sudo bash deploy/setup_swap.sh [크기GB]
set -euo pipefail
SIZE_GB="${1:-2}"
SWAPFILE=/swapfile

if [ "$(id -u)" -ne 0 ]; then
  echo "sudo 로 실행하세요: sudo bash $0" >&2; exit 1
fi
if swapon --show | grep -q "$SWAPFILE"; then
  echo "이미 스왑이 활성화되어 있습니다."; swapon --show; exit 0
fi

fallocate -l "${SIZE_GB}G" "$SWAPFILE" || dd if=/dev/zero of="$SWAPFILE" bs=1M count=$((SIZE_GB*1024))
chmod 600 "$SWAPFILE"
mkswap "$SWAPFILE"
swapon "$SWAPFILE"
grep -q "^$SWAPFILE" /etc/fstab || echo "$SWAPFILE none swap sw 0 0" >> /etc/fstab
# 스왑을 너무 일찍 쓰지 않도록
echo "vm.swappiness=10" > /etc/sysctl.d/99-swappiness.conf
sysctl -p /etc/sysctl.d/99-swappiness.conf >/dev/null
echo "완료:"; free -h
