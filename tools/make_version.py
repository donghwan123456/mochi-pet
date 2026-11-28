# -*- coding: utf-8 -*-
"""exe 의 '속성 → 자세히'에 보이는 버전 정보 파일 만들기 (build.cmd 가 빌드 전에 실행)

  python tools\\make_version.py <이름> <설명> <출력 파일>

버전 번호는 settings.VERSION 한 곳에서만 관리한다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import settings  # noqa: E402

TEMPLATE = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041204B0', [
      StringStruct('CompanyName', 'Mochi'),
      StringStruct('FileDescription', '{desc}'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{name}'),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', 'Mochi'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [0x0412, 1200])])
  ]
)
"""


def main():
    name, desc, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    nums = [int(x) for x in settings.VERSION.split(".") if x.isdigit()][:4]
    tup = tuple(nums + [0] * (4 - len(nums)))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(TEMPLATE.format(tup=tup, ver=settings.VERSION, name=name, desc=desc), encoding="utf-8")


if __name__ == "__main__":
    main()
