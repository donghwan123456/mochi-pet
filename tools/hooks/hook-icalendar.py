# PyInstaller 훅: icalendar 의 코드만 넣고 시험 파일(tests, 340여 개)은 뺀다.
# 한 파일 exe 는 실행할 때마다 내용물을 임시 폴더에 풀기 때문에, 안 쓰는 파일을 빼면 시작이 빨라진다.
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules("icalendar", filter=lambda name: ".tests" not in name and not name.endswith(".cli"))
excludedimports = ["icalendar.tests"]
