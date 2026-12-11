from datetime import datetime
import json
import os
from pathlib import Path
import re
from typing import Any

APP_PATHS = {
    "data_dir": Path(__file__).resolve().parents[1] / "data",
    "templates_dir": Path(__file__).resolve().parents[1] / "templates",
    "operations_guide_filename": "operations_guide.md",
}
DATA_DIR = APP_PATHS["data_dir"]
TEMPLATES_DIR = APP_PATHS["templates_dir"]
RULES_FILE = DATA_DIR / "current_rules.json"
TOPIC_FILTER_RULES_FILE = DATA_DIR / "topic_and_filter_rules.json"

FALLBACK_RULES: dict[str, Any] = {
    "relocation_cutoff_date": "2026-10-29",
    "strike_past_dated_items": True,
    "summary_policy": {
        "prefer_latest_dated_duplicate": True,
        "hide_superseded_historical_versions": True,
        "max_topics_per_answer": 3,
        "min_topic_relevance": 0.25,
        "max_items_per_topic": 3,
        "max_sentence_chars": 320,
    },
    "completion": {
        "enabled": True,
        "current_notice": (
            "과정별 수료 요건(출석·과제·이수 기준 및 재직자 수료 가능 여부)은 공지 및 안내 문서 원문을 먼저 확인하시고, "
            "명확한 기준이 보이지 않거나 개별 적용 여부가 궁금한 경우 운영진에게 문의해 주세요."
        ),
        "issuance_notice": "수료증 발급 시기와 절차는 수료 요건 충족 확인 후 공지 또는 운영진 안내를 통해 확인이 필요합니다.",
    },
    "peer_review": {
        "native_notice": "AI 네이티브 과정 기준: 과제당 누적 2회 PASS, 동료평가 주고받기 합계 4회입니다.",
        "allinone_notice": "AI 올인원 과정 기준: 과제당 3회 PASS, 동료평가 주고받기 합계 6회입니다.",
    },
    "scholarship": {
        "common_attendance_notice": "AI 네이티브와 AI 올인원 모두 장학금 기준에 오프라인 출석 월 80시간 이상이 공통으로 적용됩니다. 동료평가 등 추가 조건은 과정별 기준을 따릅니다.",
        "active_period_notice": {
            "starts_on": "2026-12-09",
            "ends_on": "2026-12-31",
            "text": (
                "2026년 12월 한시 조정 기준: 올인원 100만 원은 출석 60시간 이상, "
                "동료평가 3회 이상(참여·받기 각 1회 필수), 필수 미션 1개 이상 완료입니다. "
                "50만 원은 출석 30시간 이상~60시간 미만, 동료평가 2회 이상, 필수 미션 1개 이상 완료입니다."
            ),
        },
    },
    "access": {
        "enabled": True,
        "current_notice": (
            "현재 기준: 매일 밤 22:30(오후 10:30) ~ 04:00(새벽 4:00) 출입 제한 운영 중 "
            "(24시간 개방 또는 과거 건물·출입문·시간대 안내는 변경·종료되었으며, 궁금한 점은 운영진에게 문의해 주세요)"
        ),
        "stale_patterns": [
            r"모든\s*출입구\s*개방",
            r"24시간\s*(출입|개방|이용)",
            r"주간\s*\(?\s*09:00\s*~\s*18:00\s*\)?",
            r"야간\s*\(?\s*18:00\s*~\s*익일\s*09:00\s*\)?",
            r"서쪽\s*유리문만\s*개방",
            r"북쪽\s*출입문\s*이용",
            r"출입시간\s*[:：]?\s*(?:08|09|10:30|18|19|20|21)[:시~]",
        ],
        "off_topic_patterns": [
            r"[A-C]동",
            r"지하\s*주차장|지하주차장",
            r"유리문|출입문|이동통로",
            r"10월\s*21일",
            r"배점|동점자|백분위|상대평가|aice|ces|글로벌\s*연수|해외\s*연수",
            r"출석\s*소명|지문\s*등록",
        ],
        "irrelevant_noise": [],
    },
    "parking": {
        "enabled": True,
        "current_notice": (
            "현재 기준: 교육장 주차 불가 "
            "(과거 주차장 이용, 지정 구역 및 태블릿 주차등록 안내는 변경·종료되었으며, 세부 사항은 운영진에게 문의해 주세요)"
        ),
        "always_stale_patterns": [
            r"[A-C]동",
            r"지하\s*주차장|지하주차장",
            r"주차장\s*이용",
            r"주차\s*등록|주차등록",
            r"태블릿",
            r"주차\s*구역",
            r"입·?출차",
            r"주차요금",
        ],
        "stale_patterns": [
            r"주차장\s*이용",
            r"주차\s*등록",
            r"주차등록",
            r"입·?출차",
            r"주차요금",
            r"지하주차장",
            r"[A-C]동\s*주차장",
            r"인포데스크.*태블릿",
            r"경비원.*태블릿",
            r"주차\s*구역",
        ],
        "irrelevant_noise": [
            r"(?:(?<!\d)\d+\s*주차(?!장|등록|요금)|주차별|주차\s*(?:토요일|일요일|월요일|화요일|수요일|목요일|금요일|멘토링|일정|과제|예약))",
        ],
    },
    "wifi": {
        "enabled": True,
        "current_notice": (
            "현재 기준: 3·4·5층 와이파이 비밀번호 동일(전화번호 형식) "
            "(층 추가·변경이나 접속 문의는 안내 문서와 운영진에게 확인해 주세요)"
        ),
        "always_stale_patterns": [
            r"AI100|AI200|ICTAI2028",
            r"비밀번호\s*[:：]\s*ICTAI2028",
        ],
        "stale_patterns": [
            r"와이파이명\s*\(SSID\)\s*[:：]\s*AI\d+",
            r"와이파이\s*및\s*교육장\s*PC\s*비밀번호",
        ],
        "irrelevant_noise": [
            r"비밀번호:\s*ID와\s*동일",
            r"하드웨어\s*및\s*비인가\s*소프트웨어",
            r"방화벽을\s*무력화",
            r"네트워크\s*차단,\s*데이터\s*삭제",
            r"도커|docker|우분투|ubuntu|공용컴|과제중|비번\s*쳐서|아이디랑\s*비번",
            r"학생\s*\(\s*참여자\s*\)|사용자\s*매뉴얼|생년월일|로그인|컴퓨터|\bpc\b|멘토링",
        ],
    },
}

SYNONYM_GROUPS: list[list[str]] = [
    ["동료평가", "동료학습", "피어리뷰", "동료", "참여", "받기", "PASS", "통과", "과제당", "미션당", "주고받기", "해주기", "횟수", "2회", "3회", "4회", "6회"],
    ["출석", "출입", "출입시간", "오프라인", "지각", "조퇴", "상주", "이전", "개방", "제한", "24시간", "들어가", "입장", "새벽", "통제", "문 닫", "문닫", "10시반", "22:30", "11시", "4시", "04:00"],
    ["주차", "주차장", "주차등록", "주차 등록", "출차", "입차", "주차요금", "대차", "자차", "차량", "대중교통", "공영주차장", "parking"],
    ["장학금", "수당", "지원금", "지급액", "차등", "환수"],
    ["와이파이", "wi-fi", "wifi", "비밀번호", "암호", "공유기", "인터넷", "네트워크", "접속", "비번"],
    ["수료", "수료기준", "수료요건", "수료증", "발급", "증명서", "수료일", "언제 나와", "언제 줘", "미달"],
    ["선발", "모집", "자격", "지원자격", "가점"],
    ["멘토링", "멘토", "신청", "예약", "상담"],
    ["만족도", "만족도조사", "설문", "피드백", "평가"],
    ["행사", "특강", "세미나", "설명회", "참석", "신청", "일정"],
]

FALLBACK_FAQ_ITEMS: list[dict[str, str]] = [
    {"topic": "와이파이", "question": "층별 와이파이 비밀번호와 접속 안내가 궁금해요", "query": "와이파이 비밀번호"},
    {"topic": "출입시간", "question": "교육장 출입시간과 야간·새벽 제한 시간은 언제인가요?", "query": "출입시간"},
    {"topic": "주차", "question": "교육장 주차가 가능한가요?", "query": "주차"},
    {"topic": "장학금", "question": "장학금 지급 기준과 차등·환수 규정은 무엇인가요?", "query": "장학금"},
    {"topic": "수료기준", "question": "수료기준과 출석·과제 요건은 어떻게 되나요?", "query": "수료기준"},
    {"topic": "동료평가", "question": "동료평가·동료학습 참여 기준을 알려주세요", "query": "동료평가"},
]

FAQ_TOPIC_RULES: list[tuple[str, str, list[str]]] = [
    ("와이파이", "와이파이 접속·끊김·비밀번호 관련 문의", ["와이파이", "wi-fi", "wifi", "공유기", "인터넷", "비번"]),
    ("출입·출석", "출입시간·야간제한·출석·지각 관련 문의", ["출입", "출입시간", "출석", "지각", "조퇴", "제한", "개방"]),
    ("주차", "교육장 주차 가능 여부·등록 관련 문의", ["주차", "주차장", "주차등록", "입차", "출차"]),
    ("장학금", "장학금 지급·차등·미지급·환수 관련 문의", ["장학금", "수당", "지원금", "지급", "차등", "환수"]),
    ("수료기준", "수료 요건·미달·수료증 관련 문의", ["수료", "수료기준", "수료요건", "미달"]),
    ("동료평가", "동료평가·동료학습·피어리뷰 관련 문의", ["동료평가", "동료학습", "피어리뷰", "동료"]),
    ("과제·제출", "과제 제출·기한·계정·권한 관련 문의", ["과제", "제출", "기한", "계정", "권한", "깃허브", "github"]),
    ("멘토링·행사", "멘토링 신청·만족도조사·행사 참여 문의", ["멘토링", "만족도", "설문", "행사", "특강", "참석"]),
]

URL_PATTERN = re.compile(r"https?://[^\s<>\"')\]]+", flags=re.IGNORECASE)
INACTIVE_HINT_PATTERN = re.compile(
    r"(마감|종료|만료|완료|비활성|중단|기간\s*만료|접수\s*종료|제출\s*마감|응답을?\s*받지\s*않)",
    flags=re.IGNORECASE,
)
DEAD_LINK_CONTEXT_PATTERN = re.compile(
    r"(설문\s*종료|조사\s*종료|기간\s*종료|기간\s*만료|응답\s*종료|응답\s*마감|접수\s*종료|접수\s*마감|"
    r"더\s*이상\s*응답|양식에서\s*더\s*이상|응답을?\s*받지\s*않|응답\s*불가|"
    r"양식\s*소유자에게\s*문의|소유자에게\s*문의|오류라고\s*판단|"
    r"초대가\s*(?:적당하지|유효하지|만료)|초대\s*만료|만료된\s*초대|비공개\s*초대)",
    flags=re.IGNORECASE,
)
DEAD_LINK_URL_PATTERN = re.compile(
    r"(discord\.gg/|discord\.com/invite/|discord\.com/channels/)",
    flags=re.IGNORECASE,
)
BROKEN_LINK_CONTEXT_PATTERN = re.compile(
    r"(오타|잘못된\s*링크|잘못된\s*주소|접속\s*불가|연결할\s*수\s*없|존재하지\s*않|nxdomain|dns_probe)",
    flags=re.IGNORECASE,
)
FILE_DOWNLOAD_URL_PATTERN = re.compile(
    r"(?:cdn\.discordapp\.com/attachments/|media\.discordapp\.net/attachments/|/attachments/|/download(?:[/?#]|$)|"
    r"[?&](?:download|export=download|raw=1|attname)=|"
    r"\.(?:png|jpe?g|gif|webp|svg|bmp|ico|pdf|docx?|pptx?|xlsx?|hwp|hwpx|zip|rar|7z|csv|txt)(?:[?#][^\s]*)?$)",
    flags=re.IGNORECASE,
)
FILE_EMBED_CONTEXT_PATTERN = re.compile(
    r"(?:\{\s*embed\s*\}|\{\s*attachments?\s*\}|온보딩\s*자료|그림|이미지|사진|포스터|배너|썸네일|파일\s*다운로드|첨부\s*파일|다운로드)",
    flags=re.IGNORECASE,
)

SUMMARY_NOISE_PATTERNS: list[str] = [
    r"^\[\d{4}-\d{2}-\d{2}",
    r"문의사항\s*\d*\s*번",
    r"안녕하세요",
    r"마리너\s*여러분",
    r"안내드립니다\s*[!！.]*\s*$",
    r"안내해\s*드립니다\s*[!！.]*\s*$",
    r"도커|docker|우분투|ubuntu|공용컴|비번\s*쳐서|아이디랑\s*비번",
    r"와이파이가\s*자꾸\s*끊겨요",
    r"^\s*🌐\s*와이파이\(Wi-Fi\)\s*$",
    r"^📢\s*\[안내\]",
    r"공지\s*부탁드립니다|부탁드립니다",
    r"오해가\s*생길\s*것\s*같습니다",
    r"알고\s*있습니다",
    r"영향이\s*있을까요",
    r"\?",
    r"~\s*$",
    r"^코디세이\s*멘토\s*운영\s*·\s*학생\s*\(참여자\)\s*사용자\s*매뉴얼(?:\s*\d+\s*/\s*\d+)?\s*$",
]

OVERSEAS_TRAINING_NOISE_PATTERNS: list[str] = [
    r"ces",
    r"글로벌\s*연수|글로벌연수",
    r"해외\s*연수|해외연수",
    r"취소\s*수수료|수수료\s*본인\s*부담",
    r"비자|항공권|숙박",
    r"선발\s*자동\s*취소|선발\s*취소",
    r"캠퍼스\s*선발자",
]

COMPLETION_OFF_TOPIC_PATTERNS: list[str] = [
    r"합격을\s*위해서는|합격\s*대상에서\s*제외|합격\s*여부",
    r"장기적인\s*보관이\s*어려워|보관할\s*예정",
    r"추가\s*인정시간",
    r"행사.*참석|참석.*행사",
    r"수료식|밸류업\s*페스타|사전행사|본행사|부대행사|특별상|투표|케이터링",
    r"미수령|빠르게\s*수령|수령해\s*가시|hrd-net|증빙",
    r"^💡\s*대상\s*:",
]

TOPIC_FILTER_DEFAULTS: dict[str, Any] = {
    "topic_keywords": [
        {"topic": "신청 · 만족도조사/행사 링크", "keywords": ["멘토링", "멘토", "예약", "만족도", "설문", "행사", "특강", "세미나", "참석", "http"]},
        {"topic": "교육장 이용 · 주차 안내", "keywords": ["주차장", "주차등록", "주차 등록", "주차요금", "주차 불가", "주차 지원", "주차 가능", "출차", "입차", "parking"]},
        {"topic": "교육장 이용 · 와이파이 안내", "keywords": ["와이파이", "wi-fi", "wifi", "ssid", "공유기"]},
        {"topic": "제재 · 환수/부정수급 규정", "keywords": ["출결 조작", "대리 태깅", "출석 조작", "환수", "부정 수급", "부정행위", "징계", "처분", "위반"]},
        {"topic": "대상 자격 · 중복/소득 제한", "keywords": ["중복", "수혜", "대상", "고용보험", "재직자", "취업", "창업", "자격"]},
        {"topic": "신청 · 지급/신고 절차", "keywords": ["모두싸인", "지급확인서", "절차", "신청", "제출", "신고", "확인서"]},
        {"topic": "지급 금액 · 출석/동료학습 기준", "keywords": ["장학금", "미지급", "차등 지급", "지급", "동료평가", "동료학습", "출석", "시간"]},
        {"topic": "동료평가 · 과정별 기준", "keywords": ["동료평가", "동료학습", "피어리뷰", "PASS", "과제당", "미션당", "주고받기"]},
        {"topic": "교육장 이용 · 출입/이전 안내", "keywords": ["출입", "출입시간", "출입문", "개방", "이전", "제한", "야간", "새벽", "통제", "들어가", "입장", "22:30", "04:00", "일일 출입시간", "추가시간", "합산 인정", "인정 예정", "컨퍼런스", "모의면접"]},
        {"topic": "수료 요건 · 출석/과제 기준", "keywords": ["수료", "수료기준", "수료요건", "수료증", "발급", "증명서", "수료일", "출석", "과제", "이수", "요건", "기준"]},
    ],
    "query_terms": {
        "parking": ["주차", "주차장", "주차등록", "parking", "출차", "입차", "대중교통", "대차", "자차", "공영주차장"],
        "wifi": ["와이파이", "wifi", "wi-fi", "비밀번호", "비번"],
        "access": ["출입", "출입시간", "출입문", "개방", "야간", "새벽", "주말", "24시간", "들어가", "입장", "통제", "문 닫", "문닫", "10시반", "22:30", "11시", "4시", "04:00", "안면인식", "출결", "층별 이용"],
        "completion": ["수료", "수료기준", "수료요건", "수료증", "발급", "증명서", "수료일", "언제 나와", "언제 줘"],
        "peer_review": ["동료평가", "동료학습", "피어리뷰", "peer review", "PASS", "패스", "통과", "과제당", "미션당", "주고받기", "해주기", "받기"],
        "scholarship": ["장학금"],
    },
    "course_terms": {
        "native": ["네이티브", "native"],
        "allinone": ["올인원", "allinone", "all-in-one", "입학연수"],
    },
    "topic_relevance": {
        "scholarship": {
            "query_patterns": [r"장학금|교육지원금|지원금"],
            "sentence_anchor_patterns": [r"장학금|교육지원금|지원금|지급액|지급\s*기준|환수|미지급|차등\s*지급"],
            "unrelated_axis_patterns": [r"취\s*[·ㆍ/]?\s*창업.{0,30}(?:제출|진행)|(?:term|텀)\s*[- ]?project|파이널\s*프로젝트|프로젝트\s*(?:진행|제출|계정|권한)"],
        },
        "access": {
            "query_patterns": [r"출입|출입시간|입장|야간|새벽|문\s*닫|문닫|22:30|04:00|들어가|안면인식|출결|층별\s*이용"],
            "sentence_anchor_patterns": [r"출입|출입시간|입장|개방|통제|제한|야간|심야|새벽|22:30|04:00|운영시간|안면인식|출결|출석|층별\s*이용|교육장\s*이용"],
            "unrelated_axis_patterns": [r"장학금|교육지원금|글로벌\s*연수|해외\s*연수|컨퍼런스|모의면접|동료평가|동료학습|스터디룸|평가\s*슬롯|슬롯\s*개방|매칭"],
            "reject_any_unrelated_axis": True,
        },
        "mentoring": {
            "query_patterns": [r"멘토링|멘토|퍼실리테이터"],
            "sentence_anchor_patterns": [r"멘토링|멘토|퍼실리테이터|lms|예약|상담"],
            "unrelated_axis_patterns": [r"노쇼|시험일\s*통제|사물함|(?:term|텀)\s*[- ]?project|팀\s*(?:구성|확정)|미션데이|전문가\s*특강|크래딧\s*제도|특강·?이벤트"],
            "reject_any_unrelated_axis": True,
        },
    },
    "synonym_groups": SYNONYM_GROUPS,
    "faq_topic_rules": [
        {"topic": topic, "description": description, "keywords": keywords}
        for topic, description, keywords in FAQ_TOPIC_RULES
    ],
    "paths": {"operations_guide_filename": APP_PATHS["operations_guide_filename"]},
    "filters": {
        "summary_noise_patterns": SUMMARY_NOISE_PATTERNS,
        "document_noise": {
            "heading_patterns": [r"^[🔍🚩📌📍📖📝📂📄📢✅⚠️]+", r"^(?:#{1,6}\s*|\[?(?:목차|차례|목록|참고자료|관련문서)\]?)"],
            "filename_patterns": [r"\.(?:md|pdf|xlsx?|docx?|pptx?|hwp|csv)(?:\s|$|[):：])"],
            "fragment_patterns": [r"^\d+\s+주제와\s+함께\s+미션이\s+제시됩니다"],
            "fragment_prefix_patterns": [r"^(?:\.{2,}|…+|[,:;|])\s*"],
        },
        "overseas_training_noise_patterns": OVERSEAS_TRAINING_NOISE_PATTERNS,
        "completion_off_topic_patterns": COMPLETION_OFF_TOPIC_PATTERNS,
        "booking_off_topic_patterns": [r"(노쇼|취소\s*기한|예약\s*신청)"],
        "parking": {
            "vehicle_context_patterns": [r"(주차장|주차\s*등록|주차등록|주차요금|주차\s*(?:불가|지원|가능|협소|자리|공간|여부)|출차|입차|대중교통|대차|자차|차량|공영주차장|parking)"],
            "weekly_context_patterns": [r"(?:(?<!\d)\d+\s*주차(?!장|등록|요금)|주차별|주차\s*(?:멘토링|일정|과제))"],
            "direct_context_terms": ["주차장", "주차등록", "주차 등록", "주차요금", "주차 불가", "주차 지원", "주차 가능", "출차", "입차", "parking"],
        },
        "wifi": {
            "context_patterns": [r"(와이파이|wi-?fi|ssid|공유기)"],
            "search_presence_terms": ["와이파이", "wi-fi", "wifi", "ssid"],
            "excluded_patterns": [r"전자도서관"],
            "irrelevant_patterns": [
                r"(편하게\s*학습|원활한\s*수강|일시적으로\s*불안정|껐다\s*켜거나|재접속|유의사항)",
            ],
            "direct_context_terms": ["와이파이", "wifi", "wi-fi", "ssid", "공유기"],
        },
        "access": {
            "context_patterns": [r"(출입|개방|제한|야간|새벽|주말|운영시간|들어가|입장|문\s*닫|통제|안면인식|출결|출석|층별\s*이용|일일\s*출입시간|추가\s*시간|합산\s*인정|인정\s*예정|컨퍼런스|모의면접)"],
            "search_penalty_patterns": [r"ces", r"글로벌\s*연수|글로벌연수", r"해외\s*연수|해외연수"],
            "off_topic_patterns": [r"(장학금|동료학습|동료평가|지급액|특강|멘토링|행사|추가시간|합산\s*인정|인정\s*예정|컨퍼런스|모의면접)"],
            "direct_context_terms": ["출입", "출입시간", "출입문", "개방", "제한", "운영", "야간", "새벽", "주말", "22:30", "04:00", "들어가", "입장", "통제", "문닫", "닫", "열려", "안면인식", "출결", "출석", "소명", "출석 소명", "소명 신청서", "10일", "층별 이용", "일일 출입시간", "추가시간", "합산 인정", "인정 예정", "컨퍼런스", "모의면접"],
        },
        "completion": {
            "context_terms": ["수료", "수료증", "발급", "증명서", "수료일", "출석", "과제", "이수", "요건", "기준", "미달"],
            "off_topic_patterns": [r"(장학금|지급액|지급\s*기준|동료학습|동료평가|미션|특강|행사|멘토링)"],
            "direct_context_terms": ["수료", "수료기준", "수료요건", "수료증", "발급", "증명서", "수료일", "출석", "과제", "이수", "요건", "기준", "미달", "언제 나와", "언제 줘"],
        },
        "peer_review": {
            "context_patterns": [r"(동료\s*평가|동료\s*학습|피어\s*리뷰|peer\s*review|pass|패스|과제당|미션당|주고받기|해주기|받기)"],
            "stale_patterns": [r"기존\s*연속\s*3회\s*PASS|연속\s*3회\s*PASS"],
            "historical_version_patterns": [r"(?=.*2026[-./]08[-./]07)(?=.*(?:연속\s*3회\s*PASS|기존\s*연속))"],
            "current_criteria_patterns": [r"누적\s*2회\s*PASS|(?:미션|과제당)\s*PASS\s*3회|PASS\s*3회"],
            "scholarship_noise_patterns": [r"장학금|100만\s*원|50만\s*원|출입시간"],
        },
        "scholarship": {
            "direct_context_terms": ["장학금", "지급", "미지급", "차등", "환수", "동료학습", "동료평가", "고용보험", "모두싸인", "자격", "미션"],
        },
    },
}


def _merge_config_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = json.loads(json.dumps(base, ensure_ascii=False))
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge_config_dict(result[key], value)
        elif key in result and type(value) is not type(result[key]):
            continue
        else:
            result[key] = value
    return result


def _merge_named_config_entries(
    defaults: list[dict[str, Any]], overrides: Any, identity_key: str
) -> list[dict[str, Any]]:
    if not isinstance(overrides, list):
        return json.loads(json.dumps(defaults, ensure_ascii=False))
    merged = {item[identity_key]: item for item in defaults if identity_key in item}
    for item in overrides:
        if not isinstance(item, dict) or not isinstance(item.get(identity_key), str) or not item[identity_key]:
            continue
        identity = item[identity_key]
        if identity in merged:
            merged[identity] = _merge_config_dict(merged[identity], item)
        elif isinstance(item.get("keywords"), list):
            merged[identity] = item
    return list(merged.values())


def load_topic_filter_rules(rules_path: Path = TOPIC_FILTER_RULES_FILE) -> dict[str, Any]:
    if not rules_path.exists():
        return _merge_config_dict(TOPIC_FILTER_DEFAULTS, {})
    try:
        loaded = json.loads(rules_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            merged = _merge_config_dict(TOPIC_FILTER_DEFAULTS, loaded)
            merged["topic_keywords"] = _merge_named_config_entries(
                TOPIC_FILTER_DEFAULTS["topic_keywords"], loaded.get("topic_keywords"), "topic"
            )
            merged["faq_topic_rules"] = _merge_named_config_entries(
                TOPIC_FILTER_DEFAULTS["faq_topic_rules"], loaded.get("faq_topic_rules"), "topic"
            )
            return merged
    except Exception:
        pass
    return _merge_config_dict(TOPIC_FILTER_DEFAULTS, {})


TOPIC_FILTER_RULES = load_topic_filter_rules()
TOPIC_KEYWORDS = TOPIC_FILTER_RULES["topic_keywords"]
QUERY_TERMS = TOPIC_FILTER_RULES["query_terms"]
FILTER_RULES = TOPIC_FILTER_RULES["filters"]
SYNONYM_GROUPS = TOPIC_FILTER_RULES["synonym_groups"]
FAQ_TOPIC_RULES = [
    (item["topic"], item["description"], item["keywords"])
    for item in TOPIC_FILTER_RULES["faq_topic_rules"]
]
SUMMARY_NOISE_PATTERNS = FILTER_RULES["summary_noise_patterns"]
OVERSEAS_TRAINING_NOISE_PATTERNS = FILTER_RULES["overseas_training_noise_patterns"]
COMPLETION_OFF_TOPIC_PATTERNS = FILTER_RULES["completion_off_topic_patterns"]
OPERATIONS_GUIDE_FILE = DATA_DIR / TOPIC_FILTER_RULES["paths"].get(
    "operations_guide_filename", APP_PATHS["operations_guide_filename"]
)


def _deep_merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = json.loads(json.dumps(base, ensure_ascii=False))
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge_dict(result[k], v)
        else:
            result[k] = v
    return result


def load_current_rules(rules_path: Path = RULES_FILE) -> dict[str, Any]:
    if not rules_path.exists():
        return json.loads(json.dumps(FALLBACK_RULES, ensure_ascii=False))
    try:
        loaded = json.loads(rules_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return _deep_merge_dict(FALLBACK_RULES, loaded)
    except Exception:
        pass
    return json.loads(json.dumps(FALLBACK_RULES, ensure_ascii=False))


def save_current_rules(rules: dict[str, Any], rules_path: Path = RULES_FILE) -> None:
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    rules_path.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")


def is_app_config_file(file_path: Path) -> bool:
    resolved = file_path.resolve()
    return resolved in {RULES_FILE.resolve(), TOPIC_FILTER_RULES_FILE.resolve()}


def _matches_any(text: str, patterns: list[str]) -> bool:
    for pat in patterns:
        try:
            if re.search(pat, text, flags=re.IGNORECASE):
                return True
        except re.error:
            if pat.lower() in text.lower():
                return True
    return False


def _is_parking_query(query: str) -> bool:
    text = query.lower()
    weekly_only = _matches_any(text, FILTER_RULES["parking"]["weekly_context_patterns"])
    vehicle_context = _matches_any(text, FILTER_RULES["parking"]["vehicle_context_patterns"])
    if weekly_only and not vehicle_context:
        return False
    return vehicle_context or any(term in text for term in QUERY_TERMS["parking"])


def _is_access_query(query: str) -> bool:
    text = query.lower()
    entry_cues = r"(들어가|입장|열려|닫|문\s*닫|통제)"
    time_cues = r"(새벽|밤|\d{1,2}\s*시(?:\s*반|\s*넘어|\s*이후|\s*부터)?|\d{1,2}\s*:\s*\d{2}|\d{1,2}\s*분)"
    has_time_and_entry = _matches_any(text, [time_cues]) and _matches_any(text, [entry_cues])
    if has_time_and_entry:
        return True
    if _matches_any(text, [entry_cues]):
        return True
    time_only_terms = {"새벽", "10시반", "22:30", "11시", "4시", "04:00"}
    return any(term in text for term in QUERY_TERMS["access"] if term not in time_only_terms)


def _is_completion_issuance_query(query: str) -> bool:
    text = query.lower()
    return any(term in text for term in ("수료증", "발급", "증명서", "수료일", "언제 나와", "언제 줘"))


def _is_peer_review_query(query: str) -> bool:
    return _matches_any(query.lower(), [r"동료\s*평가|동료\s*학습|피어\s*리뷰|peer\s*review"])


def _peer_review_courses(text: str) -> set[str]:
    lowered = text.lower()
    configured = TOPIC_FILTER_RULES.get("course_terms", {})
    native_terms = configured.get("native", ["네이티브", "native"])
    allinone_terms = configured.get("allinone", ["올인원", "allinone", "all-in-one", "입학연수"])
    is_native = any(term.lower() in lowered for term in native_terms)
    is_allinone = any(term.lower() in lowered for term in allinone_terms) or _matches_any(
        lowered, [r"all[\s-]*in[\s-]*one"]
    )
    courses: set[str] = set()
    if is_native:
        courses.add("native")
    if is_allinone:
        courses.add("allinone")
    return courses


def _peer_review_course(text: str) -> str | None:
    courses = _peer_review_courses(text)
    if len(courses) != 1:
        return None
    return next(iter(courses))


def _is_access_criteria_sentence(text: str) -> bool:
    return _matches_any(
        text.lower(),
        [
            r"일일\s*출입\s*시간|출입\s*시간|출입\s*제한|야간\s*(?:출입|통제)",
            r"추가\s*시간|합산\s*인정|인정\s*예정",
        ],
    )


def apply_strikethrough(text: str) -> str:
    cleaned = re.sub(r"~~+", "", text).strip()
    if not cleaned:
        return ""
    return f"~~{cleaned}~~"


def _infer_year(month: int) -> int:
    now = datetime.now()
    if now.year >= 2027 and month <= 2:
        return now.year
    return 2026 if month >= 3 else 2027


def parse_date_from_text(text: str) -> datetime | None:
    m = re.search(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?", text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(y, mo, d)
        except ValueError:
            pass

    range_slash = re.findall(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)", text)
    if range_slash:
        mo_s, d_s = range_slash[-1]
        mo, d = int(mo_s), int(d_s)
        if 1 <= mo <= 12 and 1 <= d <= 31:
            try:
                return datetime(_infer_year(mo), mo, d)
            except ValueError:
                pass

    m = re.search(r"(?<!\d)(\d{1,2})\.(\d{1,2})(?!\d)", text)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            try:
                return datetime(_infer_year(mo), mo, d)
            except ValueError:
                pass

    m = re.search(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", text)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            try:
                return datetime(_infer_year(mo), mo, d)
            except ValueError:
                pass

    week_match = re.findall(r"(\d{1,2})\s*월\s*(?:\d+\s*~\s*)?(\d{1,2})\s*주차", text)
    if week_match:
        mo_s, wk_s = week_match[-1]
        mo, wk = int(mo_s), int(wk_s)
        if 1 <= mo <= 12 and 1 <= wk <= 5:
            approx_day = min(28, wk * 7)
            try:
                return datetime(_infer_year(mo), mo, approx_day)
            except ValueError:
                pass

    return None


def _is_past_event_line(line: str, rules: dict[str, Any]) -> bool:
    if not rules.get("strike_past_dated_items", True):
        return False

    has_schedule_cue = bool(
        re.search(
            r"(일시|기간|일정|마감|접수|특강|행사|설명회|모집|참여혜택|오픈|주차|예약|멘토링|간담회|네트워킹)",
            line,
        )
    )
    if not has_schedule_cue:
        return False

    line_dt = parse_date_from_text(line)
    if line_dt is None:
        return False

    today = datetime.now().date()
    return line_dt.date() < today


def _is_before_relocation_cutoff(line: str, rec: dict | None, rules: dict[str, Any]) -> bool:
    cutoff_str = str(rules.get("relocation_cutoff_date") or "2026-10-29").strip()
    cutoff_dt = parse_date_from_text(cutoff_str) or datetime(2026, 10, 29)

    line_dt = parse_date_from_text(line)
    if line_dt is not None:
        return line_dt < cutoff_dt

    doc_date_str = str((rec or {}).get("doc_date") or "").strip()
    doc_dt = parse_date_from_text(doc_date_str)
    if doc_dt is not None:
        return doc_dt < cutoff_dt

    return True


def get_document_effective_date(file_path: Path, sample_text: str) -> tuple[datetime, str]:
    is_discord_export = file_path.name.lower().startswith("discord_")
    from_name = None if is_discord_export else parse_date_from_text(file_path.name)
    if from_name:
        return from_name, from_name.strftime("%Y-%m-%d") + " (파일명)"

    head_sample = sample_text[:600]
    from_body = parse_date_from_text(head_sample)
    if from_body:
        return from_body, from_body.strftime("%Y-%m-%d") + " (본문)"

    if is_discord_export:
        name_dt = parse_date_from_text(file_path.name)
        if name_dt:
            return name_dt, name_dt.strftime("%Y-%m-%d") + " (파일명 저장일)"

    mtime_dt = datetime.fromtimestamp(file_path.stat().st_mtime)
    return mtime_dt, mtime_dt.strftime("%Y-%m-%d") + " (수정일)"


SUMMARY_POLICY_DEFAULTS = {
    "max_topics_per_answer": 3,
    "min_topic_relevance": 0.25,
    "max_items_per_topic": 3,
    "max_sentence_chars": 320,
}


def clean_display_text(text: str) -> str:
    """Normalize a single summary item without cutting or rewriting its words."""
    value = text.replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"(?m)^\s*(?:[-*•]|\d{1,3}[.)])\s+", "", value)
    return re.sub(r"\s+", " ", value).strip()


def split_text_at_sentence_boundaries(text: str, max_chars: int | None = None) -> list[str]:
    """Split on sentence/line boundaries, then word boundaries if a unit is too long.

    A single unbroken token is kept intact even when it exceeds ``max_chars``;
    callers can then report it or choose an application-specific fallback.
    """
    value = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not value:
        return []
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[!?])\s+|(?<=[가-힣]\.)\s+|(?<=[A-Za-z]\.)\s+|\n+", value)
        if part.strip()
    ]
    if max_chars is None or max_chars < 1:
        return sentences

    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) <= max_chars:
            candidate = f"{current}\n{sentence}" if current else sentence
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = sentence
            continue

        if current:
            chunks.append(current)
            current = ""
        for word in sentence.split():
            candidate = f"{current} {word}" if current else word
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = word
        if current:
            chunks.append(current)
            current = ""
    if current:
        chunks.append(current)
    return chunks


def enforce_summary_limits(
    grouped: dict[str, list[str]], policy: dict[str, Any] | None = None
) -> dict[str, list[str]]:
    """Apply the same hard topic/item/character caps for every output adapter."""
    settings = {**SUMMARY_POLICY_DEFAULTS, **(policy or {})}
    try:
        topic_limit = min(3, max(1, int(settings["max_topics_per_answer"])))
    except (TypeError, ValueError):
        topic_limit = 3
    try:
        item_limit = min(3, max(1, int(settings["max_items_per_topic"])))
    except (TypeError, ValueError):
        item_limit = 3
    try:
        char_limit = min(320, max(80, int(settings["max_sentence_chars"])))
    except (TypeError, ValueError):
        char_limit = 320

    result: dict[str, list[str]] = {}
    for topic, items in list(grouped.items())[:topic_limit]:
        accepted: list[str] = []
        for item in items:
            cleaned = clean_display_text(item)
            if cleaned and len(cleaned) <= char_limit:
                accepted.append(cleaned)
            if len(accepted) >= item_limit:
                break
        if accepted:
            result[clean_display_text(topic)] = accepted
    return result


__all__ = [name for name in globals() if not name.startswith("__")]
