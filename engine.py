# -*- coding: utf-8 -*-
"""party-quiz 게임 엔진 (Flask 와 무관한 순수 파이썬).

- 방 상태, 참가자, 점수/순위 계산, 클라이언트용 스냅샷 생성을 담당한다.
- 모든 상태 변경은 Room.lock 안에서 하고, 스냅샷(outbox)을 만든 뒤 락 밖에서 전송한다.
- 종목 A: 초성 퀴즈 — 초성만 보고 초성에 맞는 한국어 단어를 1개 적는다(20초, 수정 불가).
  라운드 종료 시 유효 답안(한글 음절 + 초성 일치 + 사전 등록 단어)을 빈도로 집계해
  '같은 단어를 낸 사람이 많을수록' 높은 점수(기본 300 + 최대 700, 전원 일치 1,000점)를 준다.
  오답(사전에 없는 단어·초성 불일치)·미제출은 0점. (텔레파시/이구동성 방식)
- 종목 B: 흔들기 대결 (참가자가 시작을 누르면 15초 동안 폰을 힘껏 흔들고, 가속도 센서로 센 횟수를 제출)
- 최종 순위 = 두 종목 점수 합산 (개인전)
"""
from __future__ import annotations

import json
import os
import random
import secrets
import threading
import time
import unicodedata
from collections import Counter

# ---------------------------------------------------------------- 상수 / 설정

# 종목 A 점수: 유효 단어를 내면 기본 300점, 같은 단어를 낸 사람이 많을수록 보너스 700점까지.
#   gain = OVERLAP_BASE + round(OVERLAP_BONUS * (같은 단어 인원 - 1) / max(1, 전체 유효 응답자 - 1))
#   -> 혼자 다른 단어 300점, 4명 중 2명 겹침 533점, 3명 겹침 767점, 전원 일치 1,000점
OVERLAP_BASE = 300
OVERLAP_BONUS = 700
NICK_MAX_LEN = 12
WORD_MAX_LEN = 12          # 종목 A 단어 입력 최대 글자 수
MIN_QUESTIONS = 30
MIN_WORDS_PER_CHO = 5      # 문제 초성마다 사전에 이만큼 이상의 단어가 있어야 한다(여러 답 가능)
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # 헷갈리는 I, L, O, 0, 1 제외 (31글자)
CODE_LEN = 6
DEFAULT_MAX_PLAYERS = int(os.environ.get("MAX_PLAYERS", "60"))
DEFAULT_A_COUNT = 10
TOP_N = 5
GAME_TITLES = {"A": "초성 퀴즈", "B": "흔들기 대결"}

# 경품 룰렛 (럭키드로우): 게임 진행과 독립된 오버레이.
# 서버가 후보 중 당첨자 1명을 뽑은 뒤 ROULETTE_SPIN_MS 동안 연출하고 tick 에서 공개한다.
ROULETTE_SPIN_MS = 3800
ROULETTE_PRIZE_MAX_LEN = 40
ROULETTE_DEFAULT_PRIZE = "행운의 주인공"

# 초성 퀴즈 데이터 검증용 초성 표
_CHOSUNG = list("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QUESTIONS_PATH = os.path.join(_BASE_DIR, "data", "questions.json")
WORDS_PATH = os.path.join(_BASE_DIR, "data", "words.txt")
JUMP_PATH = os.path.join(_BASE_DIR, "data", "jump.json")


def now_ms() -> int:
    return int(time.time() * 1000)


def hangul_cho(word: str) -> str:
    """한글 낱말의 첫소리(초성)를 뽑는다. (예: '세종대왕' -> 'ㅅㅈㄷㅇ')"""
    out = []
    for ch in word:
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            out.append(_CHOSUNG[code // 588])
    return "".join(out)


# ---------------------------------------------------------------- 점수 / 단어 / 정렬

def overlap_score(same_count: int, total_valid: int) -> int:
    """같은 단어를 낸 사람 수(same_count)와 유효 응답자 수(total_valid) -> 라운드 점수.

    텔레파시(이구동성) 방식: 많이 겹칠수록 고득점.
      - 혼자 다른 단어(1명): 300점
      - 4명 중 2명 겹침: 533점, 3명 겹침: 767점, 4명 전원 일치: 1,000점
      - 유효 응답자가 1명뿐이면 300점, 오답/미제출은 호출하지 않음(0점)
    """
    if same_count <= 0 or total_valid <= 0:
        return 0
    n = min(int(same_count), int(total_valid))
    t = int(total_valid)
    if t <= 1 or n >= t:
        bonus = OVERLAP_BONUS if t > 1 else 0
    else:
        bonus = int(OVERLAP_BONUS * (n - 1) / float(t - 1) + 0.5)
    return OVERLAP_BASE + bonus


def jump_score(count: int, jump_cfg: dict, is_first: bool = False) -> int:
    """흔들기 횟수 -> 점수 (횟수 비례 + 1등 보너스)."""
    if count <= 0:
        return 0
    pts = int(count) * int(jump_cfg["points_per_jump"])
    if is_first:
        pts += int(jump_cfg["first_place_bonus"])
    return pts


def normalize_word(raw) -> str:
    """단어 입력 정리: 유니코드 NFKC 정규화 후 모든 공백 제거. (예: '고 양 이' -> '고양이')"""
    if not isinstance(raw, str):
        return ""
    s = unicodedata.normalize("NFKC", raw)
    return "".join(s.split())


def is_hangul_syllable_word(s: str) -> bool:
    """가~힣 한글 음절로만 이뤄졌는지."""
    return bool(s) and all(0xAC00 <= ord(ch) <= 0xD7A3 for ch in s)


def judge_word(text, cho: str, words) -> tuple:
    """단어 판정. 반환: (정리된 단어, 사유).

    사유:
      None            -> 유효(초성 일치 + 사전 등록)
      'empty'         -> 빈 입력
      'non_hangul'    -> 한글 음절이 아닌 문자가 있음 (제출 거부)
      'too_long'      -> WORD_MAX_LEN 초과 (제출 거부)
      'cho_mismatch'  -> 초성 불일치 (오답 0점)
      'not_in_dict'   -> 사전에 없는 단어 (오답 0점)
    """
    word = normalize_word(text)
    if not word:
        return word, "empty"
    if not is_hangul_syllable_word(word):
        return word, "non_hangul"
    if len(word) > WORD_MAX_LEN:
        return word, "too_long"
    if hangul_cho(word) != cho:
        return word, "cho_mismatch"
    if word not in words:
        return word, "not_in_dict"
    return word, None


def clean_nickname(raw):
    """닉네임 검증/정리. (정리된 닉네임, 오류메시지) 반환."""
    if not isinstance(raw, str):
        return None, "닉네임을 입력해 주세요."
    s = unicodedata.normalize("NFKC", raw)
    s = "".join(ch for ch in s if unicodedata.category(ch)[0] != "C")   # 제어문자/제로폭 제거
    s = " ".join(s.split())
    if not s:
        return None, "닉네임을 입력해 주세요."
    if len(s) > NICK_MAX_LEN:
        return None, "닉네임은 %d자까지 쓸 수 있어요." % NICK_MAX_LEN
    return s, None


def clean_prize_name(raw) -> str:
    """경품명 정리. 비어 있거나 문자열이 아니면 기본값 '행운의 주인공'."""
    if not isinstance(raw, str):
        return ROULETTE_DEFAULT_PRIZE
    s = unicodedata.normalize("NFKC", raw)
    s = "".join(ch for ch in s if unicodedata.category(ch)[0] != "C")
    s = " ".join(s.split())
    if not s:
        return ROULETTE_DEFAULT_PRIZE
    return s[:ROULETTE_PRIZE_MAX_LEN]


def generate_code(rng=None) -> str:
    rng = rng or secrets.SystemRandom()
    return "".join(rng.choice(CODE_ALPHABET) for _ in range(CODE_LEN))


def is_valid_code(code) -> bool:
    return isinstance(code, str) and len(code) == CODE_LEN and all(c in CODE_ALPHABET for c in code)


# ---------------------------------------------------------------- 데이터 로드/검증

# 사전(data/words.txt)은 서버 프로세스당 한 번만 읽어 set 으로 메모리에 둔다(O(1) 조회).
_WORDS_CACHE = None
_WORDS_LOCK = threading.Lock()


def load_words(path=None) -> set:
    """data/words.txt 를 읽어 set 으로 반환. (한 줄에 한 단어, 2~3음절 표준국어대사전 표제어)"""
    path = path or WORDS_PATH
    with open(path, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}


def get_words() -> set:
    """프로세스 공용 사전 set (최초 호출 시 로드 후 캐시)."""
    global _WORDS_CACHE
    if _WORDS_CACHE is None:
        with _WORDS_LOCK:
            if _WORDS_CACHE is None:
                _WORDS_CACHE = load_words()
    return _WORDS_CACHE


def cho_word_counts(words) -> Counter:
    """사전 단어들을 초성별로 몇 개씩 있는지 센다."""
    counts = Counter()
    for w in words:
        if 2 <= len(w) <= 3 and is_hangul_syllable_word(w):
            counts[hangul_cho(w)] += 1
    return counts


def validate_questions(data: dict, words=None) -> list:
    """초성 퀴즈 JSON 구조 검증. 문제가 있으면 ValueError(한국어 설명).

    규칙: 힌트·보기 없이 초성만. 초성은 2~3글자 초성(ㄱ~ㅎ 자모)이어야 하고,
    문제 수는 30개 이상, id·cho 중복 불가.
    words(set)를 주면 초성마다 사전에 단어가 MIN_WORDS_PER_CHO개 이상 있는지도 확인한다.
    """
    problems = []
    if not isinstance(data, dict):
        raise ValueError("questions.json 최상위는 객체여야 합니다.")
    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError("questions.json 에 questions 배열이 없습니다.")
    if len(questions) < MIN_QUESTIONS:
        problems.append("문제가 %d개뿐입니다. %d개 이상 필요합니다." % (len(questions), MIN_QUESTIONS))
    seen_ids = set()
    seen_cho = set()
    for i, q in enumerate(questions, 1):
        tag = "문제 #%d" % i
        if not isinstance(q, dict):
            problems.append("%s: 객체가 아닙니다." % tag)
            continue
        qid = q.get("id")
        if not isinstance(qid, str) or not qid:
            problems.append("%s: id 가 없습니다." % tag)
        elif qid in seen_ids:
            problems.append("%s: id 중복 (%s)" % (tag, qid))
        else:
            seen_ids.add(qid)
        cho = q.get("cho")
        if (not isinstance(cho, str) or len(cho) not in (2, 3)
                or not all(ch in _CHOSUNG for ch in cho)):
            problems.append("%s: cho 는 2~3글자 초성(ㄱ~ㅎ)이어야 합니다 (%r)" % (tag, cho))
        elif cho in seen_cho:
            problems.append("%s: cho 중복 (%s)" % (tag, cho))
        else:
            seen_cho.add(cho)
        if "hint" in q or "choices" in q or "answers" in q or "mode" in q:
            problems.append("%s: 힌트·4지선다 필드(mode/hint/choices/answers)는 쓰지 않습니다." % tag)
        tl = q.get("time_limit_ms")
        if tl is not None and (not isinstance(tl, int) or isinstance(tl, bool) or not (3000 <= tl <= 120000)):
            problems.append("%s: time_limit_ms 범위가 이상합니다." % tag)
    if not problems and words is not None:
        counts = cho_word_counts(words)
        for i, q in enumerate(questions, 1):
            n = counts.get(q["cho"], 0)
            if n < MIN_WORDS_PER_CHO:
                problems.append("문제 #%d (%s): 사전에 이 초성으로 시작하는 단어가 %d개뿐입니다(최소 %d개)."
                                % (i, q["cho"], n, MIN_WORDS_PER_CHO))
    if problems:
        raise ValueError("questions.json 검증 실패:\n - " + "\n - ".join(problems))
    return questions


def load_questions(path=None, words=None) -> dict:
    path = path or QUESTIONS_PATH
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if words is None:
        words = get_words()
    validate_questions(data, words)
    return data


def validate_jump(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("jump.json 최상위는 객체여야 합니다.")
    need = ["duration_ms", "points_per_jump", "first_place_bonus", "max_jumps_per_second",
            "round_window_ms", "finish_grace_ms", "min_valid_finish_ms", "countdown_s"]
    for k in need:
        v = data.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
            raise ValueError("jump.json: %s 값이 없거나 이상합니다." % k)
    if not (5000 <= data["duration_ms"] <= 60000):
        raise ValueError("jump.json: duration_ms 는 5~60초여야 합니다.")
    if data["max_jumps_per_second"] <= 0 or data["max_jumps_per_second"] > 10:
        raise ValueError("jump.json: max_jumps_per_second 는 0보다 크고 10 이하여야 합니다.")
    if data["round_window_ms"] < data["duration_ms"]:
        raise ValueError("jump.json: round_window_ms 가 duration_ms 보다 짧습니다.")
    return data


def load_jump(path=None) -> dict:
    path = path or JUMP_PATH
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return validate_jump(data)


# ---------------------------------------------------------------- 연결(클라이언트)

class Client:
    """WebSocket 연결 하나. send_raw 는 어느 스레드에서 불러도 안전하다(연결별 락)."""

    def __init__(self, ws, kind="unknown"):
        self.ws = ws
        self.kind = kind          # 'host' | 'player'
        self.lock = threading.Lock()
        self.alive = True
        self.room = None
        self.player = None
        self.last_seen = time.monotonic()
        self.pid = secrets.token_hex(4)

    def send_raw(self, text: str) -> bool:
        with self.lock:
            if not self.alive:
                return False
            try:
                self.ws.send(text)
                return True
            except Exception:
                self.alive = False
                return False

    def close(self):
        self.alive = False
        try:
            self.ws.close()
        except Exception:
            pass


def deliver(outbox):
    """outbox: [(Client, json_text), ...] — 락 밖에서 순서대로 전송."""
    for client, data in outbox:
        if client is not None:
            client.send_raw(data)


# ---------------------------------------------------------------- 참가자

class Player:
    def __init__(self, pid, token, nickname, name_key, join_seq):
        self.id = pid
        self.token = token
        self.nickname = nickname
        self.name_key = name_key
        self.join_seq = join_seq
        self.connected = False
        self.client = None
        self.scores = {"A": 0, "B": 0}
        self.time_ms = {"A": 0, "B": 0}      # 맞힌 초성 문제 응답 시간 합 / 흔들기 기록 시간 합
        self.hits = {"A": 0, "B": 0}         # 맞힌 초성 문제 수 / 흔들기 횟수
        self.answer = None                   # 현재 라운드에 제출한 답 {'text': '고양이'} (수정 불가)
        self.jump = None                     # 현재 라운드의 흔들기 상태 (round_jumps 와 같은 객체)
        self.last_result = None              # 직전에 공개된 라운드의 내 결과
        self.rank = None
        self.prev_rank = None

    def reset_match(self):
        self.scores = {"A": 0, "B": 0}
        self.time_ms = {"A": 0, "B": 0}
        self.hits = {"A": 0, "B": 0}
        self.last_result = None
        self.rank = None
        self.prev_rank = None


# ---------------------------------------------------------------- 방

class Room:
    def __init__(self, code, host_token, max_players=None, questions=None, jump=None, rng=None, words=None):
        if not is_valid_code(code):
            raise ValueError("invalid room code")
        self.code = code
        self.host_token = host_token
        self.max_players = int(max_players or DEFAULT_MAX_PLAYERS)
        self.lock = threading.RLock()
        self.host_client = None
        self.players = {}            # id -> Player
        self._join_counter = 0
        self.created_mono = time.monotonic()
        self.last_activity_mono = time.monotonic()
        self.test_mode = False       # 테스트에서 자동 만료를 끄는 용도 아님(참고용)
        self.rng = rng or random.Random()

        self._words = words if words is not None else get_words()
        self._questions = questions if questions is not None else load_questions(words=self._words)
        self._jump = jump if jump is not None else load_jump()
        self._q_by_id = {q["id"]: q for q in self._questions["questions"]}
        self._default_q_time = int(self._questions.get("default_time_limit_ms", 20000))

        self.phase = "lobby"         # lobby | question | reveal | intro | final
        self.config = {"games": ["A", "B"], "counts": {"A": min(DEFAULT_A_COUNT, len(self._questions["questions"]))}}
        self.stages = []             # [{'game':'A','question':{...}} | {'game':'B'}]
        self.stage_index = -1
        self.round_started_mono = 0.0
        self.round_deadline_mono = 0.0
        self.round_duration_ms = 0
        self.round_answers = {}      # pid -> {'text','elapsed_ms','valid','reason'}
        self.round_jumps = {}        # pid -> {'state':'none|jumping|finished|failed', ...}
        self.round_summary = None
        self.roulette = None         # 경품 룰렛 상태 (None 이면 오버레이 닫힘). phase 와 독립적
        self.roulette_history = []   # [{'order','player_id','nickname','prize','at'}] 누적 당첨 이력

    # ------------------------------------------------------------ 기본 속성

    @property
    def jump_cfg(self):
        return self._jump

    def _stage(self):
        if 0 <= self.stage_index < len(self.stages):
            return self.stages[self.stage_index]
        return None

    @property
    def current_game(self):
        st = self._stage()
        return st["game"] if st else None

    def _round_no(self):
        return self.stage_index + 1 if self._stage() else len(self.stages)

    def _rounds_in_game(self, game):
        return sum(1 for s in self.stages if s["game"] == game)

    def _round_in_game(self):
        st = self._stage()
        if not st:
            return 0
        return sum(1 for s in self.stages[: self.stage_index + 1] if s["game"] == st["game"])

    def _touch(self):
        self.last_activity_mono = time.monotonic()

    def _epoch_offset(self):
        return now_ms() - int(time.monotonic() * 1000)

    # ------------------------------------------------------------ 점수/순위

    def total_score(self, p: Player) -> int:
        return p.scores["A"] + p.scores["B"]

    def total_time(self, p: Player) -> int:
        return p.time_ms["A"] + p.time_ms["B"]

    def _rank_key(self, p: Player):
        # 합산 점수 높은 순 -> 반응 시간 합 짧은 순 -> 먼저 입장한 순
        return (-self.total_score(p), self.total_time(p), p.join_seq)

    def ranked_players(self):
        return sorted(self.players.values(), key=self._rank_key)

    def _update_ranks(self):
        for i, p in enumerate(self.ranked_players(), 1):
            p.rank = i

    # ------------------------------------------------------------ 참가/연결

    def attach_host(self, client: Client, token) -> bool:
        if not isinstance(token, str) or not secrets.compare_digest(token, self.host_token):
            return False
        old = self.host_client
        if old is not None and old is not client:
            # 예전 연결은 표시만 끊는다. 실제 소켓 정리는 그 연결의 수신 루프가 맡는다
            # (다른 스레드에서 ws.close() 를 부르면 동시 전송과 부딪힐 수 있음).
            old.alive = False
            old.room = None
        self.host_client = client
        client.kind = "host"
        client.room = self
        client.player = None
        self._touch()
        return True

    def _attach_player(self, p: Player, client: Client):
        old = p.client
        if old is not None and old is not client:
            old.alive = False      # 실제 소켓 정리는 예전 연결의 수신 루프가 맡는다
            old.player = None
            old.room = None
        p.client = client
        p.connected = True
        client.kind = "player"
        client.room = self
        client.player = p
        self._touch()

    def join_player(self, client: Client, nickname, token=None):
        """참가자 입장/재접속. 반환: (player, error_code, error_message)."""
        # 1) 토큰(재접속) 우선
        if isinstance(token, str) and token:
            for p in self.players.values():
                if secrets.compare_digest(p.token, token):
                    self._attach_player(p, client)
                    return p, None, None
        # 2) 닉네임으로 새로 입장 또는 (끊긴 뒤라면) 이어받기
        name, err = clean_nickname(nickname)
        if err:
            return None, "bad_nickname", err
        key = name.casefold()
        existing = None
        for p in self.players.values():
            if p.name_key == key:
                existing = p
                break
        if existing is not None:
            if existing.connected and existing.client is not None and existing.client.alive:
                return None, "nickname_taken", "이미 사용 중인 닉네임이에요. 다른 닉네임을 써 주세요."
            self._attach_player(existing, client)
            return existing, None, None
        if len(self.players) >= self.max_players:
            return None, "room_full", "방이 가득 찼어요 (최대 %d명)." % self.max_players
        pid = secrets.token_urlsafe(9)
        ptoken = secrets.token_urlsafe(16)
        p = Player(pid, ptoken, name, key, self._join_counter)
        self._join_counter += 1
        self.players[pid] = p
        self._attach_player(p, client)
        if self.phase == "question" and self.current_game == "B":
            self._ensure_jump_entry(p)
        self._update_ranks()
        return p, None, None

    def detach(self, client: Client):
        """WebSocket 연결이 끊겼을 때. 방/점수 기록은 남긴다."""
        self._touch()
        if self.host_client is client:
            self.host_client = None
        p = client.player
        if p is not None and p.client is client:
            p.client = None
            p.connected = False
        client.room = None
        client.player = None
        client.alive = False

    # ------------------------------------------------------------ 진행

    def start(self, games=None, counts=None):
        """로비 -> 게임 시작. 반환: (ok, error_message)."""
        if self.phase != "lobby":
            return False, "이미 게임이 진행 중이에요."
        if not any(p.connected for p in self.players.values()):
            return False, "참가자가 아직 없어요. 한 명 이상 입장하면 시작할 수 있어요."
        if not isinstance(games, list):
            games = ["A", "B"]
        games = [g for g in ("A", "B") if g in games]
        if not games:
            return False, "종목을 하나 이상 골라 주세요."
        counts = counts if isinstance(counts, dict) else {}
        pool_n = len(self._questions["questions"])
        raw_a = counts.get("A", DEFAULT_A_COUNT)
        try:
            a_count = int(raw_a)
        except (TypeError, ValueError):
            return False, "문제 수가 올바르지 않아요."
        a_count = max(1, min(pool_n, a_count))
        cfg = {"games": games, "counts": {"A": a_count if "A" in games else 0}}
        stages = []
        if "A" in games:
            pool = list(self._questions["questions"])
            self.rng.shuffle(pool)
            for q in pool[:a_count]:
                stages.append({"game": "A", "question": self._prepare_question(q)})
        if "B" in games:
            stages.append({"game": "B"})
        self.config = cfg
        self.stages = stages
        self.stage_index = -1
        for p in self.players.values():
            p.reset_match()
        self._update_ranks()
        for p in self.players.values():
            p.prev_rank = p.rank
        self._advance_stage()
        self._touch()
        return True, None

    def _prepare_question(self, q: dict) -> dict:
        # 힌트·보기 없이 초성만 출제한다.
        return {
            "id": q["id"],
            "cho": q["cho"],
            "time_limit_ms": int(q.get("time_limit_ms", self._default_q_time)),
        }

    def _clear_round(self):
        self.round_answers = {}
        self.round_jumps = {}
        self.round_summary = None
        for p in self.players.values():
            p.answer = None
            p.jump = None
            p.last_result = None
            p.prev_rank = p.rank

    def _enter_stage(self, idx: int):
        """idx 번째 단계로 이동. 단계가 없으면 final."""
        self.stage_index = idx
        self._clear_round()
        if idx >= len(self.stages):
            self.stage_index = len(self.stages)
            self.phase = "final"
            self._update_ranks()
            return
        stage = self.stages[idx]
        if stage["game"] == "A":
            self._begin_quiz_round()
        else:
            # 흔들기 대결은 시작 전 준비(intro) 화면을 한 번 거친다
            self.phase = "intro"
            self.round_duration_ms = int(self._jump["round_window_ms"])

    def _advance_stage(self):
        self._enter_stage(self.stage_index + 1)

    def _begin_quiz_round(self):
        q = self._stage()["question"]
        self.phase = "question"
        self.round_duration_ms = int(q["time_limit_ms"])
        self.round_started_mono = time.monotonic()
        self.round_deadline_mono = self.round_started_mono + self.round_duration_ms / 1000.0

    def _new_jump_entry(self):
        return {"state": "none", "started_mono": None, "started_ms": None, "deadline_ms": None,
                "count": None, "raw_count": None, "capped": False, "flags": [], "reason": None,
                "elapsed_ms": None}

    def _ensure_jump_entry(self, p: Player):
        """흔들기 대결 진행 중에 늦게 입장한 참가자도 기록할 수 있도록 빈 항목을 만든다."""
        if self.phase == "question" and self.current_game == "B" and p.id not in self.round_jumps:
            jp = self._new_jump_entry()
            self.round_jumps[p.id] = jp
            p.jump = jp
        return self.round_jumps.get(p.id)

    def _begin_jump_round(self):
        self.phase = "question"
        self.round_duration_ms = int(self._jump["round_window_ms"])
        self.round_started_mono = time.monotonic()
        self.round_deadline_mono = self.round_started_mono + self.round_duration_ms / 1000.0
        for p in self.players.values():
            jp = self._new_jump_entry()
            self.round_jumps[p.id] = jp
            p.jump = jp

    # ------------------------------------------------------------ 호스트 조작

    def host_next(self, round_no=None):
        """reveal -> 다음 단계 / intro -> 흔들기 대결 시작."""
        if round_no is not None and round_no != self._round_no():
            return False, "지난 화면의 요청이에요."
        self._touch()
        if self.phase == "reveal":
            self._advance_stage()
            return True, None
        if self.phase == "intro":
            self._begin_jump_round()
            return True, None
        return False, "지금은 넘길 수 없어요."

    def host_skip(self, round_no=None):
        """현재 라운드를 점수 없이 버리고 다음 단계로."""
        if round_no is not None and round_no != self._round_no():
            return False, "지난 화면의 요청이에요."
        self._touch()
        if self.phase in ("question", "reveal"):
            self._advance_stage()
            return True, None
        if self.phase == "intro":
            # 아직 시작하지 않은 흔들기 대결 단계 자체를 건너뛴다
            self._enter_stage(self.stage_index + 1)
            return True, None
        return False, "지금은 건너뛸 수 없어요."

    def host_reveal(self, round_no=None):
        """question -> 지금 바로 정답/결과 공개 (흔들기 대결은 진행 종료)."""
        if round_no is not None and round_no != self._round_no():
            return False, "지난 화면의 요청이에요."
        self._touch()
        if self.phase != "question":
            return False, "지금은 공개할 수 없어요."
        self.resolve_round()
        return True, None

    def host_end(self, round_no=None):
        """지금 점수로 바로 최종 결과."""
        if round_no is not None and round_no != self._round_no():
            return False, "지난 화면의 요청이에요."
        self._touch()
        if self.phase not in ("question", "reveal", "intro"):
            return False, "지금은 끝낼 수 없어요."
        self.phase = "final"
        self.round_summary = None
        self._update_ranks()
        return True, None

    def host_restart(self):
        """최종 결과 -> 같은 멤버로 로비로 (점수 초기화)."""
        if self.phase != "final":
            return False, "지금은 새 게임을 준비할 수 없어요."
        self._touch()
        self.phase = "lobby"
        self.stages = []
        self.stage_index = -1
        self._clear_round()
        for p in self.players.values():
            p.reset_match()
        self._update_ranks()
        return True, None

    # ------------------------------------------------------------ 경품 룰렛 (럭키드로우)

    def _new_roulette_state(self, status="open", prize="", exclude_winners=True):
        return {"status": status, "prize": prize, "exclude_winners": bool(exclude_winners),
                "pool": [], "pool_ids": [], "winner_id": None, "winner_nickname": None,
                "started_mono": None, "deadline_mono": None,
                "duration_ms": ROULETTE_SPIN_MS,
                "order": len(self.roulette_history) + 1,
                "winner": None, "result_at": None}

    def _roulette_players(self):
        """룰렛 후보 = 방에 입장해 있는 참가자 전원 (입장 순)."""
        return sorted(self.players.values(), key=lambda x: x.join_seq)

    def _roulette_won_ids(self):
        return {h.get("player_id") for h in self.roulette_history}

    def roulette_open(self):
        """호스트가 경품 룰렛을 연다 (로비·진행 중·최종 결과 어디서든)."""
        self._touch()
        if self.roulette is None:
            self.roulette = self._new_roulette_state()
        elif self.roulette["status"] != "spinning":
            # 결과 화면에서 '경품 바꾸기'로 돌아오면 직전 경품명·제외 설정을 유지한 채 준비 화면으로
            self.roulette = self._new_roulette_state(
                prize=self.roulette.get("prize") or "",
                exclude_winners=self.roulette.get("exclude_winners", True))
        return True, None

    def roulette_spin(self, prize=None, exclude_winners=True):
        """경품 추첨 시작. 후보 중 1명을 서버가 뽑고 3.8초 연출 뒤 공개한다."""
        if self.roulette is None:
            self.roulette = self._new_roulette_state()
        if self.roulette["status"] == "spinning":
            return False, "룰렛이 아직 돌고 있어요!"
        exclude = exclude_winners if isinstance(exclude_winners, bool) else True
        prize_name = clean_prize_name(prize)
        players = self._roulette_players()
        if not players:
            return False, "참가자가 아직 없어요. 한 명 이상 입장하면 뽑을 수 있어요."
        won_ids = self._roulette_won_ids()
        pool = [p for p in players if not (exclude and p.id in won_ids)]
        if not pool:
            return False, "모두 이미 상품을 받았어요! 뽑을 수 있는 참가자가 없어요."
        winner = self.rng.choice(pool)
        now = time.monotonic()
        self.roulette = {
            "status": "spinning",
            "prize": prize_name,
            "exclude_winners": exclude,
            "pool": [p.nickname for p in pool],
            "pool_ids": [p.id for p in pool],
            "winner_id": winner.id,
            "winner_nickname": winner.nickname,
            "started_mono": now,
            "deadline_mono": now + ROULETTE_SPIN_MS / 1000.0,
            "duration_ms": ROULETTE_SPIN_MS,
            "order": len(self.roulette_history) + 1,
            "winner": None,
            "result_at": None,
        }
        self._touch()
        return True, None

    def _finish_roulette(self):
        """tick 에서 호출: 연출이 끝나면 당첨자를 공개하고 이력에 쌓는다."""
        r = self.roulette
        if not r or r.get("status") != "spinning":
            return False
        r["status"] = "result"
        r["winner"] = {"nickname": r["winner_nickname"], "prize": r["prize"], "order": r["order"]}
        r["result_at"] = now_ms()
        self.roulette_history.append({
            "order": r["order"], "player_id": r["winner_id"], "nickname": r["winner_nickname"],
            "prize": r["prize"], "at": r["result_at"],
        })
        self._touch()
        return True

    def roulette_close(self):
        """게임으로 돌아가기: 룰렛 오버레이를 닫는다 (도는 중에는 닫지 않는다)."""
        if self.roulette is None:
            return True, None
        if self.roulette["status"] == "spinning":
            return False, "룰렛이 아직 돌고 있어요! 끝나면 게임으로 돌아갈 수 있어요."
        self.roulette = None
        self._touch()
        return True, None

    # ------------------------------------------------------------ 종목 A: 단어 제출

    def submit_answer(self, player: Player, payload: dict):
        """초성 퀴즈 단어 제출. 첫 답만 인정(수정 불가). 반환: (ok, error_message).

        - 비어 있거나 한글 음절(가~힣)이 아닌 문자·12글자 초과는 제출 자체를 거부한다(다시 입력 가능).
        - 한글 음절 단어는 일단 제출로 기록하고, 판정(초성 일치 + 사전 등록)은 라운드 종료 때 한다.
          -> 유효/사전에 없는 단어/초성 불일치가 모두 공개 화면에 표시된다.
        """
        if self.phase != "question" or self.current_game != "A":
            return False, "지금은 단어를 낼 수 없어요."
        if player.id in self.round_answers or player.answer is not None:
            return False, "이미 냈어요. 단어는 바꿀 수 없어요."
        q = self._stage()["question"]
        elapsed_ms = int((time.monotonic() - self.round_started_mono) * 1000)
        if elapsed_ms > self.round_duration_ms:
            return False, "시간이 끝났어요!"
        elapsed_ms = max(0, elapsed_ms)
        text = payload.get("text")
        if not isinstance(text, str):
            return False, "단어를 입력해 주세요."
        word, reason = judge_word(text, q["cho"], self._words)
        if reason == "empty":
            return False, "단어를 입력해 주세요."
        if reason == "non_hangul":
            return False, "한글로만 적어 주세요. (공백은 지워지고, 한글 음절만 쓸 수 있어요)"
        if reason == "too_long":
            return False, "단어는 %d글자까지 쓸 수 있어요." % WORD_MAX_LEN
        valid = reason is None
        record = {"text": word, "elapsed_ms": elapsed_ms, "valid": valid,
                  "reason": None if valid else reason}
        player.answer = {"text": word}
        self.round_answers[player.id] = record
        self._touch()
        return True, None

    # ------------------------------------------------------------ 종목 B: 흔들기 대결

    def _jump_public(self):
        cfg = self._jump
        return {
            "duration_ms": int(cfg["duration_ms"]),
            "countdown_s": int(cfg["countdown_s"]),
            "points_per_jump": int(cfg["points_per_jump"]),
            "first_place_bonus": int(cfg["first_place_bonus"]),
            "max_jumps_per_second": int(cfg["max_jumps_per_second"]),
            "round_window_ms": int(cfg["round_window_ms"]),
        }

    def jump_start(self, player: Player):
        """참가자가 '시작'을 누름: 이 참가자의 15초 시간창이 열린다."""
        if self.phase != "question" or self.current_game != "B":
            return False, "지금은 흔들기 대결을 시작할 수 없어요."
        jp = self._ensure_jump_entry(player)
        if jp is None:
            return False, "흔들기 대결 준비가 아직 안 됐어요."
        if jp["state"] == "jumping":
            return False, "이미 시작했어요!"
        if jp["state"] in ("finished", "failed"):
            return False, "이미 이번 판이 끝났어요."
        now = time.monotonic()
        dur = int(self._jump["duration_ms"]) / 1000.0
        # 시작한 뒤 15초를 다 채울 수 있을 때만 허용 (라운드 창이 먼저 닫히면 안 됨)
        if now + dur > self.round_deadline_mono + 0.25:
            return False, "시작할 시간이 부족해요. 다음 판에 도전해요!"
        jp["state"] = "jumping"
        jp["started_mono"] = now
        t_epoch = now_ms()
        jp["started_ms"] = t_epoch
        jp["deadline_ms"] = t_epoch + int(self._jump["duration_ms"])
        self._touch()
        return True, None

    def jump_finish(self, player: Player, count):
        """흔들기 기록 제출. 서버가 시간창과 초당 상한을 검증한다."""
        if self.phase != "question" or self.current_game != "B":
            return False, "지금은 기록을 낼 수 없어요."
        jp = self._ensure_jump_entry(player)
        if jp is None or jp["state"] == "none":
            return False, "먼저 ‘시작’을 눌러 주세요."
        if jp["state"] == "finished":
            return False, "이미 기록을 냈어요."
        if jp["state"] == "failed":
            return False, "이번 판은 기록할 수 없어요."
        if isinstance(count, bool) or not isinstance(count, int):
            return False, "기록이 올바르지 않아요."
        if count < 0:
            count = 0
        cfg = self._jump
        duration = int(cfg["duration_ms"])
        grace = int(cfg["finish_grace_ms"])
        rate = float(cfg["max_jumps_per_second"])
        now = time.monotonic()
        elapsed_ms = int((now - jp["started_mono"]) * 1000)
        raw = count
        effective_ms = min(max(elapsed_ms, 0), duration)
        cap = int(effective_ms * rate // 1000)     # 15초 × 10회/초 = 150회
        flags = []
        capped = False
        if elapsed_ms < int(cfg["min_valid_finish_ms"]):
            flags.append("early")                   # 15초를 채우기 전에 종료를 보냄
        if elapsed_ms > duration + grace:
            flags.append("late")                    # 시간창을 한참 넘겨 도착
        if count > cap:
            capped = True
            flags.append("capped")
            count = cap
        jp.update(state="finished", finished_mono=now, elapsed_ms=elapsed_ms, raw_count=raw,
                  count=int(count), capped=capped, flags=flags)
        self._touch()
        return True, None

    def jump_abort(self, player: Player, reason=None):
        """센서를 쓸 수 없는 참가자: 기록 없음(0점)으로 표시하고 다음 단계로 넘어갈 수 있게 한다."""
        if self.phase != "question" or self.current_game != "B":
            return False, "지금은 처리할 수 없어요."
        jp = self._ensure_jump_entry(player)
        if jp is None:
            return False, "흔들기 대결 준비가 아직 안 됐어요."
        if jp["state"] in ("finished", "failed"):
            return False, "이미 처리됐어요."
        allowed = {"unsupported", "permission_denied", "no_events", "no_sensor"}
        reason = reason if reason in allowed else "no_sensor"
        jp.update(state="failed", reason=reason, count=0, raw_count=0, capped=False,
                  flags=["sensor"], elapsed_ms=0)
        self._touch()
        return True, None

    # ------------------------------------------------------------ 라운드 종료/공개

    def all_connected_done(self) -> bool:
        connected = [p for p in self.players.values() if p.connected]
        if not connected or self.phase != "question":
            return False
        if self.current_game == "A":
            return all(p.id in self.round_answers for p in connected)
        return all(self.round_jumps.get(p.id, {}).get("state") in ("finished", "failed") for p in connected)

    def progress(self) -> dict:
        connected = sum(1 for p in self.players.values() if p.connected)
        if self.current_game == "A":
            return {"answered": len(self.round_answers), "total": len(self.players), "connected": connected}
        states = [jp.get("state") for jp in self.round_jumps.values()]
        return {"started": sum(1 for s in states if s in ("jumping", "finished")),
                "finished": states.count("finished"), "failed": states.count("failed"),
                "total": len(self.players), "connected": connected}

    def resolve_round(self) -> bool:
        """현재 라운드 점수를 확정하고 공개 단계로."""
        if self.phase != "question":
            return False
        stage = self._stage()
        game = stage["game"]
        self.phase = "reveal"
        if game == "A":
            q = stage["question"]
            dur = self.round_duration_ms
            cho = q["cho"]
            valid_words = Counter(rec["text"] for rec in self.round_answers.values() if rec["valid"])
            total_valid = sum(valid_words.values())
            ranked_words = sorted(valid_words.items(), key=lambda kv: (-kv[1], kv[0]))
            summary = {"game": "A", "cho": cho,
                       "valid_count": total_valid, "wrong_count": 0, "none_count": 0,
                       "cho_mismatch_count": 0, "not_in_dict_count": 0,
                       "solo_count": sum(1 for c in valid_words.values() if c == 1),
                       "word_kinds": len(valid_words),
                       "max_count": ranked_words[0][1] if ranked_words else 0,
                       "top_words": [{"rank": i, "word": w, "count": c,
                                      "score": overlap_score(c, total_valid)}
                                     for i, (w, c) in enumerate(ranked_words[:TOP_N], 1)]}
            for p in self.players.values():
                rec = self.round_answers.get(p.id)
                if rec is None:
                    summary["none_count"] += 1
                    p.last_result = {"game": "A", "status": "none", "gain": 0, "correct": False,
                                     "reason": "none", "count": 0, "total_valid": total_valid}
                    continue
                base = {"game": "A", "word": rec["text"], "word_cho": hangul_cho(rec["text"]),
                        "elapsed_ms": rec["elapsed_ms"], "total_valid": total_valid, "cho": cho}
                if rec["valid"]:
                    same = valid_words[rec["text"]]
                    gain = overlap_score(same, total_valid)
                    p.scores["A"] += gain
                    p.time_ms["A"] += min(rec["elapsed_ms"], dur)
                    p.hits["A"] += 1
                    p.last_result = dict(base, status="valid", correct=True, reason=None,
                                         count=same, gain=gain)
                else:
                    reason = rec["reason"] if rec["reason"] in ("cho_mismatch", "not_in_dict") else "not_in_dict"
                    summary["wrong_count"] += 1
                    if reason == "cho_mismatch":
                        summary["cho_mismatch_count"] += 1
                    else:
                        summary["not_in_dict_count"] += 1
                    p.last_result = dict(base, status="wrong", correct=False, reason=reason,
                                         count=0, gain=0)
        else:
            cfg = self._jump
            jumps = self.round_jumps
            finished = [p for p in self.players.values()
                        if jumps.get(p.id, {}).get("state") == "finished"]
            max_count = max((jumps[p.id]["count"] for p in finished), default=0)
            summary = {"game": "B", "max_count": max_count, "finished_count": len(finished),
                       "failed_count": 0, "none_count": 0, "capped_count": 0,
                       "bonus": int(cfg["first_place_bonus"]), "points_per_jump": int(cfg["points_per_jump"]),
                       "bonus_winners": []}
            for p in self.players.values():
                jp = jumps.get(p.id)
                state = jp.get("state") if jp else "none"
                if state in ("none", "jumping"):
                    # 시작하지 않았거나, 끝내지 못한 채 라운드가 닫힌 경우 → 기록 없음(0점)
                    summary["none_count"] += 1
                    p.last_result = {"game": "B", "status": "none", "count": 0, "gain": 0, "correct": False}
                elif state == "failed":
                    summary["failed_count"] += 1
                    p.last_result = {"game": "B", "status": "failed", "count": 0, "gain": 0, "correct": False,
                                     "reason": jp.get("reason")}
                else:
                    count = jp["count"]
                    is_first = count > 0 and count == max_count
                    bonus = int(cfg["first_place_bonus"]) if is_first else 0
                    gain = jump_score(count, cfg, is_first)
                    p.scores["B"] += gain
                    p.time_ms["B"] += min(jp["elapsed_ms"], int(cfg["duration_ms"]))
                    p.hits["B"] += count
                    if is_first:
                        summary["bonus_winners"].append(p.nickname)
                    if jp["capped"]:
                        summary["capped_count"] += 1
                    p.last_result = {"game": "B", "status": "finished", "count": count, "raw_count": jp["raw_count"],
                                     "gain": gain, "bonus": bonus, "correct": count > 0,
                                     "elapsed_ms": jp["elapsed_ms"], "capped": jp["capped"], "flags": list(jp["flags"])}
        self.round_summary = summary
        self._update_ranks()
        self._touch()
        return True

    def tick(self, now_mono=None):
        """타이머 스레드가 주기적으로 호출. 라운드/룰렛 연출이 끝났으면 결과를 공개하고 outbox 반환."""
        now_mono = time.monotonic() if now_mono is None else now_mono
        with self.lock:
            outbox = None
            r = self.roulette
            if r and r.get("status") == "spinning" and now_mono >= r["deadline_mono"]:
                self._finish_roulette()
                outbox = self.build_outbox("all")
            if self.phase == "question":
                if now_mono >= self.round_deadline_mono or self.all_connected_done():
                    self.resolve_round()
                    outbox = self.build_outbox("all")
            return outbox

    # ------------------------------------------------------------ 스냅샷

    def _top_list(self, limit=TOP_N):
        out = []
        for i, p in enumerate(self.ranked_players()[:limit], 1):
            res = p.last_result or {}
            item = {"rank": i, "nickname": p.nickname, "score": self.total_score(p),
                    "scores": dict(p.scores), "gain": int(res.get("gain", 0) or 0)}
            if res.get("game") == "B" and res.get("status") == "finished":
                item["count"] = res.get("count", 0)
                item["bonus"] = res.get("bonus", 0)
            out.append(item)
        return out

    def _public_question(self):
        q = self._stage()["question"]
        return {"game": "A", "id": q["id"], "cho": q["cho"]}

    def _full_question(self):
        # 힌트·정답이 없는 초성 문제이므로 공개 단계에서도 같은 정보만 준다.
        return self._public_question()

    def _reveal_view(self):
        r = self.round_summary
        out = {"game": r["game"], "top": self._top_list(TOP_N),
               "wrong_count": r.get("wrong_count"), "none_count": r.get("none_count")}
        if r["game"] == "A":
            out.update({"cho": r["cho"], "valid_count": r["valid_count"],
                        "solo_count": r["solo_count"], "word_kinds": r["word_kinds"],
                        "max_count": r["max_count"], "top_words": r["top_words"],
                        "cho_mismatch_count": r["cho_mismatch_count"],
                        "not_in_dict_count": r["not_in_dict_count"]})
        else:
            out.update({"max_count": r["max_count"], "finished_count": r["finished_count"],
                        "failed_count": r["failed_count"], "capped_count": r["capped_count"],
                        "bonus": r["bonus"], "points_per_jump": r["points_per_jump"],
                        "bonus_winners": r["bonus_winners"]})
        return out

    def _final_view(self):
        ranking = []
        for i, p in enumerate(self.ranked_players(), 1):
            ranking.append({"rank": i, "nickname": p.nickname, "score": self.total_score(p),
                            "scores": dict(p.scores), "hits": dict(p.hits),
                            "connected": p.connected})
        return {"ranking": ranking, "podium": ranking[:3], "games_played": list(self.config["games"]),
                "total_players": len(ranking)}

    def _roulette_history_view(self):
        return [{"order": h["order"], "nickname": h["nickname"], "prize": h["prize"], "at": h["at"]}
                for h in self.roulette_history]

    def _roulette_timing(self, r):
        offset = self._epoch_offset()
        return {"started_at": int(r["started_mono"] * 1000) + offset,
                "deadline": int(r["deadline_mono"] * 1000) + offset,
                "duration_ms": int(r.get("duration_ms") or ROULETTE_SPIN_MS)}

    def _roulette_host_view(self):
        """호스트용 룰렛 스냅샷. 도는 동안에는 target(멈출 자리)을 함께 줘 연출에 쓴다."""
        r = self.roulette
        if not r:
            return None
        players = self._roulette_players()
        won_ids = self._roulette_won_ids()
        exclude = bool(r.get("exclude_winners", True))
        participants = [{"nickname": p.nickname, "connected": p.connected, "won": p.id in won_ids}
                        for p in players]
        eligible = [p.nickname for p in players if not (exclude and p.id in won_ids)]
        out = {"status": r["status"], "prize": r.get("prize") or "",
               "exclude_winners": exclude,
               "duration_ms": int(r.get("duration_ms") or ROULETTE_SPIN_MS),
               "participants": participants, "eligible": eligible,
               "excluded_count": len(players) - len(eligible)}
        if r["status"] == "spinning":
            out.update(self._roulette_timing(r))
            out["pool"] = list(r["pool"])
            out["target"] = r["winner_nickname"]
            out["target_index"] = r["pool"].index(r["winner_nickname"])
        elif r["status"] == "result":
            out.update(self._roulette_timing(r))
            out["pool"] = list(r["pool"])
            out["winner"] = dict(r["winner"])
            out["target_index"] = r["pool"].index(r["winner"]["nickname"])
            out["order"] = r["order"]
        return out

    def _roulette_player_view(self, p: Player):
        """참가자용 룰렛 스냅샷. 도는 동안에는 당첨자를 절대 싣지 않는다."""
        r = self.roulette
        if not r:
            return None
        prize = r.get("prize") or ""
        if not prize and r["status"] != "open":
            prize = ROULETTE_DEFAULT_PRIZE
        out = {"status": r["status"], "prize": prize,
               "duration_ms": int(r.get("duration_ms") or ROULETTE_SPIN_MS)}
        if r["status"] == "spinning":
            out.update(self._roulette_timing(r))
            out["pool_count"] = len(r["pool"])
        elif r["status"] == "result":
            out["winner"] = {"nickname": r["winner"]["nickname"], "prize": r["winner"]["prize"]}
            out["is_winner"] = (p.id == r["winner_id"])
        return out

    def _common(self):
        return {
            "t": "state",
            "server_now": now_ms(),
            "code": self.code,
            "phase": self.phase,
            "player_count": len(self.players),
            "connected_count": sum(1 for p in self.players.values() if p.connected),
            "max_players": self.max_players,
            "game_titles": GAME_TITLES,
            "requires_phone": True,
            "scoring": {"overlap_base": OVERLAP_BASE, "overlap_bonus": OVERLAP_BONUS,
                        "word_max_len": WORD_MAX_LEN},
        }

    def host_view(self) -> dict:
        v = self._common()
        v["role"] = "host"
        v["config"] = {"games": list(self.config["games"]), "counts": dict(self.config["counts"])}
        v["pool"] = {"A": len(self._questions["questions"]), "B": 1}
        v["jump"] = self._jump_public()
        v["roulette"] = self._roulette_host_view()
        v["roulette_history"] = self._roulette_history_view()
        if self.phase == "lobby":
            v["players"] = [{"nickname": p.nickname, "connected": p.connected}
                            for p in sorted(self.players.values(), key=lambda x: x.join_seq)]
            v["defaults"] = {"games": ["A", "B"], "counts": {"A": min(DEFAULT_A_COUNT, len(self._questions["questions"]))}}
            return v
        v["total_rounds"] = len(self.stages)
        v["round_no"] = self._round_no()
        v["game"] = self.current_game
        v["round_in_game"] = self._round_in_game()
        v["rounds_in_game"] = self._rounds_in_game(self.current_game) if self.current_game else 0
        offset = self._epoch_offset()
        if self.phase == "question":
            v["started_at"] = int(self.round_started_mono * 1000) + offset
            v["deadline"] = int(self.round_deadline_mono * 1000) + offset
            v["duration_ms"] = self.round_duration_ms
            v["progress"] = self.progress()
            if self.current_game == "A":
                v["question"] = self._public_question()
            else:
                v["jump_round"] = True
        elif self.phase == "reveal":
            v["reveal"] = self._reveal_view()
            if self.current_game == "A":
                v["question"] = self._full_question()
            else:
                v["jump_round"] = True
            v["next_hint"] = self._peek_next()
        elif self.phase == "intro":
            v["next_game"] = "B"
            v["intro"] = {"game": "B", "title": GAME_TITLES["B"], "jump": self._jump_public()}
        elif self.phase == "final":
            v["final"] = self._final_view()
        return v

    def _peek_next(self):
        """다음 단계가 무엇인지 (버튼 문구용)."""
        nxt = self.stage_index + 1
        if nxt >= len(self.stages):
            return {"kind": "final"}
        g = self.stages[nxt]["game"]
        return {"kind": "intro" if g == "B" else "question", "game": g, "title": GAME_TITLES[g]}

    def player_view(self, p: Player) -> dict:
        v = self._common()
        v["role"] = "player"
        v["you"] = {"id": p.id, "nickname": p.nickname, "token": p.token}
        res = p.last_result or {}
        my = {"id": p.id, "nickname": p.nickname, "token": p.token,
              "score": self.total_score(p), "scores": dict(p.scores),
              "rank": p.rank, "prev_rank": p.prev_rank, "total_players": len(self.players),
              "hits": dict(p.hits), "jump": self._my_jump(p),
              "answered": p.answer is not None,
              "text": (p.answer or {}).get("text")}
        if self.phase == "reveal":
            my["result"] = res
            my["gain"] = int(res.get("gain", 0) or 0)
        v["my"] = my
        if self.roulette is not None:
            v["roulette"] = self._roulette_player_view(p)
        if self.phase == "lobby":
            v["intro_text"] = "호스트가 시작하면 화면에 문제가 떠요!"
            return v
        v["total_rounds"] = len(self.stages)
        v["round_no"] = self._round_no()
        v["game"] = self.current_game
        v["round_in_game"] = self._round_in_game()
        v["rounds_in_game"] = self._rounds_in_game(self.current_game) if self.current_game else 0
        offset = self._epoch_offset()
        if self.phase == "question":
            v["started_at"] = int(self.round_started_mono * 1000) + offset
            v["deadline"] = int(self.round_deadline_mono * 1000) + offset
            v["duration_ms"] = self.round_duration_ms
            if self.current_game == "A":
                v["question"] = self._public_question()
                v["my"]["answered"] = p.answer is not None
            else:
                v["jump"] = self._jump_public()
                v["jump_round"] = True
                jp = self.round_jumps.get(p.id) or {"state": "none"}
                v["my"]["jump"] = self._my_jump(p)
        elif self.phase == "reveal":
            v["reveal"] = self._reveal_view()
            if self.current_game == "A":
                v["question"] = self._public_question()
            else:
                v["jump"] = self._jump_public()
                v["jump_round"] = True
            v["next_hint"] = self._peek_next()
        elif self.phase == "intro":
            v["next_game"] = "B"
            v["intro"] = {"game": "B", "title": GAME_TITLES["B"], "jump": self._jump_public()}
        elif self.phase == "final":
            fv = self._final_view()
            v["final"] = {"ranking": fv["ranking"], "podium": fv["podium"],
                          "games_played": fv["games_played"], "total_players": fv["total_players"],
                          "my_rank": p.rank, "winner": fv["podium"][0] if fv["podium"] else None}
        return v

    def _my_jump(self, p: Player):
        if self.current_game != "B" or self.phase not in ("question", "reveal"):
            return None
        jp = self.round_jumps.get(p.id)
        if not jp:
            return None
        out = {"state": jp.get("state", "none")}
        if jp.get("state") == "jumping":
            out["started_at"] = int(jp["started_ms"])
            out["deadline"] = int(jp["deadline_ms"])
        # "finished" 전의 "jumping" 상태에서도 경과 시간을 계산할 수 있게 같은 기준 시각을 준다
        if jp.get("state") == "finished":
            out.update({"count": jp.get("count"), "capped": bool(jp.get("capped")),
                        "raw_count": jp.get("raw_count")})
        if jp.get("state") == "failed":
            out["reason"] = jp.get("reason")
        return out

    # ------------------------------------------------------------ outbox

    @staticmethod
    def _dumps(obj) -> str:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

    def build_outbox(self, targets="all", player: Player = None):
        """보낼 메시지 목록 [(Client, json_text)]. 락 안에서 호출해도 되고 밖에서 보내면 된다."""
        out = []
        if targets in ("all", "host") and self.host_client is not None:
            if self.host_client.alive:
                out.append((self.host_client, self._dumps(self.host_view())))
        if targets == "all":
            for p in self.players.values():
                if p.client is not None and p.client.alive:
                    out.append((p.client, self._dumps(self.player_view(p))))
        elif targets == "player" and player is not None and player.client is not None and player.client.alive:
            out.append((player.client, self._dumps(self.player_view(player))))
        elif targets == "host_player" and player is not None:
            if self.host_client is not None and self.host_client.alive:
                out.append((self.host_client, self._dumps(self.host_view())))
            if player.client is not None and player.client.alive:
                out.append((player.client, self._dumps(self.player_view(player))))
        return out
