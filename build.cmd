@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Mochi exe 빌드 ===
set ADD=--add-data "prompts;prompts" --add-data "characters;characters"
if exist credentials.json set ADD=%ADD% --add-data "credentials.json;."
".venv\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --windowed --name Mochi ^
  --collect-all googleapiclient --collect-all google_auth_oauthlib ^
  --collect-all icalendar --collect-all recurring_ical_events ^
  --hidden-import anthropic --hidden-import openai --hidden-import PIL.ImageTk ^
  %ADD% mochi.pyw
if errorlevel 1 (echo 빌드 실패 & pause & exit /b 1)
echo.
echo 완료: %~dp0dist\Mochi.exe
echo 이 파일 하나만 다른 사람에게 주면 돼요. (Node.js는 구독 로그인 방식에서만 필요)
echo 캐릭터 추가: characters\<id>\sprite.png + info.json 을 넣고 다시 빌드
pause
