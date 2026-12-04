@echo off
chcp 949 >nul
cd /d "%~dp0"
title 승산공인중개사무소 - 백업
if exist ".venv\Scripts\python.exe" goto ask
echo 아직 설치가 되지 않았습니다. 이 폴더의 설치하기.bat 를 먼저 실행하세요.
pause
exit /b 1

:ask
echo 매물 폴더, 접수 내역 등 data 폴더, 키 파일을 날짜별로 백업합니다.
echo.
echo USB 에 백업하려면 USB 드라이브 글자를 입력하세요 (예: E).
set "DRIVE="
set /p DRIVE=그냥 Enter 를 누르면 프로젝트의 백업 폴더에 만듭니다: 
if "%DRIVE%"=="" goto local
".venv\Scripts\python.exe" main.py backup "%DRIVE:~0,1%:\"
goto end

:local
".venv\Scripts\python.exe" main.py backup

:end
echo.
pause
