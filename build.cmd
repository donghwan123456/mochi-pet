@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Mochi exe 빌드 ===
rem 실행 중인 exe 는 덮어쓸 수 없으니 먼저 끔 (개발용으로 띄운 pythonw 펫은 건드리지 않음)
taskkill /IM Mochi.exe /F >nul 2>nul
taskkill /IM MochiMemory.exe /F >nul 2>nul
set PY=".venv\Scripts\python.exe"
set PYI=".venv\Scripts\pyinstaller.exe"

rem 파일 속성에 보이는 버전 정보 (번호는 settings.py 의 VERSION 한 곳에서 관리)
%PY% tools\make_version.py Mochi "Mochi desktop pet" build\meta\version_mochi.txt
if errorlevel 1 goto fail
%PY% tools\make_version.py MochiMemory "Mochi memory tool" build\meta\version_memory.txt
if errorlevel 1 goto fail

rem 1) 기억 도구만 든 작은 exe: 다른 AI 앱(Claude 앱, Claude Code, Codex)이 대화마다 띄우는 것.
rem    본체를 통째로 띄우면 그때마다 몇 초씩 걸려서 따로 묶음. 본체 안에 넣어 두었다가 필요할 때 꺼내 씀.
%PYI% --noconfirm --clean --onefile --windowed --name MochiMemory ^
  --icon assets\mochi.ico --version-file build\meta\version_memory.txt ^
  mcp_main.py
if errorlevel 1 goto fail

rem 2) 본체
set ADD=--add-data "prompts;prompts" --add-data "characters;characters" --add-data "assets\mochi.ico;assets" --add-data "dist\MochiMemory.exe;mcp"
rem 구글 캘린더 '바로 추가'용 등록 파일: 있으면 exe 안에 넣음 (깃에는 올라가지 않는 파일)
if exist credentials.json set ADD=%ADD% --add-data "credentials.json;."
%PYI% --noconfirm --clean --onefile --windowed --name Mochi ^
  --icon assets\mochi.ico --version-file build\meta\version_mochi.txt ^
  --additional-hooks-dir tools\hooks ^
  --collect-submodules googleapiclient --collect-all google_auth_oauthlib ^
  --hidden-import icalendar --hidden-import recurring_ical_events ^
  --hidden-import anthropic --hidden-import openai --hidden-import PIL.ImageTk --hidden-import websocket ^
  --exclude-module PIL._avif --exclude-module PIL._imagingft --exclude-module PIL._imagingcms ^
  %ADD% mochi.pyw
if errorlevel 1 goto fail

rem 3) 만든 파일이 이 PC에서 제대로 도는지 스스로 점검 (창 없이, 사용자 데이터는 건드리지 않음)
del /q build\meta\selftest.json >nul 2>nul
start "" /wait dist\Mochi.exe --selftest "%~dp0build\meta\selftest.json"
if errorlevel 1 (
  echo 자가 점검 실패: build\meta\selftest.json 을 확인하세요
  goto fail
)
echo.
echo 완료: %~dp0dist\Mochi.exe  (자가 점검 통과)
echo 이 파일 하나만 다른 사람에게 주면 돼요. (Node.js는 구독 로그인 방식에서만 필요하고, 펫이 알아서 받아요)
echo 캐릭터 추가: characters\^<id^>\sprite.png + info.json 을 넣고 다시 빌드
if not "%1"=="nopause" pause
exit /b 0

:fail
echo 빌드 실패
if not "%1"=="nopause" pause
exit /b 1
