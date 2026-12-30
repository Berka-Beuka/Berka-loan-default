@echo off
rem 게임 서버와 공개 링크(ngrok)를 한꺼번에 켠다. 이미 켜져 있으면 그대로 쓴다.
title 게임 켜기
cd /d "%~dp0"
set "PORT=8000"
set "PY=%USERPROFILE%\miniconda3\envs\myenv\python.exe"
set "NGROK="
set "LINK="
for /f "delims=" %%i in ('where ngrok 2^>nul') do if not defined NGROK set "NGROK=%%i"
if not defined NGROK for /d %%d in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Ngrok*") do if exist "%%d\ngrok.exe" set "NGROK=%%d\ngrok.exe"

if not exist "%PY%" (
    echo [오류] 파이썬이 없습니다: %PY%
    goto end
)

echo [1/2] 게임 서버를 확인합니다...
call :server_on && goto server_ok
start "게임 서버" cmd /k ""%PY%" -m uvicorn backend.app.main:app --port %PORT%"
for /l %%i in (1,1,30) do (
    call :server_on && goto server_ok
    ping -n 2 127.0.0.1 >nul
)
echo [오류] 서버가 켜지지 않았습니다. "게임 서버" 창의 오류를 확인하세요.
goto end

:server_ok
echo       켜졌습니다: http://localhost:%PORT%

echo [2/2] 공개 링크를 확인합니다...
if not defined NGROK (
    echo [오류] ngrok이 없습니다. 이 PC에서만 게임할 수 있습니다.
    goto end
)
call :get_link
if defined LINK goto link_ok
start "공개 링크" cmd /k ""%NGROK%" http %PORT%"
for /l %%i in (1,1,15) do (
    ping -n 2 127.0.0.1 >nul
    call :get_link
    if defined LINK goto link_ok
)
echo [오류] 링크가 열리지 않았습니다. "공개 링크" 창의 오류를 확인하세요.
goto end

:link_ok
<nul set /p "=%LINK%" | "%SystemRoot%\System32\clip.exe"
echo       열렸습니다: %LINK%
echo.
echo 주소를 복사해 뒀습니다. 카카오톡에 Ctrl+V로 붙여 보내세요.
echo 끌 때는 "게임 서버" 창과 "공개 링크" 창을 닫으면 됩니다.

:end
echo.
pause
exit /b

:server_on
curl -s -f -m 3 -o nul http://127.0.0.1:%PORT%/docs
exit /b %errorlevel%

:get_link
for /f "delims=" %%u in ('%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -Command "(Invoke-RestMethod -TimeoutSec 3 http://127.0.0.1:4040/api/tunnels).tunnels[0].public_url" 2^>nul') do set "LINK=%%u"
exit /b
