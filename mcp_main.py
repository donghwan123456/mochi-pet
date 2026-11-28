# -*- coding: utf-8 -*-
"""기억 도구(MCP 서버)만 들어 있는 작은 실행 파일의 시작점 → 빌드하면 MochiMemory.exe

Claude 앱·Claude Code·Codex 는 대화를 시작할 때마다 이 서버를 새로 띄운다. 펫 본체(Mochi.exe)를 --mcp 로 띄우면
그때마다 수천 개 파일을 임시 폴더에 풀어야 해서 몇 초씩 걸리므로, 기억 읽기·쓰기에 필요한 부분만 따로 묶는다.
(본체가 처음 등록할 때 이 파일을 %LOCALAPPDATA%\\Mochi\\mcp 에 꺼내 두고 그 경로를 등록한다 — integrations.py)
"""
import sys


def main():
    try:
        import proc
        proc.note_runtime()         # 강제로 꺼졌을 때 남는 임시 폴더를 펫이 다음에 치울 수 있게 적어둠
    except Exception:
        pass
    try:
        import mcp_server
        mcp_server.serve()
    except Exception:               # 창 없는 exe 에서 '처리되지 않은 예외' 대화상자가 뜨지 않게
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
