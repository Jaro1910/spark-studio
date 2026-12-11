@echo off

set PORT=8000

echo === Start backendu (uvicorn, port %PORT%) ===
start "Spark Studio — backend (port %PORT%)" cmd /k venv\Scripts\python.exe -m uvicorn src.api.main:app --port %PORT%

echo Czekam 4s, zeby backend wstal...
timeout /t 4 /nobreak >nul

echo === Otwieram UI w przegladarce ===
start "" "%~dp0ui\index.html"

echo.
echo Backend dziala w osobnym oknie konsoli — NIE zamykaj go w trakcie pracy.
echo Aby zatrzymac caly system: zamknij okno "Spark Studio - backend".
echo.
pause