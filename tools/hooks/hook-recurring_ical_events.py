# PyInstaller 훅: recurring_ical_events 의 코드만 넣고 시험 파일(test, 170여 개)은 뺀다. (hook-icalendar.py 와 같은 이유)
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules("recurring_ical_events", filter=lambda name: ".test" not in name)
excludedimports = ["recurring_ical_events.test"]
