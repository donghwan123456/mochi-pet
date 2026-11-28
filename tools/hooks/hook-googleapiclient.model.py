# PyInstaller 훅 (기본 제공 훅을 대신함).
# 기본 훅은 구글 API 설명 문서 611개(약 110MB)를 전부 exe에 넣는데, 이 프로그램이 쓰는 건 캘린더 v3 하나뿐이라
# 그것만 넣는다. 한 파일 exe 는 실행할 때마다 내용물을 임시 폴더에 풀기 때문에, 빼면 시작이 빨라지고 디스크도 덜 쓴다.
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

datas = copy_metadata("google_api_python_client")
datas += collect_data_files("googleapiclient.discovery_cache", includes=["**/calendar.v3.json"])
