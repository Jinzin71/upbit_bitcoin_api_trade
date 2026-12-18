# GCP VM 상시 실행 가이드 (e2-micro, Debian 12)

VM 자체는 계속 켜져 있지만, SSH 창을 닫거나 메모리가 부족하면 매매 프로그램만 꺼집니다.
이 폴더의 파일로 **systemd 서비스**(자동 재시작·부팅 시 자동 시작)와 **2GB 스왑**을 설정합니다.

| 파일 | 역할 |
|---|---|
| `upbit-agents.service` | 에이전트 팀(`run_agents.py --loop`) 상시 실행. 기본 **모의거래** |
| `upbit-dashboard.service` | Streamlit 대시보드(선택). localhost 전용 |
| `setup_swap.sh` | 2GB 스왑 생성 + fstab 등록 |
| `install.sh` | 위 과정을 한 번에 실행 |

## 설치
```bash
cd ~
git clone https://github.com/Jinzin71/upbit_bitcoin_api_trade.git
cd upbit_bitcoin_api_trade
nano .env            # UPBIT_ACCESS_KEY, UPBIT_SECRET_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY 등 (직접 작성, 저장소에 올리지 마세요)
bash deploy/install.sh
```
경로나 사용자명이 `/home/magiciansace/upbit_bitcoin_api_trade`와 다르면 `*.service`의 `User`, `WorkingDirectory`, `ExecStart`, `EnvironmentFile`을 먼저 고치세요.
에이전트 팀 코드가 `main`에 아직 병합되지 않았다면 `git checkout <브랜치>` 후 실행하세요.

## 확인
```bash
systemctl status upbit-agents          # active (running) 이어야 함
journalctl -u upbit-agents -f          # 실시간 로그 (Ctrl+C 로 나가도 서비스는 계속 실행)
journalctl -u upbit-agents --since "1 hour ago"
tail -f logs/trade.log                 # 주문/오류 로그
free -h                                # Swap 2.0G 확인
```

## 관리
```bash
sudo systemctl restart upbit-agents    # 재시작 (.env 수정 후 필요)
sudo systemctl stop upbit-agents       # 중지
sudo systemctl disable upbit-agents    # 부팅 시 자동 시작 해제
```

## 대시보드 (선택)
메모리가 빠듯하므로 필요할 때만 켜세요.
```bash
sudo systemctl start upbit-dashboard
# 내 PC에서 SSH 터널:  gcloud compute ssh <VM이름> -- -L 8501:localhost:8501
# 브라우저: http://localhost:8501
sudo systemctl stop upbit-dashboard
```

## 실거래 전환 (신중히)
기본은 모의거래입니다. 실거래는 `.env`에 `AGENT_LIVE_TRADING=true`를 추가하고 `upbit-agents.service`의 `ExecStart` 끝에 `--live`를 붙인 뒤
`sudo cp deploy/upbit-agents.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl restart upbit-agents` 하세요.
백테스트 검증(`AGENT_REQUIRE_VALIDATION`)을 통과해야 실거래가 허용됩니다.

## 꺼졌을 때 원인 찾기
```bash
sudo dmesg | grep -i kill              # 결과가 있으면 메모리 부족(OOM)으로 종료된 것
journalctl -u upbit-agents -n 100
```
스왑을 켠 뒤에도 OOM이 반복되면 대시보드를 끄거나 VM을 e2-small로 올리는 것을 고려하세요.

## 참고
- 무료 체험이 끝난 뒤 결제 계정을 업그레이드하지 않으면 GCP가 VM을 정지시킵니다. [결제 페이지](https://console.cloud.google.com/billing)에서 확인하세요.
- 이 서버에서 업비트 API 접속 허용 IP 설정을 쓰고 있다면 VM의 외부 IP(고정 IP 권장)를 업비트에 등록해야 합니다.
