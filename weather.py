# -*- coding: utf-8 -*-
"""날씨: Open-Meteo (무료, 키 없음) 로 실제 기상 데이터를 가져와 AI에게 넘김

빠르게 답하기 위한 장치:
- 연결 3초 / 응답 4초까지만 기다림, 연결은 하나를 계속 재사용
- 자주 묻는 곳(국내 시·군, 동네, 해외 도시)의 좌표는 표로 들고 있어서 지명 검색을 건너뜀.
  그 밖의 이름은 한 번 찾으면(못 찾은 것도) 프로그램이 켜져 있는 동안 기억
- 예보는 지역별로 그 시(時) 동안 기억. 바로 전 시간에 받아둔 게 있으면 그걸 바로 돌려주고 뒤에서 새로 받음
  (자정을 넘기면 '오늘·내일' 이 하루씩 밀리므로 전날 것은 쓰지 않음)
- prefetch(지역): 미리 받아두기 (바로 돌아옴). 시작할 때·대화창을 열 때 불러두면 첫 질문도 기다림이 없음

엉뚱한 곳 날씨를 내놓지 않기 위한 장치:
- 나라 안의 시·군은 모두 표에 있음 (검색 서버는 군 이름을 잘 몰라서 '청도'에 다른 도의 작은 마을을 내놓음)
- 표에 없는 한글 이름은 먼저 한국 안에서 찾음 (검색 서버는 '판교'에 북한 마을을, 'Anyang'에 중국 도시를 먼저 내놓음)
- 사람이 거의 안 사는 같은 이름 마을보다 큰 도시를 고르고, 믿을 만한 곳이 없으면 '못 찾음'으로 답함
- 시 이름 뒤에 온 구·동('부산 강서구', '창원 성산구')은 그 시에 있는 곳으로만 알아들음. 모르는 구·동이면 그 시의 날씨로 답함
  (같은 이름의 구가 다른 시에도 있고, 검색 서버는 그중 하나만 알고 있음)
- 사용자가 친 이름과 다른 곳(동네가 속한 시, 검색으로 찾은 곳)을 썼으면 첫 줄에 적음: "판교(경기도 성남시) 현재: ..."

질문이 물었을 때만 덧붙이는 것 (context_for): 오늘·내일 3시간 간격 예보(같은 예보 응답에서 뽑음),
미세먼지·자외선(공기질 요청 한 번 더. 실패해도 기본 예보는 그대로 나감. 지금 값인지 내일 예상인지 꼭 적음)
"""
import datetime as dt
import re
import threading
import time

CODES = {0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개(서리)",
         51: "이슬비", 53: "이슬비", 55: "이슬비", 56: "어는 이슬비", 57: "어는 이슬비",
         61: "약한 비", 63: "비", 65: "강한 비", 66: "어는 비", 67: "어는 비",
         71: "약한 눈", 73: "눈", 75: "강한 눈", 77: "싸락눈", 80: "소나기", 81: "소나기", 82: "강한 소나기",
         85: "소낙눈", 86: "강한 소낙눈", 95: "뇌우", 96: "뇌우(우박)", 99: "뇌우(우박)"}
WD = "월화수목금토일"


def _table(rows):
    """'이름 위도 경도 [어디인지]' 를 쉼표로 이은 글 → {이름: (위도, 경도, 어디인지)}"""
    out = {}
    for row in rows.split(","):
        name, lat, lon, *where = row.split()
        out[name.replace("_", " ")] = (float(lat), float(lon), " ".join(where))     # 이름 속 빈칸은 _ 로 적어 둠
    return out


# 문장 어디에 있어도 지역으로 알아보는 주요 도시 (시청 근처 좌표). 지명 검색이 한글에 약해서 직접 들고 있음
KR_CITIES = _table("""
서울 37.57 126.98, 부산 35.18 129.08, 인천 37.46 126.71, 대구 35.87 128.60, 대전 36.35 127.38, 광주 35.16 126.85,
울산 35.54 129.31, 세종 36.48 127.29, 수원 37.26 127.03, 성남 37.42 127.13, 고양 37.66 126.83, 용인 37.24 127.18,
창원 35.23 128.68, 청주 36.64 127.49, 전주 35.82 127.15, 천안 36.82 127.11, 제주 33.50 126.53, 포항 36.02 129.34,
김해 35.23 128.89, 강릉 37.75 128.88, 춘천 37.88 127.73, 여수 34.76 127.66, 경주 35.86 129.22, 안양 37.39 126.95,
부천 37.50 126.77, 평택 36.99 127.11, 원주 37.34 127.92, 목포 34.81 126.39, 진주 35.18 128.11, 구미 36.12 128.34,
속초 38.21 128.59, 안산 37.32 126.83, 화성 37.20 126.83, 남양주 37.64 127.22, 김포 37.62 126.72, 파주 37.76 126.78,
의정부 37.74 127.03, 순천 34.95 127.49, 거제 34.88 128.62, 양산 35.34 129.04, 군산 35.97 126.74, 익산 35.95 126.96,
동해 37.52 129.11, 통영 34.85 128.43, 서귀포 33.25 126.56""")
# 그 밖에 좌표를 아는 곳: '○○ 날씨'처럼 지역 자리에 쓰였을 때만 씀 (오산·양주·공주·동작처럼 다른 뜻으로도 쓰는 말이 많아서).
# 나라 안의 시·군은 모두 넣어 둠: 검색 서버는 군 이름을 잘 모름 ('청도'에 경북 청도군이 아니라 홍천의 작은 마을을 내놓음).
# 동네·구 이름과 같은 이름이 여럿인 곳은 어디에 있는지를 같이 적어 두고 날씨 글 첫 줄에 보여줌.
# 앞에 도 이름을 붙인 줄('강원 고성')은 '강원도 고성 날씨'처럼 도를 같이 말했을 때 쓰는 것
PLACES = _table("""
시흥 37.38 126.80, 광명 37.48 126.86, 군포 37.36 126.94, 하남 37.54 127.21, 오산 37.15 127.08, 이천 37.27 127.44,
안성 37.01 127.28, 구리 37.59 127.13, 의왕 37.34 126.97, 양주 37.79 127.05, 포천 37.89 127.20, 여주 37.30 127.64,
동두천 37.90 127.06, 과천 37.43 126.99, 아산 36.79 127.00, 서산 36.78 126.45, 당진 36.89 126.65, 논산 36.19 127.10,
공주 36.45 127.12, 보령 36.33 126.61, 충주 36.99 127.93, 제천 37.13 128.19, 안동 36.57 128.73, 경산 35.83 128.74,
김천 36.14 128.11, 영주 36.81 128.62, 상주 36.41 128.16, 문경 36.59 128.19, 영천 35.97 128.94, 밀양 35.50 128.75,
사천 35.00 128.06, 광양 34.94 127.70, 나주 35.02 126.71, 정읍 35.57 126.86, 남원 35.42 127.39, 김제 35.80 126.88,
삼척 37.45 129.17, 태백 37.16 128.99, 평창 37.37 128.39, 정선 37.38 128.66, 홍천 37.70 127.89, 양평 37.49 127.49,
가평 37.83 127.51, 강화 37.75 126.49, 태안 36.75 126.30, 부여 36.28 126.91, 담양 35.32 126.99, 남해 34.84 127.89,
양양 38.08 128.62, 인제 38.07 128.17, 철원 38.15 127.31, 단양 36.98 128.37, 무주 36.01 127.66, 보성 34.77 127.08,
완도 34.31 126.76, 진도 34.49 126.26, 해남 34.57 126.60, 거창 35.69 127.91, 합천 35.57 128.17, 하동 35.07 127.75,
울진 36.99 129.40, 영덕 36.42 129.37, 울릉도 37.48 130.91, 울릉 37.48 130.91, 독도 37.24 131.87,
연천 38.10 127.07, 횡성 37.49 127.98, 영월 37.18 128.46, 화천 38.11 127.71, 양구 38.11 127.99, 보은 36.49 127.73,
옥천 36.31 127.57, 증평 36.79 127.58, 진천 36.86 127.44, 괴산 36.82 127.79, 음성 36.94 127.69, 계룡 36.27 127.25,
금산 36.11 127.49, 서천 36.08 126.69, 청양 36.46 126.80, 홍성 36.60 126.66, 예산 36.68 126.85, 완주 35.90 127.16,
진안 35.79 127.42, 장수 35.65 127.52, 임실 35.62 127.29, 순창 35.37 127.14, 고창 35.44 126.70, 부안 35.73 126.73,
곡성 35.28 127.29, 구례 35.20 127.46, 고흥 34.61 127.28, 화순 35.06 126.99, 장흥 34.68 126.91, 강진 34.64 126.77,
영암 34.80 126.70, 무안 34.99 126.48, 함평 35.07 126.52, 영광 35.28 126.51, 장성 35.30 126.78, 신안 34.83 126.35,
의성 36.35 128.70, 청송 36.44 129.06, 영양 36.67 129.11, 청도 35.65 128.73, 고령 35.73 128.26, 성주 35.92 128.28,
칠곡 36.00 128.40, 예천 36.66 128.45, 봉화 36.89 128.73, 군위 36.24 128.57, 의령 35.32 128.26, 함안 35.27 128.41,
창녕 35.54 128.49, 산청 35.42 127.87, 함양 35.52 127.73, 달성 35.77 128.43 대구 달성군, 울주 35.52 129.24 울산 울주군,
영동 36.17 127.78 충북 영동군, 고성 34.97 128.32 경남 고성군, 강원_고성 38.38 128.47 강원 고성군,
광주시 37.43 127.26 경기도 광주시, 경기_광주 37.43 127.26 경기도 광주시,
판교 37.39 127.11 경기도 성남시, 분당 37.38 127.12 경기도 성남시 분당구,
일산 37.66 126.77 경기도 고양시, 광교 37.29 127.05 경기도 수원시, 동탄 37.20 127.07 경기도 화성시,
수지 37.32 127.10 경기도 용인시 수지구, 기흥 37.28 127.11 경기도 용인시 기흥구, 위례 37.48 127.14 서울 송파·경기도 성남·하남,
송도 37.39 126.65 인천 연수구, 청라 37.53 126.64 인천 서구, 영종도 37.49 126.53 인천 중구,
강남 37.50 127.03 서울 강남구, 서초 37.48 127.03 서울 서초구, 송파 37.51 127.11 서울 송파구,
잠실 37.51 127.10 서울 송파구, 강동 37.53 127.12 서울 강동구, 강서 37.55 126.85 서울 강서구,
마포 37.57 126.90 서울 마포구, 홍대 37.56 126.92 서울 마포구, 상암 37.58 126.89 서울 마포구,
신촌 37.56 126.94 서울 서대문구, 여의도 37.52 126.92 서울 영등포구, 영등포 37.53 126.90 서울 영등포구,
구로 37.50 126.89 서울 구로구, 가산 37.48 126.88 서울 금천구, 관악 37.48 126.95 서울 관악구,
동작 37.51 126.94 서울 동작구, 용산 37.53 126.98 서울 용산구, 이태원 37.53 126.99 서울 용산구,
종로 37.57 126.98 서울 종로구, 광화문 37.57 126.98 서울 종로구, 명동 37.56 126.99 서울 중구,
성수 37.54 127.06 서울 성동구, 건대 37.54 127.07 서울 광진구, 노원 37.65 127.06 서울 노원구,
도봉 37.67 127.05 서울 도봉구, 은평 37.60 126.93 서울 은평구, 성북 37.59 127.02 서울 성북구,
동대문 37.57 127.04 서울 동대문구, 중랑 37.61 127.09 서울 중랑구, 목동 37.53 126.87 서울 양천구,
양천 37.52 126.87 서울 양천구, 마곡 37.56 126.83 서울 강서구,
해운대 35.16 129.16 부산 해운대구, 광안리 35.15 129.12 부산 수영구, 서면 35.16 129.06 부산 부산진구,
기장 35.24 129.22 부산 기장군, 수성 35.86 128.63 대구 수성구, 유성 36.36 127.36 대전 유성구,
둔산 36.35 127.38 대전 서구, 마산 35.21 128.58 경남 창원시, 진해 35.13 128.71 경남 창원시 진해구,
애월 33.46 126.33 제주시 애월읍, 성산 33.44 126.92 제주 서귀포시 성산읍, 중문 33.25 126.41 제주 서귀포시,
한라산 33.36 126.53 제주, 설악산 38.12 128.47 강원 속초·양양, 지리산 35.34 127.73 경남·전남·전북, 한강 37.52 126.96 서울,
도쿄 35.68 139.69, 오사카 34.69 135.50, 교토 35.01 135.77, 후쿠오카 33.59 130.40, 삿포로 43.06 141.35,
오키나와 26.21 127.68 일본 나하, 베이징 39.90 116.41, 상하이 31.23 121.47, 홍콩 22.32 114.17, 타이베이 25.03 121.57,
대만 25.03 121.57 타이베이, 방콕 13.76 100.50, 다낭 16.05 108.21, 하노이 21.03 105.85, 호치민 10.82 106.63,
나트랑 12.24 109.19, 싱가포르 1.35 103.82, 세부 10.32 123.89 필리핀, 보라카이 11.97 121.92 필리핀,
발리 -8.65 115.22 인도네시아 덴파사르, 괌 13.44 144.79, 사이판 15.18 145.75, 하와이 21.31 -157.86 호놀룰루,
뉴욕 40.71 -74.01, 로스앤젤레스 34.05 -118.24, la 34.05 -118.24 로스앤젤레스, 샌프란시스코 37.77 -122.42,
시애틀 47.61 -122.33, 밴쿠버 49.28 -123.12, 토론토 43.65 -79.38, 런던 51.51 -0.13, 파리 48.86 2.35,
로마 41.90 12.50, 바르셀로나 41.39 2.17, 베를린 52.52 13.40, 프라하 50.08 14.44, 시드니 -33.87 151.21,
두바이 25.20 55.27""")
PLACES.update(KR_CITIES)
# 문장 속에서도 찾는 이름: 주요 도시 + 다른 뜻으로는 안 쓰는 동네 몇 곳 ("판교 비 와?")
_SCAN = set(KR_CITIES) | {"판교", "일산", "강남", "해운대", "송도", "동탄", "광교", "잠실", "여의도", "홍대"}

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
TIMEOUT = (3, 4)            # (연결, 응답) 초
FAIL_QUIET = 15             # 네트워크 실패 뒤 이 시간(초) 동안은 같은 지역을 다시 시도하지 않고 바로 실패로 답함

_lock = threading.Lock()    # 아래 사전들을 고칠 때만 잠깐 잡음 (네트워크를 기다리는 동안엔 잡지 않음)
_session = None             # requests.Session 하나를 계속 씀 (연결 재사용 → 두 번째 요청부터 빠름)
_geo = {}                   # 지역 이름 → 검색 결과 dict 또는 None(못 찾음)
_cache = {}                 # 지역 이름 → (시각 키 "YYYYmmddHH", 날씨 글) / ("air", 지역) → (시각 키, 미세먼지·자외선 글)
_hourly = {}                # 지역 이름 → (그 날씨 글, {"오늘": 시간대별 줄, "내일": 줄})
_city_locks = {}            # 기억 키 → 그것을 받는 동안 잡는 잠금 (같은 요청이 겹치면 한 번만 받게)
_fetching = set()           # 백그라운드에서 받는 중인 키
_failed = {}                # 기억 키 → (실패한 때, 이유)

_SUFFIX = re.compile(r"(특별시|광역시|특별자치시|특별자치도|시|군|구|도)$")
_UNIT = re.compile(r"(특별시|광역시|특별자치시|특별자치도|시|군|구|도|읍|면|동)$")     # 표에서 찾을 때 떼어 보는 말
# 지역 이름 바로 앞에 적는 도 이름 → 표에 쓰는 줄임말 ('강원도 고성' → '강원 고성'). 제주는 그 자체가 표에 있는 곳이라 뺌
_PROV = {long: short for short, names in (
    ("경기", "경기도"), ("강원", "강원도 강원특별자치도"), ("충북", "충청북도"), ("충남", "충청남도"),
    ("전북", "전라북도 전북특별자치도"), ("전남", "전라남도"), ("경북", "경상북도"), ("경남", "경상남도"))
    for long in [short] + names.split()}
_CITY_SUFFIX = re.compile(r"(특별시|광역시|특별자치시|특별자치도|시|군)$")    # 문장 속 도시 찾기용 ('도' 는 조사일 수 있어 뺌)
_HANGUL = re.compile("[가-힣]")
# '비/눈' 이 오는지 묻는 말. '비/눈' 은 낱말의 첫 글자일 때만 (준비 오늘·소비와·대비 올바른 같은 말에 안 걸리게).
# 다만 때·곳을 가리키는 말에 붙여 쓴 것은 받아줌 (내일비와? · 밖에눈와?)
_RAIN = (r"(?:(?<![가-힣])|(?<=오늘|내일|모레|지금|밖에|요즘|아침|저녁|새벽|오전|오후|주말|밤에|낮에|여기|거기))"
         r"(?:비|눈)(?:가|이|은|는|도)?\s*(?:(?:많이|안|또|계속|아직|언제|좀|곧|엄청|진짜|내일|지금)\s*){0,2}"
         r"(?:와(?![이인])|왔|올(?!리|라(?!나)|려(?![나고면는]))|온(?:다|대)"
         r"|오(?![른래랫빠리류타픈염직목케피답해이디])|내[려렸리릴린])")
# 날씨 질문인지 보는 식. 말끝(오죠·오잖아·춥냐·춥대·덥죠 ...)은 끝이 없어서 '되는 말끝'을 꼽지 않고
# '날씨가 아닌 말'만 골라서 뺌 (비올라·비와이·눈 오른쪽·눈 오래·덥석·덥수룩·덥히다 ...)
_WANT = re.compile(
    r"날씨|기온|우산|미세먼지|초미세|황사|공기\s?질|대기\s?질|자외선|습도|일기예보|강수|장마|태풍|폭염|한파|" + _RAIN
    + r"|더워|더운|더울|더웠|추워|추운|추울|추웠|쌀쌀|춥|덥(?![석썩수히혀])")
# 덧붙일 것을 고르는 식: 하루 중 언제인지·비가 오는지를 물으면 시간대별 예보, 공기·햇빛을 물으면 미세먼지·자외선
_ASK_HOURLY = re.compile(r"오전|오후|아침|점심|저녁|새벽|밤|한낮|낮에|이따|나중에|퇴근|출근|몇\s*시|\d\s*시|시간대|언제|우산|소나기|강수|" + _RAIN)
_ASK_PM = re.compile(r"미세\s*먼지|초미세|황사|공기\s?질|대기\s?질|마스크")
_ASK_UV = re.compile(r"자외선|선크림|썬크림")
_FAR = re.compile(r"모레|글피|주말|이번\s*주|다음\s*주")        # 오늘·내일이 아닌 날을 물음 → 시간대별 예보는 붙이지 않음
_NOW = re.compile(r"오늘|지금|이따|현재")                      # 오늘 일을 묻는 말 ('내일'과 같이 나오면 두 날 다 답해야 함)
# '날씨' 바로 앞 낱말 (사이에 오늘·내일 같은 말이 하나 끼어도 됨). 한글 낱말 하나, 또는 영문 이름(길이 제한 없이, 세 낱말까지:
# New York·San Francisco). 낱말 중간부터 잡지 않음 (예전엔 Springfield 가 pringfield 로, New York 이 York 으로 잘렸음)
_BEFORE = re.compile(r"(?<![가-힣A-Za-z])([가-힣]{2,10}|[A-Za-z][A-Za-z.'-]*(?: [A-Za-z][A-Za-z.'-]*){0,2}[가-힣]{0,4})"
                     r"\s*(?:의\s*)?(?:오늘|내일|모레|이번\s*주)?\s*날씨")
_PREV = re.compile(r"([가-힣]{2,10})\s+$")                    # 그 낱말 바로 앞의 한글 낱말 ('부산 강서구'의 부산)
_INSIDE = re.compile(r"[가-힣](구|읍|면|동|리|로|길)$")          # 시·군 안의 곳을 가리키는 이름 (영통구·역삼동·월정리·테헤란로)
_PARTICLE = re.compile(r"(에서는|에서도|에서|에는|에도|은|는|이|가|에|엔|의|만|도)$")
_SAFE_PARTICLE = re.compile(r"(에서는|에서도|에서|에는|에도|은|는|에|엔|의|도)$")    # '이/가' 는 뺌 (고양이 ≠ 고양)
_TAIL = re.compile(r"(같은|같이|같|처럼|쯤|까지|부터|동안|따라)$")      # 조사는 아니지만 낱말 뒤에 붙는 말 (오늘같은·내일쯤)
# 이 말로 시작하는 낱말은 때를 가리키는 말로 봄 (오늘따라·요즘들어). '모레' 는 뺌 (모레아 같은 지명)
_TIME_HEAD = re.compile(r"(오늘|내일|어제|지금|요즘|요새|이번|다음|주말|아침|저녁|새벽|오전|오후|현재|최근)")
_CLOCK = re.compile(r"(?:[한두세네]|다섯|여섯|일곱|여덟|아홉|열|열한|열두)?시(?:쯤|경|반|에|엔)*")    # 세시쯤·시쯤 (3시쯤 날씨)
# 지역 이름이 아닌 말: 때·장소를 가리키는 말, 꾸미는 말
_STOP = set("""
오늘 내일 모레 글피 내일모레 어제 지금 현재 요즘 요새 최근 방금 아까 이따 나중 오전 오후 아침 점심 낮 저녁 밤 새벽
주말 평일 이번 다음 이번주 다음주 이번달 다음달 금주 올해 내년 하루 종일 일주일 주간 실시간
월요일 화요일 수요일 목요일 금요일 토요일 일요일 봄 여름 가을 겨울 연휴 휴가 휴일 명절 설날 추석 출근길 퇴근길
크리스마스 성탄절 새해 연말 연초 어린이날 생일 결혼식 졸업식 운동회 체육대회 축제
바깥 밖 여기 거기 저기 여긴 거긴 저긴 이곳 그곳 이쪽 그쪽 우리 동네 우리동네 근처 주변 회사 학교 집앞 전국 지역 국내 해외 한국
중구 동구 서구 남구 북구
좋은 나쁜 추운 더운 흐린 맑은 따뜻한 쌀쌀한 선선한 화창한 궂은 이런 그런 저런 어떤 무슨 같은 비오는 눈오는 오는
시간 시간대 무렵
진짜 정말 너무 혹시 그럼 근데 그런데 그리고 그래서 일단 약간 완전 역시 아직 벌써 계속 갑자기 원래 보통 뭐가 뭔가
이제 이젠 드디어
등산 캠핑 빨래 골프 낚시 소풍 여행 운동 산책 나들이 드라이브 야외 세차 러닝 자전거 데이트 출근 퇴근 외출
축구 야구 농구 테니스 스키 피크닉 이사
""".split())     # '중구·서구 ...' 는 여러 시에 있어 이름만으로는 알 수 없음: 앞에 적힌 시(없으면 기본 지역)의 날씨로 답함
_KEEP = {"하와이", "두바이", "상하이", "하노이", "타이베이", "뭄바이", "치앙마이", "브루나이"}     # 조사처럼 끝나는 지명
_AMBIG = {"양산", "화성", "진주", "구미", "세종"}       # 다른 뜻으로도 흔한 이름: '○○ 날씨' 꼴일 때만 지역으로 봄


# ------------------------------------------------------------------ 질문 읽기
def wants_weather(text):
    return bool(_WANT.search(text or ""))


def _place(name):
    """좌표를 아는 곳이면 (위도, 경도, 어디인지), 아니면 None. '수원시·가평군·제주도·강남구·애월읍'처럼 뒤에 붙은 말은
    떼고도 찾아보되, 표의 그곳이 정말 그런 곳일 때만 받음: '성산구'(창원)를 표의 성산(서귀포시 성산읍)으로,
    '판교동'을 아무 판교로 알아듣지 않게. 어디인지 적힌 곳(동네·구)은 그 글이 친 이름으로 끝나야 하고,
    시·군은 시·군·도·읍(군청이 있는 읍)을 붙인 것만 받음"""
    name = " ".join((name or "").split())
    hit = PLACES.get(name) or PLACES.get(name.lower())
    if hit:
        return hit
    hit = PLACES.get(_UNIT.sub("", name))
    if hit and (hit[2].endswith(name) if hit[2] else name[-1] in "시군도읍"):
        return hit
    return None


def _within(c, prev):
    """지역 이름 c 바로 앞에 더 큰 지역 prev 가 적혀 있을 때 어느 곳을 쓸지 정함.
    '강원도 고성'·'경기 광주' → 표의 '강원 고성'·'경기 광주' / '부산 해운대구'·'성남 판교' → 그대로 (거기 있는 곳이 맞음)
    '부산 강서구'(표의 강서구는 서울)·'창원 성산구'·'서울 역삼동'(표에 없는 구·동·읍·면·리·길) → 부산·창원·서울:
    검색이 다른 시의 같은 이름을 내놓기 쉬워서, 틀린 곳을 찾느니 그 시의 날씨로 답함.
    그 밖의 모르는 이름('대만 타이중', '도쿄 요코하마')은 따로 있는 곳일 수 있으니 그대로 찾아봄"""
    for p in dict.fromkeys((prev, _SAFE_PARTICLE.sub("", prev))):
        big = _PROV.get(p) or (p if p in PLACES else _UNIT.sub("", p) if _place(p) else "")
        if not big:
            continue
        key = f"{big} {_UNIT.sub('', c)}"
        if key in PLACES:
            return key
        hit = _place(c)
        if p in _PROV or (hit and (not hit[2] or big in hit[2])) or not (hit or _INSIDE.search(c)):
            return c                        # (도 이름만으로는 대신할 좌표가 없으니 그대로 찾아봄)
        return p
    return c


def _split(word, depth=3):
    """낱말이 '지역이 아닌 말'(_STOP)과 아는 도시 이름만으로 이뤄졌으면 그 조각들, 아니면 None.
    오늘밤 → [오늘, 밤] / 이번주말 → [이번, 주말] / 부산여행 → [부산, 여행] / 화성탐사 → None"""
    if word in _STOP or word in _SCAN:
        return [word]
    if depth > 1:
        for i in range(1, len(word)):
            head = word[:i]
            if head in _STOP or head in _SCAN:
                rest = _split(word[i:], depth - 1)
                if rest:
                    return [head] + rest
    return None


def _clean(raw):
    """'날씨' 앞 낱말에서 조사를 떼고 지역 이름 후보를 돌려줌 (가능성 높은 순, 아니면 빈 목록)"""
    if (_place(raw) and raw not in _STOP) or raw in _KEEP:
        return [raw]
    if _CLOCK.fullmatch(raw):
        return []                                   # 시각을 가리키는 말
    tail = _TAIL.sub("", raw)                       # 오늘같은 → 오늘, 내일쯤 → 내일
    cut = _PARTICLE.sub("", raw)                    # 부산은 → 부산, 오늘밤엔 → 오늘밤
    cut_tail = _TAIL.sub("", cut)                   # 오늘같이 → 오늘같 → 오늘
    for w in dict.fromkeys((raw, tail, cut, cut_tail)):
        if not w:
            continue
        if w.endswith("때"):
            return []                               # 퇴근할때·점심때
        parts = _split(w)
        if parts is not None:                       # 오늘·내일은·주말에·밖에·오늘밤·이번주말 → 지역 아님 / 부산여행 → 부산
            return [p for p in parts if p in _SCAN][:1]
    if _TIME_HEAD.match(raw):
        return []                                   # 오늘따라·요즘들어 ...
    if tail != raw and len(tail) >= 2:
        return [tail]                               # 도쿄처럼 → 도쿄
    if cut_tail != cut and len(cut_tail) >= 2:
        return [cut_tail]
    if cut == raw:
        return [raw]
    if len(cut) < 2:                                # 괌은 → 괌 / 인도·대만·독도 는 이름 / 좋은·뭐가 는 지역이 아님
        return [cut] if _place(cut) else [raw] if raw[-1] in "도만" else []
    # 부산은 → 부산. '이/도' 로 끝나는 낱말은 그 자체가 지명일 수 있어(보라카이·울릉도) 못 찾으면 원래 낱말로도 찾아봄
    return [cut, raw] if raw[-1] in "이도" else [cut]


def _candidates(text):
    """질문 속 지역 이름 후보 (가능성 높은 순). ① '날씨' 바로 앞 낱말 (그 앞에 시·도 이름이 있으면 그 안의 곳으로 맞춤)
    ② 문장 어디든 있는 아는 도시 이름"""
    text = text or ""
    out = []
    m = _BEFORE.search(text)
    if m:
        out += _clean(m.group(1))
        prev = _PREV.search(text[:m.start(1)])
        if out and prev:                            # 부산 강서구 날씨 → 부산 / 강원도 고성 날씨 → 강원 고성
            out[0] = _within(out[0], prev.group(1))
    toks = re.findall(r"[가-힣]{2,}", text)
    for i, w in enumerate(toks):
        for _ in range(3):                          # 낱말 그대로 → 조사를 하나씩 떼어 가며 (제주도에 → 제주도 → 제주)
            if w in out:
                break
            if w not in _AMBIG and (w in _SCAN or _CITY_SUFFIX.sub("", w) in _SCAN):
                key = f"{_PROV.get(toks[i - 1], '') if i else ''} {_CITY_SUFFIX.sub('', w)}"   # 경기 광주 비 와?
                w = key if key in PLACES else w
                if w not in out:
                    out.append(w)
                break
            w = _SAFE_PARTICLE.sub("", w)
    return out[:3]


def pick_city(text, default):
    """질문에서 지역 이름을 뽑음 (네트워크 안 씀). 없으면 기본 지역"""
    c = _candidates(text)
    return c[0] if c else default


# ------------------------------------------------------------------ 네트워크
def _get(url, params):
    """GET → JSON. 연결을 재사용하고, 끊긴 연결에 걸렸으면 한 번만 다시 시도"""
    global _session
    import requests
    with _lock:
        if _session is None:
            _session = requests.Session()
        s = _session
    for last in (False, True):
        try:
            r = s.get(url, params=params, timeout=TIMEOUT)
            break
        except requests.exceptions.Timeout:
            raise
        except requests.exceptions.ConnectionError:
            if last:
                raise
    data = r.json()
    if r.status_code >= 400 or (isinstance(data, dict) and data.get("error")):
        reason = data.get("reason") if isinstance(data, dict) else ""
        raise RuntimeError(reason or f"날씨 서버 응답 {r.status_code}")
    return data


def _why(e):
    """실패 이유를 짧은 말로"""
    name = type(e).__name__
    if "Timeout" in name:
        return "날씨 서버 응답이 늦음"
    if "ConnectionError" in name or "SSLError" in name:
        return "인터넷 연결 안 됨"
    return str(e)[:60] or name


def _search(name, korea=False):
    """지명 검색 한 번 → 좌표가 있는 결과 목록 (korea: 한국 안에서만)"""
    p = {"name": name, "count": 10, "language": "ko"}
    if korea:
        p["countryCode"] = "KR"
    res = _get(GEO_URL, p).get("results") or []
    return [r for r in res if isinstance(r, dict) and r.get("latitude") is not None and r.get("longitude") is not None
            and (not korea or r.get("country_code") == "KR")]


def _pop(r):
    return r.get("population") or 0


def _kind(r, *codes):
    """검색 결과의 종류가 codes 중 하나로 시작하는지 (PPLC 수도, PPLA 도청 소재지, ADM 행정구역, PCL 나라, ISL 섬)"""
    return str(r.get("feature_code") or "").startswith(codes)


def _where(r, typed):
    """찾은 곳이 어디인지 한마디로 (나라·도·시군, 다른 이름으로 찾았으면 그 이름까지). 사용자가 친 이름과 같은 말은 뺌"""
    parts, same = [], _SUFFIX.sub("", typed)
    for v in ("" if r.get("country_code") == "KR" else r.get("country"), r.get("admin1"), r.get("admin2"), r.get("name")):
        v = " ".join(str(v or "").split())
        if v and v not in parts and v != typed and _SUFFIX.sub("", v) != same:
            parts.append(v)
    return " ".join(parts)[:40]


def geocode(city):
    """지역 이름 → {"latitude", "longitude", "label"(친 이름과 다른 곳이면 어디인지), ...}, 못 찾으면 None.
    표에 있는 곳은 네트워크 없이 바로. 그 밖에는 검색 결과를(못 찾은 것도) 켜져 있는 동안 기억.
    네트워크 문제는 예외로 올라가고 기억하지 않음.
    고르는 순서: 한글 이름이면 ① 한국 안의 시·군·읍 ② 해외의 나라·수도, 친 이름 그대로인 큰 도시 ③ 한국 안의 작은 마을·산·섬
    ④ 해외의 웬만한 도시·섬. 어디에도 안 들면 못 찾은 것으로 침 (사람 없는 같은 이름 마을의 날씨를 내놓지 않으려고).
    한국에 그 이름이 있는데 이름이 다른 해외 도시가 같이 나온 경우(한자 발음이 같은 중국 도시 등)는 한국 것을 고름:
    검색 서버는 한국의 읍·면을 인구 없이 내놓는 일이 많아 ① 에 못 드는 수가 있음"""
    city = " ".join((city or "").split())
    known = _place(city)
    if known:
        return {"name": city, "latitude": known[0], "longitude": known[1], "label": known[2]}
    with _lock:
        if city in _geo:
            return _geo[city]
    # '○○구' 는 구를 떼고 찾지 않음: 뗀 이름(성산·강서 ...)으로는 다른 지방의 같은 이름 마을이 나옴
    names = [q for q in dict.fromkeys((city, city if city.endswith("구") else _SUFFIX.sub("", city))) if len(q) >= 2]
    hangul = bool(_HANGUL.search(city))
    found, kr, world = None, [], []
    for korea in ((True, False) if hangul else (False,)):       # 한글 이름: 한국 안에서 먼저, 없으면 전 세계에서
        res = []
        for q in names:
            res = _search(q, korea)
            if res:
                break
        if hangul:
            kr = kr or [r for r in res if r.get("country_code") == "KR"]
            towns = [r for r in kr if _pop(r) >= 10_000 or _kind(r, "PPLA", "PPLC", "ADM")]
            if towns:
                found = max(towns, key=_pop)
                break
        world = [r for r in res if not (hangul and r.get("country_code") == "KR")]
    if found is None:
        famous = [r for r in world if (_pop(r) >= 100_000 or _kind(r, "PCL", "PPLC"))
                  and (not kr or _kind(r, "PCL", "PPLC") or r.get("name") in names)]
        fair = [r for r in world if _pop(r) >= 10_000 or _kind(r, "PCL", "PPLC", "PPLA", "ADM1", "ISL")]
        if famous:
            found = max(famous, key=_pop)
        elif kr:
            found = sorted(kr, key=lambda r: not _kind(r, "PPL", "ADM"))[0]      # 마을이 산·강보다 먼저
        elif fair:
            found = max(fair, key=_pop)
    if found is not None:
        found = dict(found, label=_where(found, city))
    with _lock:
        if len(_geo) > 300:
            _geo.clear()
        _geo[city] = found
    return found


def _hour(back=0):
    return (dt.datetime.now() - dt.timedelta(hours=back)).strftime("%Y%m%d%H")


def _n(v):
    """숫자를 정수 글로 (없으면 ?, -0 은 0)"""
    if v is None:
        return "?"
    s = f"{v:.0f}"
    return "0" if s == "-0" else s


def _hours(f):
    """예보 응답의 시간별 자료 → {"오늘": 지금부터 3시간 간격 한 줄, "내일": 내일 6~21시 한 줄} (자료가 없으면 빈 dict).
    시각은 그 지역 시각. 오늘 남은 칸이 적으면 자정 너머까지 네 칸을 채우고, 밤늦게(남은 칸이 하나 이하)는
    '오후에 비 와?'가 내일 얘기일 테니 앞으로 24시간(여덟 칸)을 줌"""
    h, now = f.get("hourly") or {}, str((f.get("current") or {}).get("time") or "")
    times = [str(t) for t in h.get("time") or []]
    if len(now) < 13 or not times:
        return {}
    today = now[:10]
    tomorrow = (dt.date.fromisoformat(today) + dt.timedelta(days=1)).isoformat()

    def cell(i):
        val = [(h.get(k) or [None] * (i + 1))[i] for k in ("weather_code", "temperature_2m", "precipitation_probability")]
        return " ".join(x for x in (f"{int(times[i][11:13])}시", CODES.get(val[0], ""), f"{_n(val[1])}°", f"{_n(val[2] or 0)}%") if x)

    def line(title, idx, day):
        cells = []
        for i in idx:               # 날이 바뀌는 칸에만 '내일' 을 붙임
            mark, day = ("내일 " if times[i][:10] != day else ""), times[i][:10]
            cells.append(mark + cell(i))
        return f"{title} 시간대별(날씨·기온·강수확률): " + " · ".join(cells)
    out = {}
    later = [i for i, t in enumerate(times) if t[:13] > now[:13]][::3]         # 다음 정각부터 3시간 간격
    rest = [i for i in later if times[i][:10] == today][:8]
    if len(rest) >= 4:
        out["오늘"] = line("오늘", rest, today)
    elif later:
        out["오늘"] = line("앞으로" if len(rest) < 2 else "오늘", later[:4 if len(rest) >= 2 else 8], today)
    day = [i for i, t in enumerate(times) if t[:10] == tomorrow and t[11:13] in ("06", "09", "12", "15", "18", "21")]
    if day:
        out["내일"] = line("내일", day, tomorrow)
    return out


def _load(city):
    """예보를 실제로 받아옴. 반환: 날씨 글 또는 None(지역을 못 찾음). 네트워크 문제는 예외.
    같은 응답에 든 시간별 자료는 한 줄로 줄여 _hourly 에 적어 둠 (질문이 물을 때 context_for 가 꺼내 씀)"""
    r = geocode(city)
    if not r:
        return None
    f = _get(FORECAST_URL, {
        "latitude": r["latitude"], "longitude": r["longitude"], "timezone": "auto", "forecast_days": 4,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,"
                   "precipitation",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                 "precipitation_sum",
        "hourly": "weather_code,temperature_2m,precipitation_probability", "forecast_hours": 48,
    })
    c, d = f["current"], f["daily"]
    where = f"({r['label']})" if r.get("label") else ""        # 친 이름과 다른 곳을 썼으면 어디인지 밝힘
    lines = [f"{city}{where} 현재: {CODES.get(c.get('weather_code'), '')} {_n(c.get('temperature_2m'))}°C "
             f"(체감 {_n(c.get('apparent_temperature'))}°C), 습도 {_n(c.get('relative_humidity_2m'))}%, "
             f"바람 {_n(c.get('wind_speed_10m'))}km/h"]
    for i, day in enumerate(d["time"]):
        dd = dt.date.fromisoformat(day)
        tag = ["오늘", "내일", "모레"][i] if i < 3 else f"{dd.month}/{dd.day}"
        lines.append(f"{tag}({WD[dd.weekday()]}): {CODES.get(d['weather_code'][i], '')}, "
                     f"최저 {_n(d['temperature_2m_min'][i])}° / 최고 {_n(d['temperature_2m_max'][i])}°, "
                     f"강수확률 {_n(d['precipitation_probability_max'][i] or 0)}%")
    out = "\n".join(lines) + f"\n(출처: Open-Meteo, {dt.datetime.now().strftime('%H:%M')} 기준)"
    try:
        hours = _hours(f)
    except Exception:           # 시간별 자료가 이상해도 기본 예보는 그대로 씀
        hours = {}
    with _lock:
        if len(_hourly) > 100:
            _hourly.clear()
        _hourly[city] = (out, hours)
    return out


def _grade(v, cuts, words=("좋음", "보통", "나쁨", "매우 나쁨")):
    """수치의 등급 말 (cuts: 등급이 올라가는 경계값들)"""
    return words[sum(round(v) > c for c in cuts)]


def _load_air(city):
    """공기질 요청 한 번 → {"pm": 지금 미세먼지, "uv": 지금·오늘 자외선, "pm1": 내일 미세먼지 예상, "uv1": 내일 자외선}
    (값이 없는 것은 빈 글). 등급은 우리나라 기준. 내일 미세먼지는 시간별 예측값의 하루 평균 (예보 등급이 하루 평균 기준이라)"""
    r = geocode(city)
    if not r:
        return None
    f = _get(AIR_URL, {"latitude": r["latitude"], "longitude": r["longitude"], "timezone": "auto",
                       "current": "pm10,pm2_5,uv_index", "hourly": "pm10,pm2_5,uv_index", "forecast_days": 2})
    c, h = f.get("current") or {}, f.get("hourly") or {}
    kinds = (("미세먼지 PM10", "pm10", (30, 80, 150)), ("초미세먼지 PM2.5", "pm2_5", (15, 35, 75)))
    uv_words = ("낮음", "보통", "높음", "매우 높음", "위험")
    day = str(c.get("time") or "")[:10]

    def of(key, d):             # 그 날짜의 시간별 값들 (숫자가 아닌 칸은 뺌)
        return [v for t, v in zip(h.get("time") or [], h.get(key) or []) if isinstance(v, (int, float)) and str(t)[:10] == d]
    pm = [f"{name} {_n(c[key])}㎍/㎥({_grade(c[key], cuts)})" for name, key, cuts in kinds if c.get(key) is not None]
    uv = []
    if c.get("uv_index") is not None:
        uv.append(f"지금 {_n(c['uv_index'])}({_grade(c['uv_index'], (2, 5, 7, 10), uv_words)})")
    if of("uv_index", day):
        peak = max(of("uv_index", day))
        uv.append(f"오늘 최고 {_n(peak)}({_grade(peak, (2, 5, 7, 10), uv_words)})")
    out = {"pm": " · ".join(pm), "uv": "자외선 지수 " + ", ".join(uv) if uv else "", "pm1": "", "uv1": ""}
    try:                        # 내일 값은 덤: 날짜가 이상하거나 자료가 모자라면 빼고 지금 값만 씀
        nxt = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
        mean = [(name.split()[-1], sum(v) / len(v), cuts) for name, key, cuts in kinds for v in [of(key, nxt)] if len(v) >= 12]
        out["pm1"] = " · ".join(f"{name} {_n(v)}㎍/㎥({_grade(v, cuts)})" for name, v, cuts in mean)
        if of("uv_index", nxt):
            peak = max(of("uv_index", nxt))
            out["uv1"] = f"내일 최고 {_n(peak)}({_grade(peak, (2, 5, 7, 10), uv_words)})"
    except Exception:
        pass
    return out


def _store(key, work):
    """work() 로 받아와서 key 로 기억해 둠. 반환: 받은 것 (None 이면 지역을 못 찾은 것이라 기억하지 않음)"""
    stamp = _hour()     # 받기 시작한 때로 적어 둠: 자정에 걸쳐 받은 글이 다음 날 것으로 기억되지 않게
    bad = _failed.get(key)
    if bad and time.monotonic() - bad[0] < FAIL_QUIET:
        raise RuntimeError(bad[1])          # 방금 실패함: 또 몇 초씩 기다리지 않고 바로 알림
    try:
        out = work()
    except Exception as e:
        with _lock:
            _failed[key] = (time.monotonic(), _why(e))
        raise
    if out is None:
        return None
    with _lock:
        if len(_cache) > 100:
            _cache.clear()
        _cache[key] = (stamp, out)
        _failed.pop(key, None)
    return out


def _load_locked(key, work):
    with _lock:
        lock = _city_locks.setdefault(key, threading.Lock())
    if not lock.acquire(timeout=8):         # 다른 스레드가 같은 것을 받는 중: 끝없이 기다리지는 않음
        raise RuntimeError("날씨 서버 응답이 늦음")
    try:
        hit = _cache.get(key)               # 기다리는 사이에 다른 스레드가 받아뒀을 수 있음
        if hit and hit[0] == _hour():
            return hit[1]
        return _store(key, work)
    finally:
        lock.release()


def _refresh(key, work):
    """백그라운드에서 새로 받기 (이미 받는 중이거나 방금 실패했으면 아무것도 안 함)"""
    with _lock:
        bad = _failed.get(key)
        if key in _fetching or (bad and time.monotonic() - bad[0] < 60):
            return
        _fetching.add(key)

    def run():
        try:
            _load_locked(key, work)
        except Exception:
            pass
        finally:
            with _lock:
                _fetching.discard(key)
    threading.Thread(target=run, daemon=True, name="weather").start()


def _cached(key, work):
    """기억해 둔 것을 규칙대로 돌려줌: 이번 시간에 받은 것이면 그대로, 바로 전 시간 것이면(같은 날일 때만) 그걸
    돌려주면서 뒤에서 새로 받고, 그보다 오래됐거나 없으면 지금 받아옴"""
    hit = _cache.get(key)
    if hit:
        now = _hour()
        if hit[0] == now:
            return hit[1]
        # 글 안의 '오늘·내일' 은 받은 날 기준이라, 자정을 넘긴 뒤에는 전 시간 것을 쓰지 않고 새로 받음
        if hit[0] == _hour(1) and hit[0][:8] == now[:8]:
            _refresh(key, work)
            return hit[1]
    return _load_locked(key, work)


def prefetch(city):
    """날씨를 미리 받아둠. 바로 돌아옴 (백그라운드 스레드). 자주 불러도 됨: 이번 시간 것이 있거나 받는 중이면 아무것도 안 함"""
    city = (city or "").strip()
    if not city:
        return
    hit = _cache.get(city)
    if hit and hit[0] == _hour():
        return
    _refresh(city, lambda: _load(city))


def fetch(city):
    """지역의 현재 날씨 + 4일 예보 글. 지역을 못 찾으면 None, 네트워크 문제면 예외.
    이번 시간에 받아둔 게 있으면 그대로, 바로 전 시간 것이면(같은 날일 때만) 그걸 돌려주면서 뒤에서 새로 받음"""
    city = (city or "").strip()
    if not city:
        return None
    return _cached(city, lambda: _load(city))


def _extras(city, info, text):
    """질문이 물은 것만 날씨 글에 덧붙임 (출처 줄 앞에): 시간대별 예보, 미세먼지·자외선.
    공기질은 요청을 한 번 더 하는데, 실패하면 '가져오지 못함' 한 줄만 넣고 기본 예보는 그대로 둠"""
    add = []
    try:
        text = re.sub(r"내일\s*모레", "모레", text)       # '내일모레' 는 모레
        cut = text.find("내일")
        tomorrow, far = cut >= 0, bool(_FAR.search(text))
        hit = _hourly.get(city)
        if hit and hit[0] is info and _ASK_HOURLY.search(text):       # 지금 돌려줄 그 예보에서 뽑아 둔 줄만 씀
            # 오늘 줄: 내일을 같이 물었으면 오늘 얘기도 있을 때만 (오늘·지금·이따, 또는 '내일' 앞에서 이미 때·비를 물음:
            # "오후에 비 와? 내일은?"). "내일 오후에 비 와?" 에는 내일 줄만. 모레·주말만 물었으면 일별 예보로 충분
            today = bool(_NOW.search(text)) or (bool(_ASK_HOURLY.search(text[:cut])) if tomorrow else not far)
            add += [hit[1][d] for d in ["오늘"] * today + ["내일"] * tomorrow if hit[1].get(d)]
        pm, uv = bool(_ASK_PM.search(text)), bool(_ASK_UV.search(text))
        if pm or uv:
            try:
                air = _cached(("air", city), lambda: _load_air(city)) or {}
                # 언제 값인지 꼭 적음 (안 적으면 '내일 미세먼지'에 지금 값을 내일 것처럼 답하게 됨).
                # 내일·그 뒤를 물었으면 내일 예상값도 붙이고, 자료가 없는 날은 없다고 적음 (예측은 내일까지만 받음)
                later, parts, gap = tomorrow or far, [], "모레부터는" * far
                if pm:
                    now = "지금 " + "황사·" * ("황사" in text) + air["pm"] if air.get("pm") else "미세먼지: 자료 없음"
                    parts.append(now + (f" / 내일 예상(하루 평균) {air['pm1']}" if later and air.get("pm1") else ""))
                    gap = gap or "내일" * (later and not air.get("pm1"))
                if uv:
                    parts.append((air.get("uv") or "자외선: 자료 없음") + (f", {air['uv1']}" if later and air.get("uv1") else ""))
                    gap = gap or "내일" * (later and not air.get("uv1"))
                add.append(" · ".join(parts) + (f" ({gap} 예보 없음)" if gap else ""))
            except Exception as e:      # 모르는 값을 AI 가 지어내지 않게 못 가져왔다고 적어 줌
                add.append(f"미세먼지·자외선: 가져오지 못함 ({_why(e)})")
    except Exception:
        pass
    if not add:
        return info
    head, sep, tail = info.rpartition("\n(출처")
    return f"{head}\n" + "\n".join(add) + sep + tail if sep else info + "\n" + "\n".join(add)


def context_for(text, default_city):
    """질문이 날씨 관련이면 날씨 정보 블록, 아니면 빈 문자열.
    질문에서 뽑은 지역을 못 찾으면 기본 지역 날씨로 대신하고, 어느 지역 것인지 블록에 적음.
    시간대(오후·퇴근길)나 비·우산을 물으면 3시간 간격 예보를, 미세먼지·황사·자외선을 물으면 그 수치를 덧붙임"""
    if not wants_weather(text):
        return ""
    default_city = (default_city or "").strip() or "서울"
    missed = []
    for city in _candidates(text) + [default_city]:
        if city in missed:
            continue
        try:
            info = fetch(city)
        except Exception as e:
            return f"날씨 정보: 가져오지 못함 ({_why(e)})"
        if info:
            note = ""
            if missed and city == default_city:
                note = f"(참고: '{missed[0]}' 지역은 찾지 못해서 기본 지역인 {city} 날씨를 대신 가져옴)\n"
            return "날씨 정보 (실제 기상 데이터):\n" + note + _extras(city, info, text)
        missed.append(city)
    return f"날씨 정보: '{missed[0]}' 지역을 찾지 못함"
