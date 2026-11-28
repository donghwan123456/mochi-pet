# -*- coding: utf-8 -*-
"""자가 점검 결과(JSON)를 GitHub Actions 화면의 한 줄 알림으로 바꿔 줌 (빌드 설정 .github/workflows/build.yml 이 씀)

  python tools/ci_report.py <selftest.json> <이름>

통과하면 notice, 하나라도 실패하면 error 로 적고 종료 코드 1.
"""
import json
import sys


def main():
    path, label = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "selftest")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"::error title=selftest {label}::no result file ({type(e).__name__}: {e})")
        return 1
    bad = [c for c in data.get("checks", []) if not c.get("ok")]
    head = f"v{data.get('version')} frozen={data.get('frozen')} python={data.get('python')} {data.get('platform')}"

    def one_line(text):         # 알림은 한 줄이어야 하고 너무 길면 잘림
        return " ".join(str(text).split())[:700].replace("::", ": :")
    if bad:
        for c in bad:
            print(f"::error title=selftest {label} - {c.get('name')}::{one_line(c.get('detail'))}")
        print(f"::error title=selftest {label}::{len(bad)} of {len(data.get('checks', []))} checks failed | {one_line(head)}")
        return 1
    last = data.get("checks", [{}])[-1].get("detail", "")
    print(f"::notice title=selftest {label}::all {len(data.get('checks', []))} checks passed | {one_line(head)} | {one_line(last)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
