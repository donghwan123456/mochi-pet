#!/bin/bash
# macOS 용 앱 만들기:  dist/Mochi.app  →  dist/Mochi-macOS-<arm64|x64>.zip
#   bash build_mac.sh
# 준비물: Python 3.12 이상 (python.org 설치본이나 Homebrew). 나머지는 이 스크립트가 .venv 에 설치함.
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv
fi
.venv/bin/python -m pip install --quiet --upgrade pip
# 미리 만들어진 꾸러미(wheel)만 설치 (인텔 맥용이 없는 최신 버전을 소스에서 빌드하려다 실패하지 않게)
.venv/bin/python -m pip install --quiet --only-binary=:all: -r requirements-dev.txt

ADD=(--add-data "prompts:prompts" --add-data "characters:characters" --add-data "assets/mochi.png:assets")
# 구글 캘린더 '바로 추가'용 등록 파일: 있으면 앱 안에 넣음 (깃에는 올라가지 않는 파일)
if [ -f credentials.json ]; then
  ADD+=(--add-data "credentials.json:.")
fi

rm -rf build/Mochi dist/Mochi dist/Mochi.app
.venv/bin/pyinstaller --noconfirm --clean --windowed --name Mochi \
  --icon assets/mochi.icns --osx-bundle-identifier io.github.mochi-pet \
  --additional-hooks-dir tools/hooks \
  --collect-submodules googleapiclient --collect-all google_auth_oauthlib \
  --hidden-import icalendar --hidden-import recurring_ical_events \
  --hidden-import anthropic --hidden-import openai --hidden-import PIL.ImageTk --hidden-import websocket \
  --exclude-module PIL._avif --exclude-module PIL._imagingft --exclude-module PIL._imagingcms \
  "${ADD[@]}" mochi.pyw

# 버전 번호를 앱 정보에 적음 (Finder 의 '정보 가져오기'에 보이는 값). 번호는 settings.py 의 VERSION 한 곳에서 관리
VERSION="$(.venv/bin/python -c 'import re,io; print(re.search(r"VERSION = \"([^\"]+)\"", io.open("settings.py", encoding="utf-8").read()).group(1))')"
PLIST="dist/Mochi.app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $VERSION" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName Mochi" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string Mochi" "$PLIST"

# 서명 (인증서 없이 '이 Mac 에서 만든 것' 표시만): Apple Silicon 에서는 서명이 전혀 없으면 실행되지 않음.
# Info.plist 를 고친 뒤에 다시 해야 서명이 깨지지 않음
codesign --force --deep --sign - dist/Mochi.app

# 만든 앱이 이 Mac 에서 제대로 도는지 스스로 점검 (창 없이, 사용자 데이터는 건드리지 않음)
mkdir -p build/meta
rm -f build/meta/selftest.json
if ! dist/Mochi.app/Contents/MacOS/Mochi --selftest "$PWD/build/meta/selftest.json"; then
  echo "자가 점검 실패: build/meta/selftest.json 을 확인하세요"
  cat build/meta/selftest.json 2>/dev/null || true
  exit 1
fi

ARCH="$(uname -m)"
[ "$ARCH" = "x86_64" ] && ARCH="x64"
OUT="dist/Mochi-macOS-$ARCH.zip"
rm -f "$OUT"
ditto -c -k --keepParent dist/Mochi.app "$OUT"
echo
echo "완료: $OUT  (자가 점검 통과, 버전 $VERSION)"
echo "받은 사람은 압축을 풀고 Mochi.app 을 '응용 프로그램' 폴더로 옮긴 뒤, 처음 한 번은 앱을 오른쪽 클릭 → '열기'로 실행해요."
