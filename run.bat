@echo off
chcp 65001 >nul
echo ==========================================
echo   🚀 업비트 트레이딩 대시보드 실행 중...
echo ==========================================
echo.

cd /d "%~dp0"
python -m streamlit run app.py --server.port 8501

pause
