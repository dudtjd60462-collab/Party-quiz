# -*- coding: utf-8 -*-
"""단위 테스트 — 초성·단어 사전 판정, 겹침(텔레파시) 점수, 동점 처리, 데이터 검증, 방 상태 기계(퀴즈·흔들기·합산)

실행:  cd game/party-quiz && python3 -m unittest tests.test_unit -v
"""
import json
import os
import random
import sys
import time
import unittest
from collections import defaultdict

from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import engine  # noqa: E402
from engine import (Client, Room, clean_nickname, generate_code, hangul_cho, is_valid_code,  # noqa: E402
                    judge_word, jump_score, normalize_word, overlap_score)

WORDS = engine.load_words()
QUESTIONS = engine.load_questions(words=WORDS)
JUMP = engine.load_jump()

_CHOSUNG = list("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")
_VOWELS = list("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")

# 초성별 사전 단어 목록 (테스트 답안 고르기용)
CHO_INDEX = defaultdict(list)
for _w in WORDS:
    if 2 <= len(_w) <= 3:
        CHO_INDEX[hangul_cho(_w)].append(_w)


def valid_words(cho, n=3):
    ws = sorted(CHO_INDEX[cho])
    assert len(ws) >= n, (cho, len(ws))
    return ws[:n]


def nonsense_for_cho(cho, words=WORDS):
    """주어진 초성과는 맞지만 사전에 없는 가짜 단어 (예: ㄱㅇㅇ -> '가아아' 계열)."""
    idx = [_CHOSUNG.index(ch) for ch in cho]
    for v in _VOWELS:
        vi = _VOWELS.index(v)
        w = "".join(chr(0xAC00 + i * 588 + vi * 28) for i in idx)
        if w not in words:
            return w
    raise AssertionError("가짜 단어를 만들지 못했어요: " + cho)


def wrong_cho_word(cho):
    """초성이 다른, 사전에 있는 단어 (길이는 같게)."""
    for cand in ("고양이", "강아지", "바나나", "다람쥐", "자동차", "사과", "학교", "우산"):
        if len(cand) == len(cho) and hangul_cho(cand) != cho and cand in WORDS:
            return cand
    for w in WORDS:
        if len(w) == len(cho) and hangul_cho(w) != cho:
            return w
    raise AssertionError("다른 초성 단어를 찾지 못했어요: " + cho)


class FakeWS:
    """WebSocket 대신 전송된 문자열만 모아 두는 가짜 연결."""

    def __init__(self):
        self.sent = []
        self.closed = False

    def send(self, text):
        self.sent.append(text)

    def close(self, *a, **k):
        self.closed = True

    def last(self):
        return json.loads(self.sent[-1])

    def states(self):
        out = []
        for s in self.sent:
            m = json.loads(s)
            if m.get("t") == "state":
                out.append(m)
        return out


def make_room(max_players=60, seed=1, jump=None, questions=None):
    return Room("ABC234", "host-secret", max_players=max_players,
                questions=questions or QUESTIONS, jump=jump or JUMP,
                rng=random.Random(seed), words=WORDS)


def room_with_chos(chos, seed=1):
    """초성을 지정한 테스트용 방 (questions 풀 대신 지정 초성만 사용)."""
    q = {"default_time_limit_ms": 20000,
         "questions": [{"id": "c%02d" % (i + 1), "cho": c} for i, c in enumerate(chos)]}
    return Room("ABC234", "host-secret", questions=q, jump=JUMP,
                rng=random.Random(seed), words=WORDS)


def join(room, nickname):
    client = Client(FakeWS(), kind="player")
    p, code, msg = room.join_player(client, nickname)
    assert p is not None, (code, msg)
    return p, client


class DataTests(unittest.TestCase):
    def test_question_pool_size_and_fields(self):
        qs = QUESTIONS["questions"]
        self.assertGreaterEqual(len(qs), 30)
        self.assertEqual(QUESTIONS["default_time_limit_ms"], 20000)   # 초성 퀴즈 20초
        self.assertEqual(len({q["id"] for q in qs}), len(qs))
        self.assertEqual(len({q["cho"] for q in qs}), len(qs))
        for q in qs:
            self.assertEqual(set(q.keys()), {"id", "cho"})          # 힌트·4지선다 없이 초성만
            self.assertIn(len(q["cho"]), (2, 3))                      # 2~3글자 초성
            self.assertTrue(all(ch in _CHOSUNG for ch in q["cho"]))
            # 여러 단어를 떠올릴 수 있는 초성 (사전에 여러 단어 존재)
            self.assertGreaterEqual(len(CHO_INDEX[q["cho"]]), 5, q["cho"])
        self.assertGreaterEqual(len(CHO_INDEX["ㄱㅇㅇ"]), 50)

    def test_validate_questions_rejects_wrong_cho(self):
        bad = json.loads(json.dumps(QUESTIONS))
        bad["questions"][0]["cho"] = "ㅉㅉㅉㅉ"                      # 4글자 초성
        with self.assertRaises(ValueError) as cm:
            engine.validate_questions(bad, WORDS)
        self.assertIn("초성", str(cm.exception))
        bad2 = json.loads(json.dumps(QUESTIONS))
        bad2["questions"][0]["cho"] = "ㅏㅏ"                          # 초성이 아닌 모음
        with self.assertRaises(ValueError):
            engine.validate_questions(bad2, WORDS)
        bad3 = json.loads(json.dumps(QUESTIONS))
        bad3["questions"][0]["cho"] = "ㅅ"                            # 1글자 초성
        with self.assertRaises(ValueError):
            engine.validate_questions(bad3, WORDS)

    def test_validate_questions_rejects_duplicates(self):
        bad = json.loads(json.dumps(QUESTIONS))
        bad["questions"][1]["cho"] = bad["questions"][0]["cho"]
        with self.assertRaises(ValueError) as cm:
            engine.validate_questions(bad, WORDS)
        self.assertIn("중복", str(cm.exception))
        bad2 = json.loads(json.dumps(QUESTIONS))
        bad2["questions"][1]["id"] = bad2["questions"][0]["id"]
        with self.assertRaises(ValueError):
            engine.validate_questions(bad2, WORDS)

    def test_validate_questions_rejects_hint_or_choice_fields(self):
        bad = json.loads(json.dumps(QUESTIONS))
        bad["questions"][0]["hint"] = "야옹 하고 우는 동물"
        with self.assertRaises(ValueError):
            engine.validate_questions(bad, WORDS)
        bad2 = json.loads(json.dumps(QUESTIONS))
        bad2["questions"][0]["choices"] = ["가", "나", "다", "라"]
        with self.assertRaises(ValueError):
            engine.validate_questions(bad2, WORDS)

    def test_validate_questions_requires_min_count_and_dictionary_words(self):
        bad = json.loads(json.dumps(QUESTIONS))
        bad["questions"] = bad["questions"][:10]
        with self.assertRaises(ValueError):
            engine.validate_questions(bad, WORDS)
        # 사전에 단어가 거의 없는 초성 (ㄲㅆ 등)
        bad2 = json.loads(json.dumps(QUESTIONS))
        bad2["questions"][0]["cho"] = "ㄹㅆ"
        with self.assertRaises(ValueError) as cm:
            engine.validate_questions(bad2, WORDS)
        self.assertIn("사전", str(cm.exception))

    def test_dictionary_file(self):
        size = os.path.getsize(engine.WORDS_PATH)
        self.assertGreaterEqual(size, 1_000_000)       # 1MB 이상
        self.assertLessEqual(size, 3_000_000)          # 3MB 이내
        self.assertGreater(len(WORDS), 150_000)
        self.assertIsInstance(WORDS, set)
        for w in ("고양이", "가오리", "구렁이", "사과", "시간", "학교", "사랑", "한국", "자동차", "지우개", "바나나", "다람쥐", "거북이", "물고기"):
            self.assertIn(w, WORDS)
        for w in ("고영이", "가아아", "강야지"):
            self.assertNotIn(w, WORDS)
        for w in list(WORDS)[:2000]:
            self.assertIn(len(w), (2, 3))
            self.assertTrue(all("가" <= ch <= "힣" for ch in w))

    def test_jump_config(self):
        self.assertEqual(JUMP["duration_ms"], 15000)   # 흔들기 15초
        self.assertEqual(QUESTIONS["default_time_limit_ms"], 20000)   # 초성 20초
        self.assertEqual(JUMP["max_jumps_per_second"], 10)
        self.assertGreater(JUMP["round_window_ms"], JUMP["duration_ms"])
        bad = dict(JUMP, max_jumps_per_second=0)
        with self.assertRaises(ValueError):
            engine.validate_jump(bad)


class WordJudgeTests(unittest.TestCase):
    def test_hangul_cho_extract(self):
        self.assertEqual(hangul_cho("고양이"), "ㄱㅇㅇ")
        self.assertEqual(hangul_cho("가오리"), "ㄱㅇㄹ")
        self.assertEqual(hangul_cho("고아원"), "ㄱㅇㅇ")
        self.assertEqual(hangul_cho("구렁이"), "ㄱㄹㅇ")
        self.assertEqual(hangul_cho("사과"), "ㅅㄱ")
        self.assertEqual(hangul_cho("달팽이"), "ㄷㅍㅇ")
        self.assertNotEqual(hangul_cho("강아지"), "ㄱㅇㅇ")
        self.assertEqual(hangul_cho("강아지"), "ㄱㅇㅈ")

    def test_normalize_word(self):
        self.assertEqual(normalize_word(" 고 양 이 "), "고양이")
        self.assertEqual(normalize_word("가\t오\n리"), "가오리")
        self.assertEqual(normalize_word(""), "")
        self.assertEqual(normalize_word(None), "")
        self.assertEqual(normalize_word("고양이!"), "고양이!")

    def test_judge_valid_word(self):
        self.assertEqual(judge_word("고양이", "ㄱㅇㅇ", WORDS), ("고양이", None))
        self.assertEqual(judge_word(" 고 아 원 ", "ㄱㅇㅇ", WORDS), ("고아원", None))
        self.assertEqual(judge_word("사과", "ㅅㄱ", WORDS), ("사과", None))

    def test_judge_cho_mismatch_even_if_real_word(self):
        self.assertEqual(judge_word("강아지", "ㄱㅇㅇ", WORDS), ("강아지", "cho_mismatch"))
        self.assertEqual(judge_word("사과", "ㄱㅇㅇ", WORDS), ("사과", "cho_mismatch"))

    def test_judge_not_in_dictionary(self):
        fake = nonsense_for_cho("ㄱㅇㅇ")
        self.assertEqual(hangul_cho(fake), "ㄱㅇㅇ")
        self.assertEqual(judge_word(fake, "ㄱㅇㅇ", WORDS), (fake, "not_in_dict"))
        # '고영이' 는 초성은 맞지만 사전에 없는 말 -> 오답
        self.assertEqual(judge_word("고영이", "ㄱㅇㅇ", WORDS), ("고영이", "not_in_dict"))

    def test_judge_rejects_non_hangul_and_too_long(self):
        self.assertEqual(judge_word("cat", "ㄱㅇㅇ", WORDS)[1], "non_hangul")
        self.assertEqual(judge_word("고양이!", "ㄱㅇㅇ", WORDS)[1], "non_hangul")
        self.assertEqual(judge_word("123", "ㄱㅇㅇ", WORDS)[1], "non_hangul")
        self.assertEqual(judge_word("ㄱㅇㅇ", "ㄱㅇㅇ", WORDS)[1], "non_hangul")
        self.assertEqual(judge_word("   ", "ㄱㅇㅇ", WORDS)[1], "empty")
        self.assertEqual(judge_word("가" * 13, "ㄱㅇㅇ", WORDS)[1], "too_long")


class ScoringTests(unittest.TestCase):
    def test_overlap_solo_and_consensus(self):
        # 혼자 다른 단어: 300점 (유효 응답자가 혼자여도 300점)
        self.assertEqual(overlap_score(1, 1), 300)
        self.assertEqual(overlap_score(1, 4), 300)
        self.assertEqual(overlap_score(1, 10), 300)
        self.assertEqual(overlap_score(1, 50), 300)
        # 전원 같은 단어: 1,000점
        for total in (2, 3, 4, 10, 50):
            self.assertEqual(overlap_score(total, total), 1000)

    def test_overlap_2_and_3_of_4(self):
        # 4명 중: 2명 겹침 533점, 3명 겹침 767점 (겹칠수록 고득점)
        self.assertEqual(overlap_score(2, 4), 533)
        self.assertEqual(overlap_score(3, 4), 767)
        self.assertEqual(overlap_score(2, 4), 300 + int(700 * 1 / 3 + 0.5))
        self.assertEqual(overlap_score(3, 4), 300 + int(700 * 2 / 3 + 0.5))
        self.assertLess(overlap_score(1, 4), overlap_score(2, 4))
        self.assertLess(overlap_score(2, 4), overlap_score(3, 4))
        self.assertLess(overlap_score(3, 4), overlap_score(4, 4))

    def test_overlap_monotonic_increasing_with_count(self):
        for total in (4, 10, 50):
            prev = -1
            for n in range(1, total + 1):
                s = overlap_score(n, total)
                self.assertGreater(s, prev, (total, n, s))
                self.assertGreaterEqual(s, 300)
                self.assertLessEqual(s, 1000)
                prev = s
            self.assertEqual(overlap_score(1, total), 300)
            self.assertEqual(overlap_score(total, total), 1000)

    def test_overlap_large_group_values(self):
        self.assertEqual(overlap_score(8, 10), 844)     # 10명 중 8명 겹침 (예시)
        self.assertEqual(overlap_score(2, 10), 378)
        self.assertEqual(overlap_score(25, 50), 643)
        self.assertEqual(overlap_score(10, 50), 429)

    def test_overlap_zero_cases(self):
        self.assertEqual(overlap_score(0, 10), 0)
        self.assertEqual(overlap_score(1, 0), 0)
        self.assertEqual(overlap_score(-1, 5), 0)

    def test_jump_score(self):
        self.assertEqual(jump_score(0, JUMP), 0)
        self.assertEqual(jump_score(30, JUMP), 30 * 50)
        self.assertEqual(jump_score(30, JUMP, is_first=True), 30 * 50 + 500)
        self.assertEqual(jump_score(150, JUMP, is_first=True), 150 * 50 + 500)
        self.assertEqual(jump_score(30, JUMP, is_first=True), 30 * JUMP["points_per_jump"] + JUMP["first_place_bonus"])

    def test_clean_nickname(self):
        self.assertEqual(clean_nickname("  민수  "), ("민수", None))
        self.assertEqual(clean_nickname("김 민수"), ("김 민수", None))
        self.assertEqual(clean_nickname("   ")[0], None)
        self.assertEqual(clean_nickname("가" * 13)[0], None)
        self.assertEqual(clean_nickname("민\u200b수")[0], "민수")     # 제로폭 문자 제거
        self.assertEqual(clean_nickname("가" * 12)[0], "가" * 12)

    def test_room_code(self):
        seen = set()
        for _ in range(500):
            c = generate_code()
            self.assertTrue(is_valid_code(c))
            self.assertEqual(len(c), 6)
            for bad in "ILO01":
                self.assertNotIn(bad, c)
            seen.add(c)
        self.assertGreater(len(seen), 490)
        self.assertFalse(is_valid_code("abc234"))
        self.assertFalse(is_valid_code("ABC23"))
        self.assertFalse(is_valid_code("ABC01O"))


class RankingTests(unittest.TestCase):
    def test_tie_break_score_then_time_then_join_order(self):
        r = make_room()
        p1, _ = join(r, "가")   # join 0
        p2, _ = join(r, "나")   # join 1
        p3, _ = join(r, "다")   # join 2
        p4, _ = join(r, "라")   # join 3
        p1.scores["A"] = 2000; p1.time_ms["A"] = 5000   # 동점인데 느림 → 맨 뒤
        p2.scores["A"] = 2000; p2.time_ms["A"] = 3000   # p3 과 완전 동점 → 먼저 입장(p2)이 위
        p3.scores["A"] = 2000; p3.time_ms["A"] = 3000
        p4.scores["A"] = 2500; p4.time_ms["A"] = 9000   # 점수가 높으면 시간과 무관하게 1위
        r._update_ranks()
        self.assertEqual([p.nickname for p in r.ranked_players()], ["라", "나", "다", "가"])
        self.assertEqual([p4.rank, p2.rank, p3.rank, p1.rank], [1, 2, 3, 4])

    def test_tie_break_exact(self):
        r = make_room()
        a, _ = join(r, "가")   # join 0
        b, _ = join(r, "나")   # join 1
        c, _ = join(r, "다")   # join 2
        a.scores["A"] = 1000; a.time_ms["A"] = 1500
        b.scores["A"] = 1000; b.time_ms["A"] = 1000
        c.scores["A"] = 1000; c.time_ms["A"] = 1000
        r._update_ranks()
        self.assertEqual([p.nickname for p in r.ranked_players()], ["나", "다", "가"])
        self.assertEqual([b.rank, c.rank, a.rank], [1, 2, 3])

    def test_combined_score_ranking(self):
        r = make_room()
        a, _ = join(r, "가")
        b, _ = join(r, "나")
        a.scores = {"A": 3000, "B": 1500}; a.time_ms = {"A": 4000, "B": 15000}
        b.scores = {"A": 2000, "B": 3900}; b.time_ms = {"A": 3000, "B": 15000}
        r._update_ranks()
        self.assertEqual(r.total_score(a), 4500)
        self.assertEqual(r.total_score(b), 5900)
        self.assertEqual([p.nickname for p in r.ranked_players()], ["나", "가"])
        self.assertEqual(a.rank, 2)


class RoomQuizTests(unittest.TestCase):
    def _room_started(self, n_players=3, a_count=2, seed=3):
        r = make_room(seed=seed)
        self.assertTrue(r.attach_host(Client(FakeWS()), "host-secret"))
        players = [join(r, n) for n in ["가", "나", "다", "라", "마"][:n_players]]
        ok, err = r.start(["A"], {"A": a_count})
        self.assertTrue(ok, err)
        return r, players

    def test_start_requires_player_and_game(self):
        r = make_room()
        ok, err = r.start(["A"], {"A": 5})
        self.assertFalse(ok)
        self.assertIn("참가자", err)
        join(r, "가")
        ok, err = r.start([], {})
        self.assertFalse(ok)
        self.assertIn("종목", err)
        ok, err = r.start(["A"], {"A": 9999})
        self.assertTrue(ok)
        self.assertEqual(r.config["counts"]["A"], len(QUESTIONS["questions"]))   # 상한 처리

    def test_question_phase_only_shows_cho(self):
        r, players = self._room_started()
        p, client = players[0]
        v = r.player_view(p)
        self.assertEqual(v["phase"], "question")
        q = r._stage()["question"]
        self.assertEqual(v["question"], {"game": "A", "id": q["id"], "cho": q["cho"]})
        for forbidden in ("hint", "choices", "answers", "answer_text", "answer_index", "mode"):
            self.assertNotIn(forbidden, v["question"])
        h = r.host_view()
        self.assertEqual(h["question"]["cho"], q["cho"])
        self.assertNotIn("hint", h["question"])
        self.assertEqual(v["deadline"] - v["started_at"], 20000)

    def test_overlap_scoring_3_players(self):
        # ㄱㅇㅇ: p1 고양이, p2 고양이, p3 금요일 -> 유효 3명 중 2명 겹침 650점, 혼자 300점
        r = room_with_chos(["ㄱㅇㅇ"])
        (p1, _), (p2, _), (p3, _) = join(r, "가"), join(r, "나"), join(r, "다")
        ok, err = r.start(["A"], {"A": 1})
        self.assertTrue(ok, err)
        self.assertEqual(r._stage()["question"]["cho"], "ㄱㅇㅇ")
        self.assertTrue(r.submit_answer(p1, {"text": "고양이"})[0])
        self.assertTrue(r.submit_answer(p2, {"text": "고 양 이"})[0])   # 공백 제거 -> 같은 단어
        self.assertTrue(r.submit_answer(p3, {"text": "금요일"})[0])
        self.assertTrue(r.all_connected_done())
        self.assertTrue(r.resolve_round())
        self.assertEqual(r.phase, "reveal")
        # 응답 시간(동점 처리용): p1 3000ms, p2 1000ms
        # (실제 경과는 짧지만 여기선 점수·구조 확인용)
        self.assertEqual(overlap_score(2, 3), 300 + int(700 * 1 / 2 + 0.5))
        s = r.round_summary
        self.assertEqual(s["valid_count"], 3)
        self.assertEqual(s["wrong_count"], 0)
        self.assertEqual(s["none_count"], 0)
        self.assertEqual(s["solo_count"], 1)
        self.assertEqual(s["word_kinds"], 2)
        self.assertEqual(s["max_count"], 2)
        self.assertEqual(s["top_words"][0]["word"], "고양이")
        self.assertEqual(s["top_words"][0]["count"], 2)
        self.assertEqual(s["top_words"][0]["score"], 650)
        self.assertEqual(s["top_words"][1]["word"], "금요일")
        self.assertEqual(s["top_words"][1]["score"], 300)
        gain2 = s["top_words"][0]["score"]
        self.assertEqual(p1.scores["A"], gain2)
        self.assertEqual(p2.scores["A"], gain2)
        self.assertEqual(p3.scores["A"], 300)
        self.assertEqual(p1.hits["A"], 1)
        self.assertEqual(p3.time_ms["A"], r.round_answers[p3.id]["elapsed_ms"])
        v1 = r.player_view(p1)
        res1 = v1["my"]["result"]
        self.assertEqual(res1["status"], "valid")
        self.assertEqual(res1["word"], "고양이")
        self.assertEqual(res1["count"], 2)
        self.assertEqual(res1["total_valid"], 3)
        self.assertEqual(res1["gain"], gain2)
        v3 = r.player_view(p3)
        self.assertEqual(v3["my"]["result"]["count"], 1)
        self.assertEqual(v3["my"]["result"]["gain"], 300)
        self.assertEqual(v1["reveal"]["top_words"][0]["word"], "고양이")
        self.assertEqual(v1["reveal"]["solo_count"], 1)

    def test_everyone_same_word_1000(self):
        r = room_with_chos(["ㅅㄱ"])
        (p1, _), (p2, _), (p3, _), (p4, _) = [join(r, n) for n in ("가", "나", "다", "라")]
        r.start(["A"], {"A": 1})
        for p in (p1, p2, p3, p4):
            self.assertTrue(r.submit_answer(p, {"text": "사과"})[0])
        self.assertTrue(r.resolve_round())
        for p in (p1, p2, p3, p4):
            self.assertEqual(p.scores["A"], 1000)
            self.assertEqual(r.player_view(p)["my"]["result"]["count"], 4)
        self.assertEqual(r.round_summary["solo_count"], 0)
        self.assertEqual(r.round_summary["max_count"], 4)

    def test_wrong_not_in_dict_and_cho_mismatch_get_zero(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        (p1, _), (p2, _), (p3, _), (p4, _) = [join(r, n) for n in ("가", "나", "다", "라")]
        r.start(["A"], {"A": 1})
        fake = nonsense_for_cho("ㄱㅇㅇ")
        other = wrong_cho_word("ㄱㅇㅇ")
        self.assertNotEqual(hangul_cho(other), "ㄱㅇㅇ")
        self.assertTrue(r.submit_answer(p1, {"text": "고양이"})[0])
        self.assertTrue(r.submit_answer(p2, {"text": fake})[0])      # 초성은 맞지만 사전에 없음
        self.assertTrue(r.submit_answer(p3, {"text": other})[0])     # 초성 불일치
        # p4 미제출
        self.assertTrue(r.resolve_round())
        s = r.round_summary
        self.assertEqual(s["valid_count"], 1)
        self.assertEqual(s["wrong_count"], 2)
        self.assertEqual(s["not_in_dict_count"], 1)
        self.assertEqual(s["cho_mismatch_count"], 1)
        self.assertEqual(s["none_count"], 1)
        self.assertEqual(s["solo_count"], 1)
        self.assertEqual(p1.scores["A"], 300)       # 유효 응답자가 1명뿐이면 300점
        self.assertEqual(p2.scores["A"], 0)
        self.assertEqual(p3.scores["A"], 0)
        self.assertEqual(p4.scores["A"], 0)
        r2 = r.player_view(p2)["my"]["result"]
        self.assertEqual(r2["status"], "wrong")
        self.assertEqual(r2["reason"], "not_in_dict")
        self.assertEqual(r2["word"], fake)
        self.assertEqual(r2["gain"], 0)
        r3 = r.player_view(p3)["my"]["result"]
        self.assertEqual(r3["status"], "wrong")
        self.assertEqual(r3["reason"], "cho_mismatch")
        self.assertEqual(r3["word_cho"], hangul_cho(other))
        r4 = r.player_view(p4)["my"]["result"]
        self.assertEqual(r4["status"], "none")
        self.assertEqual(r4["gain"], 0)

    def test_submit_rejects_invalid_input_without_consuming(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        p, _ = join(r, "가")
        r.start(["A"], {"A": 1})
        self.assertFalse(r.submit_answer(p, {"text": "   "})[0])
        self.assertFalse(r.submit_answer(p, {"text": "cat"})[0])
        self.assertFalse(r.submit_answer(p, {"text": "고양이!"})[0])
        self.assertFalse(r.submit_answer(p, {"text": "가" * 13})[0])
        self.assertFalse(r.submit_answer(p, {"choice": 1})[0])       # 4지선다 없음
        self.assertEqual(len(r.round_answers), 0)
        ok, err = r.submit_answer(p, {"text": "고양이"})
        self.assertTrue(ok, err)
        ok, err = r.submit_answer(p, {"text": "가오리"})
        self.assertFalse(ok)
        self.assertIn("이미", err)
        self.assertEqual(r.round_answers[p.id]["text"], "고양이")     # 수정 불가

    def test_late_answer_rejected(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        p, _ = join(r, "가")
        r.start(["A"], {"A": 1})
        r.round_started_mono -= 21.0       # 제한시간 20초 초과
        ok, err = r.submit_answer(p, {"text": "고양이"})
        self.assertFalse(ok)
        self.assertIn("시간", err)

    def test_answer_after_reveal_rejected(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        p1, _ = join(r, "가")
        join(r, "나")
        r.start(["A"], {"A": 1})
        r.resolve_round()
        self.assertFalse(r.submit_answer(p1, {"text": "고양이"})[0])

    def test_timeout_auto_reveal(self):
        r, players = self._room_started(n_players=2, a_count=1)
        self.assertIsNone(r.tick(r.round_deadline_mono - 0.01))
        self.assertEqual(r.phase, "question")
        out = r.tick(r.round_deadline_mono + 0.001)
        self.assertIsNotNone(out)
        self.assertEqual(r.phase, "reveal")
        self.assertEqual(r.round_summary["none_count"], 2)
        self.assertEqual(r.round_summary["valid_count"], 0)
        self.assertEqual(r.round_summary["top_words"], [])
        for p, _ in players:
            self.assertEqual(p.scores["A"], 0)
            self.assertEqual(r.player_view(p)["my"]["result"]["status"], "none")
        msgs = [json.loads(t) for _, t in out]
        self.assertTrue(all(m["t"] == "state" for m in msgs))
        self.assertTrue(any(m["role"] == "host" and m["phase"] == "reveal" for m in msgs))
        self.assertTrue(any(m["role"] == "player" and m["phase"] == "reveal" for m in msgs))

    def test_all_connected_answered_auto_reveal(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        (p1, _), (p2, _) = join(r, "가"), join(r, "나")
        r.start(["A"], {"A": 1})
        r.submit_answer(p1, {"text": "고양이"})
        self.assertIsNone(r.tick())
        self.assertEqual(r.phase, "question")
        r.submit_answer(p2, {"text": "금요일"})
        self.assertTrue(r.all_connected_done())
        out = r.tick()
        self.assertEqual(r.phase, "reveal")
        self.assertTrue(out)
        self.assertEqual(p1.scores["A"], 300)
        self.assertEqual(p2.scores["A"], 300)

    def test_disconnected_player_does_not_block(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        (p1, _), (p2, c2) = join(r, "가"), join(r, "나")
        r.start(["A"], {"A": 1})
        r.submit_answer(p1, {"text": "고양이"})
        r.detach(c2)                       # p2 끊김
        self.assertTrue(r.all_connected_done())
        r.tick()
        self.assertEqual(r.phase, "reveal")

    def test_same_word_with_spaces_counts_as_one(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        (p1, _), (p2, _) = join(r, "가"), join(r, "나")
        r.start(["A"], {"A": 1})
        self.assertTrue(r.submit_answer(p1, {"text": "고양이"})[0])
        self.assertTrue(r.submit_answer(p2, {"text": " 고 양 이 "})[0])
        self.assertTrue(r.resolve_round())
        self.assertEqual(r.round_summary["max_count"], 2)
        self.assertEqual(p1.scores["A"], 1000)
        self.assertEqual(p2.scores["A"], 1000)

    def test_skip_discards_round_and_advances(self):
        r, players = self._room_started(n_players=2, a_count=2)
        p1, _ = players[0]
        r.submit_answer(p1, {"text": "고양이"})
        ok, err = r.host_skip(r._round_no())
        self.assertTrue(ok, err)
        self.assertEqual(r.phase, "question")
        self.assertEqual(r._round_no(), 2)
        self.assertEqual(p1.scores["A"], 0)          # 건너뛴 라운드는 점수 없음
        ok, _ = r.host_skip(r._round_no())
        self.assertEqual(r.phase, "final")
        self.assertEqual(p1.scores["A"], 0)

    def test_host_round_guard(self):
        r, players = self._room_started(n_players=1, a_count=2)
        ok, err = r.host_next(99)
        self.assertFalse(ok)
        ok, _ = r.host_reveal(99)
        self.assertFalse(ok)
        self.assertEqual(r.phase, "question")

    def test_end_keeps_scores_and_restart_resets(self):
        r = room_with_chos(["ㄱㅇㅇ"])
        (p1, c1), (p2, c2) = join(r, "가"), join(r, "나")
        r.start(["A"], {"A": 1})
        r.submit_answer(p1, {"text": "고양이"})
        r.submit_answer(p2, {"text": "고양이"})
        r.resolve_round()
        gain = p1.scores["A"]
        self.assertEqual(gain, 1000)
        ok, err = r.host_end(r._round_no())
        self.assertTrue(ok, err)
        self.assertEqual(r.phase, "final")
        self.assertEqual(p1.scores["A"], gain)
        self.assertEqual(r.host_view()["final"]["podium"][0]["nickname"], p1.nickname)
        ok, err = r.host_restart()
        self.assertTrue(ok, err)
        self.assertEqual(r.phase, "lobby")
        self.assertEqual(p1.scores["A"], 0)
        self.assertEqual(r.total_score(p1), 0)
        ok, err = r.start(["A"], {"A": 1})
        self.assertTrue(ok, err)

    def test_host_views_progress(self):
        r, players = self._room_started(n_players=2, a_count=1)
        h = r.host_view()
        self.assertEqual(h["progress"]["total"], 2)
        self.assertEqual(h["progress"]["answered"], 0)
        r.submit_answer(players[0][0], {"text": "고양이"})
        self.assertEqual(r.host_view()["progress"]["answered"], 1)

    def test_join_capacity_and_duplicate(self):
        r = make_room(max_players=3)
        join(r, "가"); join(r, "나"); join(r, "다")
        p, code, msg = r.join_player(Client(FakeWS()), "라")
        self.assertIsNone(p)
        self.assertEqual(code, "room_full")
        p, code, msg = r.join_player(Client(FakeWS()), "가")
        self.assertIsNone(p)
        self.assertEqual(code, "nickname_taken")

    def test_default_capacity_60(self):
        r = make_room()
        self.assertEqual(r.max_players, 60)
        for i in range(60):
            p, code, msg = r.join_player(Client(FakeWS()), "참가자%02d" % (i + 1))
            self.assertIsNotNone(p, (i, code, msg))
        p, code, _ = r.join_player(Client(FakeWS()), "61번")
        self.assertIsNone(p)
        self.assertEqual(code, "room_full")

    def test_reconnect_by_token_takeover(self):
        r = make_room()
        p, c1 = join(r, "민수")
        p.scores["A"] = 1234
        c2 = Client(FakeWS(), kind="player")
        p2, code, msg = r.join_player(c2, "아무이름", p.token)
        self.assertIs(p2, p)
        self.assertEqual(p2.scores["A"], 1234)
        self.assertFalse(c1.alive)
        self.assertIs(p.client, c2)
        self.assertTrue(p.connected)

    def test_reconnect_by_nickname_when_disconnected(self):
        r = make_room()
        p, c1 = join(r, "민수")
        p.scores["A"] = 777
        r.detach(c1)
        self.assertFalse(p.connected)
        c2 = Client(FakeWS(), kind="player")
        p2, code, msg = r.join_player(c2, "민수", None)
        self.assertIs(p2, p)
        self.assertEqual(p2.scores["A"], 777)
        self.assertTrue(p.connected)
        self.assertIs(p.client, c2)
        self.assertEqual(len(r.players), 1)

    def test_host_auth(self):
        r = make_room()
        self.assertFalse(r.attach_host(Client(FakeWS()), "wrong"))
        hc = Client(FakeWS())
        self.assertTrue(r.attach_host(hc, "host-secret"))
        self.assertIs(r.host_client, hc)
        hc2 = Client(FakeWS())
        self.assertTrue(r.attach_host(hc2, "host-secret"))
        self.assertFalse(hc.alive)
        self.assertIs(r.host_client, hc2)

    def test_nickname_special_chars_stored_raw(self):
        r = make_room()
        p, _ = join(r, "<script>")
        v = r.player_view(p)
        self.assertEqual(v["you"]["nickname"], "<script>")
        self.assertIn("<script>", json.dumps(v, ensure_ascii=False))

    def test_joining_mid_game_allowed(self):
        r, players = self._room_started(n_players=1, a_count=2)
        late, _ = join(r, "늦은이")
        self.assertIn(late.id, r.players)
        self.assertEqual(late.rank, 2)
        q = r._stage()["question"]
        ok, err = r.submit_answer(late, {"text": valid_words(q["cho"], 1)[0]})
        self.assertTrue(ok, err)


class RoomJumpTests(unittest.TestCase):
    def setUp(self):
        self.r = make_room(seed=11)
        self.players = [join(self.r, n) for n in ["가", "나", "다"]]
        ok, err = self.r.start(["B"], {})
        self.assertTrue(ok, err)

    def _begin_jump(self):
        r = self.r
        self.assertEqual(r.phase, "intro")
        self.assertEqual(r.current_game, "B")
        self.assertEqual(r._round_no(), 1)
        self.assertEqual(r.host_view()["intro"]["jump"]["duration_ms"], 15000)
        ok, err = r.host_next(r._round_no())
        self.assertTrue(ok, err)
        self.assertEqual(r.phase, "question")
        self.assertEqual(r.current_game, "B")
        return r

    def _simulate_elapsed(self, player, seconds):
        jp = self.r.round_jumps[player.id]
        jp["started_mono"] -= seconds

    def test_full_jump_round_scoring_and_bonus(self):
        r = self._begin_jump()
        (p1, _), (p2, _), (p3, _) = self.players
        ok, err = r.jump_finish(p1, 10)
        self.assertFalse(ok)
        self.assertIn("시작", err)
        v = r.player_view(p1)
        self.assertEqual(v["my"]["jump"]["state"], "none")
        ok, err = r.jump_start(p1)
        self.assertTrue(ok, err)
        v = r.player_view(p1)
        self.assertEqual(v["my"]["jump"]["state"], "jumping")
        self.assertEqual(v["my"]["jump"]["deadline"] - v["my"]["jump"]["started_at"], 15000)
        self.assertFalse(r.jump_start(p1)[0])
        r.jump_start(p2); r.jump_start(p3)
        for p in (p1, p2, p3):
            self._simulate_elapsed(p, 15.0)
        self.assertTrue(r.jump_finish(p1, 30)[0])
        self.assertTrue(r.jump_finish(p2, 30)[0])
        self.assertTrue(r.jump_finish(p3, 20)[0])
        self.assertFalse(r.jump_finish(p1, 50)[0])
        self.assertEqual(r.round_jumps[p1.id]["state"], "finished")
        self.assertTrue(r.all_connected_done())
        r.resolve_round()
        self.assertEqual(r.phase, "reveal")
        s = r.round_summary
        self.assertEqual(s["game"], "B")
        self.assertEqual(s["max_count"], 30)
        self.assertEqual(s["finished_count"], 3)
        self.assertEqual(s["capped_count"], 0)
        self.assertEqual(p1.scores["B"], 30 * 50 + 500)
        self.assertEqual(p2.scores["B"], 30 * 50 + 500)
        self.assertEqual(p3.scores["B"], 20 * 50)
        self.assertEqual(set(s["bonus_winners"]), {p1.nickname, p2.nickname})
        self.assertEqual(p1.hits["B"], 30)
        self.assertEqual([p.nickname for p in r.ranked_players()][0], p1.nickname)
        self.assertEqual([p1.rank, p2.rank, p3.rank], [1, 2, 3])
        v = r.player_view(p3)
        self.assertEqual(v["my"]["result"]["status"], "finished")
        self.assertEqual(v["my"]["result"]["count"], 20)
        self.assertEqual(v["reveal"]["max_count"], 30)
        self.assertEqual(v["reveal"]["top"][0]["count"], 30)

    def test_zero_jumps_and_no_bonus(self):
        r = self._begin_jump()
        (p1, _), (p2, _), _ = self.players
        r.jump_start(p1); r.jump_start(p2)
        for p in (p1, p2):
            self._simulate_elapsed(p, 15.0)
        r.jump_finish(p1, 0); r.jump_finish(p2, 0)
        r.resolve_round()
        self.assertEqual(r.round_summary["max_count"], 0)
        self.assertEqual(r.round_summary["bonus_winners"], [])
        self.assertEqual(p1.scores["B"], 0)
        self.assertEqual(r.player_view(p1)["my"]["result"]["status"], "finished")

    def test_anticheat_cap_and_flags(self):
        r = self._begin_jump()
        (p1, _), (p2, _), (p3, _) = self.players
        r.jump_start(p1); self._simulate_elapsed(p1, 15.0)
        self.assertTrue(r.jump_finish(p1, 200)[0])
        jp = r.round_jumps[p1.id]
        self.assertEqual(jp["count"], 150)   # 15초 × 10회/초
        self.assertEqual(jp["raw_count"], 200)
        self.assertTrue(jp["capped"])
        self.assertIn("capped", jp["flags"])
        r.jump_start(p2); self._simulate_elapsed(p2, 5.0)
        self.assertTrue(r.jump_finish(p2, 60)[0])
        jp2 = r.round_jumps[p2.id]
        self.assertEqual(jp2["count"], 50)   # 5초 × 10회/초
        self.assertTrue(jp2["capped"])
        self.assertIn("early", jp2["flags"])
        r.jump_start(p3); self._simulate_elapsed(p3, 15.2)
        self.assertTrue(r.jump_finish(p3, 30)[0])
        jp3 = r.round_jumps[p3.id]
        self.assertEqual(jp3["count"], 30)
        self.assertFalse(jp3["capped"])
        self.assertEqual(jp3["flags"], [])
        p4, _ = join(r, "라")
        r.jump_start(p4); self._simulate_elapsed(p4, 20.5)
        self.assertTrue(r.jump_finish(p4, 200)[0])
        self.assertIn("late", r.round_jumps[p4.id]["flags"])
        self.assertEqual(r.round_jumps[p4.id]["count"], 150)
        r.resolve_round()
        v = r.player_view(p1)
        self.assertTrue(v["my"]["result"]["capped"])
        self.assertEqual(v["my"]["result"]["raw_count"], 200)
        self.assertEqual(r.round_summary["capped_count"], 3)
        self.assertEqual(p1.scores["B"], 150 * 50 + 500)
        self.assertEqual(p3.scores["B"], 30 * 50)

    def test_sensor_abort_and_none(self):
        r = self._begin_jump()
        (p1, _), (p2, _), (p3, _) = self.players
        ok, err = r.jump_abort(p1, "permission_denied")
        self.assertTrue(ok, err)
        self.assertEqual(r.player_view(p1)["my"]["jump"]["state"], "failed")
        self.assertEqual(r.player_view(p1)["my"]["jump"]["reason"], "permission_denied")
        self.assertFalse(r.jump_abort(p1, "no_events")[0])
        self.assertFalse(r.jump_start(p1)[0])
        self.assertFalse(r.jump_finish(p1, 10)[0])
        r.jump_start(p2); self._simulate_elapsed(p2, 15.0); r.jump_finish(p2, 12)
        self.assertFalse(r.all_connected_done())
        r.jump_start(p3); self._simulate_elapsed(p3, 15.0); r.jump_finish(p3, 5)
        self.assertTrue(r.all_connected_done())
        r.resolve_round()
        s = r.round_summary
        self.assertEqual(s["failed_count"], 1)
        self.assertEqual(s["none_count"], 0)
        self.assertEqual(s["finished_count"], 2)
        v = r.player_view(p1)
        self.assertEqual(v["my"]["result"]["status"], "failed")
        self.assertEqual(v["my"]["result"]["gain"], 0)

    def test_none_and_failed_counts_when_host_reveals_early(self):
        r = self._begin_jump()
        (p1, _), (p2, _), _ = self.players
        r.jump_start(p1)
        r.resolve_round()
        s = r.round_summary
        self.assertEqual(s["none_count"], 3)
        self.assertEqual(s["finished_count"], 0)
        self.assertEqual(p1.scores["B"], 0)

    def test_cannot_start_too_late_in_round_window(self):
        r = self._begin_jump()
        p1, _ = self.players[0]
        r.round_deadline_mono = time.monotonic() + 10.0
        ok, err = r.jump_start(p1)
        self.assertFalse(ok)
        self.assertIn("시간", err)
        r.round_deadline_mono = time.monotonic() + 20.0
        ok, err = r.jump_start(p1)
        self.assertTrue(ok, err)

    def test_jump_finish_invalid_payload(self):
        r = self._begin_jump()
        p1, _ = self.players[0]
        r.jump_start(p1)
        self.assertFalse(r.jump_finish(p1, "30")[0])
        self.assertFalse(r.jump_finish(p1, True)[0])
        self.assertFalse(r.jump_finish(p1, None)[0])
        ok, err = r.jump_finish(p1, 3)
        self.assertTrue(ok, err)
        self.assertLessEqual(r.round_jumps[p1.id]["count"], 1)
        self.assertTrue(r.round_jumps[p1.id]["capped"])


class RouletteTests(unittest.TestCase):
    """경품 룰렛(럭키드로우): 추첨 동기화, 당첨자 비노출, 중복 제외, 전원 당첨 예외, 경품명, 어느 단계에서든 열기."""

    def _room(self, n=3, seed=7):
        r = make_room(seed=seed)
        r.attach_host(Client(FakeWS()), "host-secret")
        players = [join(r, name) for name in ["가", "나", "다", "라", "마"][:n]]
        return r, players

    def _finish_spin(self, r):
        # 3.8초 연출을 기다리지 않고 tick 으로 공개한다
        r.roulette["deadline_mono"] = time.monotonic() - 0.001
        return r.tick()

    def test_roulette_open_spin_sync_and_no_leak(self):
        r, players = self._room(3)
        ok, err = r.roulette_open()
        self.assertTrue(ok, err)
        hv = r.host_view()
        self.assertEqual(hv["roulette"]["status"], "open")
        self.assertIs(hv["roulette"]["exclude_winners"], True)          # 기본값: 이미 뽑힌 사람 제외 켜짐
        self.assertEqual([p["nickname"] for p in hv["roulette"]["participants"]], ["가", "나", "다"])
        self.assertEqual(hv["roulette_history"], [])
        self.assertEqual(r.player_view(players[0][0])["roulette"]["status"], "open")

        ok, err = r.roulette_spin("스타벅스 기프티콘", True)
        self.assertTrue(ok, err)
        hv = r.host_view()["roulette"]
        self.assertEqual(hv["status"], "spinning")
        self.assertEqual(hv["prize"], "스타벅스 기프티콘")
        self.assertEqual(hv["deadline"] - hv["started_at"], engine.ROULETTE_SPIN_MS)
        self.assertTrue(3000 <= hv["deadline"] - hv["started_at"] <= 4000)   # 3~4초 연출
        self.assertEqual(hv["target"], hv["pool"][hv["target_index"]])      # 호스트는 멈출 자리를 안다
        for p, _ in players:
            rv = r.player_view(p)["roulette"]
            self.assertEqual(rv["status"], "spinning")
            self.assertEqual(rv["prize"], "스타벅스 기프티콘")
            self.assertEqual(rv["deadline"] - rv["started_at"], engine.ROULETTE_SPIN_MS)
            for leak in ("winner", "is_winner", "target", "target_index"):
                self.assertNotIn(leak, rv)                                # 도는 동안 참가자에게 당첨자를 숨긴다

        # 연출 중에는 공개되지 않는다
        self.assertIsNone(r.tick(time.monotonic()))
        self.assertEqual(r.roulette["status"], "spinning")
        self.assertEqual(r.roulette_history, [])

        # 연출 종료 → tick 이 공개
        out = self._finish_spin(r)
        self.assertTrue(out)
        self.assertEqual(r.roulette["status"], "result")
        winner = r.roulette["winner"]["nickname"]
        self.assertIn(winner, ["가", "나", "다"])
        hv = r.host_view()
        self.assertEqual(hv["roulette"]["status"], "result")
        self.assertEqual(hv["roulette"]["winner"]["nickname"], winner)
        self.assertEqual(hv["roulette"]["winner"]["prize"], "스타벅스 기프티콘")
        self.assertEqual(len(hv["roulette_history"]), 1)
        self.assertEqual(hv["roulette_history"][0]["nickname"], winner)
        self.assertEqual(hv["roulette_history"][0]["prize"], "스타벅스 기프티콘")
        self.assertEqual(hv["roulette_history"][0]["order"], 1)
        # 참가자 화면 실시간 동기화: 당첨자 1명만 is_winner=True
        views = {p.nickname: r.player_view(p)["roulette"] for p, _ in players}
        self.assertEqual([n for n, rv in views.items() if rv.get("is_winner")], [winner])
        for n, rv in views.items():
            self.assertEqual(rv["status"], "result")
            self.assertEqual(rv["winner"]["nickname"], winner)
            self.assertEqual(rv["winner"]["prize"], "스타벅스 기프티콘")
            self.assertEqual(rv["is_winner"], n == winner)
        # outbox 에 호스트·참가자 모두에게 결과 상태가 들어 있다
        msgs = [json.loads(t) for _, t in out]
        self.assertTrue(all(m["t"] == "state" and m["roulette"]["status"] == "result" for m in msgs))
        self.assertEqual(len(msgs), 4)

    def test_roulette_prize_name_default_and_clean(self):
        r, _ = self._room(2)
        for raw in ("", "   ", None, "\u200b\t"):
            ok, err = r.roulette_spin(raw, False)
            self.assertTrue(ok, err)
            self.assertEqual(r.host_view()["roulette"]["prize"], "행운의 주인공")
            self._finish_spin(r)
        ok, err = r.roulette_spin("  스타벅스   기프티콘 🎁 ", False)
        self.assertTrue(ok, err)
        self.assertEqual(r.host_view()["roulette"]["prize"], "스타벅스 기프티콘 🎁")
        self._finish_spin(r)
        self.assertEqual(r.roulette_history[-1]["prize"], "스타벅스 기프티콘 🎁")
        self.assertTrue(r.roulette_spin("가" * 100, False)[0])
        self.assertEqual(r.host_view()["roulette"]["prize"], "가" * engine.ROULETTE_PRIZE_MAX_LEN)
        self.assertEqual(engine.clean_prize_name(None), "행운의 주인공")
        self.assertEqual(engine.clean_prize_name("  "), "행운의 주인공")
        self.assertEqual(engine.clean_prize_name(" 상품 "), "상품")

    def test_roulette_exclude_winners_and_exhaustion(self):
        r, _ = self._room(3)
        drew = []
        for k in range(3):
            ok, err = r.roulette_spin("인형", True)
            self.assertTrue(ok, err)
            self.assertEqual(len(r.roulette["pool"]), 3 - k)          # 이미 뽑힌 사람은 후보에서 빠진다
            for prev in drew:
                self.assertNotIn(prev, r.roulette["pool"])
            self._finish_spin(r)
            w = r.roulette["winner"]["nickname"]
            self.assertNotIn(w, drew)
            drew.append(w)
        self.assertEqual(set(drew), {"가", "나", "다"})
        self.assertEqual(len(r.roulette_history), 3)
        # 전원 당첨 뒤에는 예외 처리 — 상태·이력이 그대로이고 오류 메시지를 준다
        ok, err = r.roulette_spin("인형", True)
        self.assertFalse(ok)
        self.assertIn("모두", err)
        self.assertEqual(r.roulette["status"], "result")
        self.assertEqual(len(r.roulette_history), 3)
        # 제외를 끄면 전원이 다시 후보가 된다
        ok, err = r.roulette_spin("인형", False)
        self.assertTrue(ok, err)
        self.assertEqual(len(r.roulette["pool"]), 3)
        self._finish_spin(r)
        self.assertEqual(len(r.roulette_history), 4)
        self.assertEqual(r.roulette_history[3]["order"], 4)
        # 기본값은 제외 켜짐
        r2, _ = self._room(2)
        self.assertTrue(r2.roulette_spin("상품")[0])
        self.assertIs(r2.roulette["exclude_winners"], True)

    def test_roulette_no_players_busy_and_close(self):
        r = make_room()
        r.attach_host(Client(FakeWS()), "host-secret")
        ok, err = r.roulette_spin("상품")
        self.assertFalse(ok)
        self.assertIn("참가자", err)
        p, _ = join(r, "가")
        ok, err = r.roulette_spin("상품")
        self.assertTrue(ok, err)
        # 도는 중에는 다시 돌리거나 닫을 수 없다
        ok, err = r.roulette_spin("다른 상품")
        self.assertFalse(ok)
        self.assertIn("돌고", err)
        ok, err = r.roulette_close()
        self.assertFalse(ok)
        self.assertIn("돌고", err)
        self._finish_spin(r)
        self.assertEqual(r.roulette["winner"]["nickname"], "가")
        # 결과 뒤 닫으면 게임 화면으로 복귀하고 참가자 스냅샷에서 룰렛이 사라진다
        ok, err = r.roulette_close()
        self.assertTrue(ok, err)
        self.assertIsNone(r.roulette)
        self.assertIsNone(r.host_view()["roulette"])
        self.assertNotIn("roulette", r.player_view(p))
        self.assertEqual(len(r.host_view()["roulette_history"]), 1)   # 이력은 유지
        # 다시 열면 준비 화면부터(닫은 뒤에는 새 추첨 준비), 도는 중 다시 열어도 중단되지 않는다
        self.assertTrue(r.roulette_open()[0])
        self.assertEqual(r.host_view()["roulette"]["status"], "open")
        self.assertEqual(r.host_view()["roulette"]["prize"], "")
        self.assertTrue(r.roulette_spin("새 상품", False)[0])
        self.assertTrue(r.roulette_open()[0])
        self.assertEqual(r.roulette["status"], "spinning")
        self.assertEqual(r.roulette["prize"], "새 상품")

    def test_roulette_any_phase_and_history_persists(self):
        r = room_with_chos(["ㄱㅇㅇ", "ㅅㄱ"], seed=5)
        r.attach_host(Client(FakeWS()), "host-secret")
        (p1, _), (p2, _) = join(r, "가"), join(r, "나")
        # 로비에서 열기
        self.assertEqual(r.phase, "lobby")
        self.assertTrue(r.roulette_open()[0])
        self.assertTrue(r.roulette_spin("로비 상품", True)[0])
        self._finish_spin(r)
        self.assertEqual(r.phase, "lobby")
        hv = r.host_view()
        self.assertEqual(hv["phase"], "lobby")
        self.assertEqual(hv["roulette"]["status"], "result")
        self.assertEqual(len(hv["roulette_history"]), 1)
        self.assertTrue(r.roulette_close()[0])

        # 진행 중(초성 문제)에도 열고 닫을 수 있고 게임 단계·라운드는 그대로
        self.assertTrue(r.start(["A"], {"A": 2})[0])
        self.assertEqual(r.phase, "question")
        rno = r._round_no()
        self.assertTrue(r.roulette_open()[0])
        self.assertTrue(r.roulette_spin("퀴즈 중 상품", False)[0])
        self.assertEqual(r.phase, "question")
        self.assertEqual(r._round_no(), rno)
        self._finish_spin(r)
        self.assertEqual(r.phase, "question")
        self.assertTrue(r.roulette_close()[0])
        self.assertEqual(r.phase, "question")
        # 룰렛은 게임 점수에 영향을 주지 않는다
        self.assertEqual(r.submit_answer(p1, {"text": "고양이"})[0], True)
        self.assertEqual(r.submit_answer(p2, {"text": "금요일"})[0], True)
        self.assertTrue(r.resolve_round())
        self.assertEqual(r.phase, "reveal")
        self.assertEqual([p.scores["A"] for p in (p1, p2)], [300, 300])

        # 최종 결과에서도 열기 가능
        self.assertTrue(r.host_end(r._round_no())[0])
        self.assertEqual(r.phase, "final")
        self.assertTrue(r.roulette_open()[0])
        self.assertTrue(r.roulette_spin("최종 상품", False)[0])
        self._finish_spin(r)
        self.assertEqual(r.phase, "final")
        self.assertEqual(len(r.host_view()["roulette_history"]), 3)
        # 새 게임(로비로) 뒤에도 당첨 이력은 유지된다
        self.assertTrue(r.roulette_close()[0])
        self.assertTrue(r.host_restart()[0])
        self.assertEqual(r.phase, "lobby")
        self.assertEqual(len(r.host_view()["roulette_history"]), 3)
        self.assertEqual(r.host_view()["roulette_history"][2]["prize"], "최종 상품")
        self.assertEqual([p.scores["A"] for p in (p1, p2)], [0, 0])

    def test_tick_handles_roulette_and_question_together(self):
        r = room_with_chos(["ㄱㅇㅇ"], seed=6)
        r.attach_host(Client(FakeWS()), "host-secret")
        join(r, "가")
        self.assertTrue(r.start(["A"], {"A": 1})[0])
        self.assertTrue(r.roulette_open()[0])
        self.assertTrue(r.roulette_spin("상품", True)[0])
        r.roulette["deadline_mono"] = time.monotonic() - 0.01
        r.round_deadline_mono = time.monotonic() - 0.01
        out = r.tick()
        self.assertTrue(out)
        self.assertEqual(r.roulette["status"], "result")
        self.assertEqual(r.phase, "reveal")
        msgs = [json.loads(t) for _, t in out]
        self.assertTrue(all(m["t"] == "state" for m in msgs))
        hv = [m for m in msgs if m.get("role") == "host"][0]
        self.assertEqual(hv["roulette"]["status"], "result")
        self.assertEqual(hv["phase"], "reveal")


class FullGameTests(unittest.TestCase):
    def test_quiz_then_jump_combined_final(self):
        r = room_with_chos(["ㄱㅇㅇ", "ㄷㄹㅈ"], seed=21)
        (p1, c1), (p2, c2) = join(r, "가"), join(r, "나")
        ok, err = r.start(["A", "B"], {"A": 2})
        self.assertTrue(ok, err)
        self.assertEqual(len(r.stages), 3)
        self.assertEqual(r.host_view()["total_rounds"], 3)

        # 초성 풀은 시작할 때 무작위로 섞이므로, 실제 나온 초성에 맞는 단어로 답한다.
        PAIR = {"ㄱㅇㅇ": ("고양이", "금요일"), "ㄷㄹㅈ": ("다람쥐", "도라지")}
        # 1라운드: 둘 다 서로 다른 유효 단어 -> 유효 2명 중 단독 = 각 300점
        cho1 = r._stage()["question"]["cho"]
        r.submit_answer(p1, {"text": PAIR[cho1][0]})
        r.submit_answer(p2, {"text": PAIR[cho1][1]})
        r.resolve_round()
        self.assertEqual(p1.scores["A"], 300)
        self.assertEqual(p2.scores["A"], 300)
        ok, err = r.host_next(r._round_no())
        self.assertTrue(ok, err)
        # 2라운드: 둘 다 같은 단어 -> 2명 일치 = 각 1,000점
        cho2 = r._stage()["question"]["cho"]
        self.assertNotEqual(cho1, cho2)
        r.submit_answer(p1, {"text": PAIR[cho2][0]})
        r.submit_answer(p2, {"text": PAIR[cho2][0]})
        r.resolve_round()
        self.assertEqual(p1.scores["A"], 1300)
        self.assertEqual(p2.scores["A"], 1300)
        ok, err = r.host_next(r._round_no())
        self.assertTrue(ok, err)

        # 흔들기 대결 준비(intro)
        self.assertEqual(r.phase, "intro")
        self.assertEqual(r.current_game, "B")
        self.assertEqual(r.host_view()["next_game"], "B")
        ok, err = r.host_next(r._round_no())
        self.assertTrue(ok, err)
        self.assertEqual(r.phase, "question")
        r.jump_start(p1); r.jump_start(p2)
        r.round_jumps[p1.id]["started_mono"] -= 15.0
        r.round_jumps[p2.id]["started_mono"] -= 15.0
        r.jump_finish(p1, 10)      # 500
        r.jump_finish(p2, 40)      # 2,000 + 500 = 2,500
        self.assertTrue(r.all_connected_done())
        out = r.tick()
        self.assertEqual(r.phase, "reveal")
        self.assertTrue(out)
        self.assertEqual(p2.scores["B"], 2500)
        self.assertEqual(p1.scores["B"], 500)
        ok, err = r.host_next(r._round_no())
        self.assertTrue(ok, err)
        self.assertEqual(r.phase, "final")
        f = r.host_view()["final"]
        self.assertEqual(f["games_played"], ["A", "B"])
        self.assertEqual(f["ranking"][0]["nickname"], p2.nickname)
        self.assertEqual(f["ranking"][0]["score"], 1300 + 2500)
        self.assertEqual(f["ranking"][1]["score"], 1300 + 500)
        vp = r.player_view(p2)
        self.assertEqual(vp["final"]["my_rank"], 1)
        self.assertEqual(vp["final"]["winner"]["nickname"], p2.nickname)
        self.assertEqual(len(vp["my"]["scores"]), 2)

    def test_only_a_or_only_b_games(self):
        r = make_room(seed=31)
        join(r, "가")
        self.assertTrue(r.start(["B"], {})[0])
        self.assertEqual([s["game"] for s in r.stages], ["B"])
        self.assertEqual(r.host_view()["total_rounds"], 1)
        r2 = make_room(seed=32)
        join(r2, "가")
        self.assertTrue(r2.start(["A"], {"A": 1})[0])
        self.assertEqual([s["game"] for s in r2.stages], ["A"])
        r3 = make_room(seed=33)
        join(r3, "가")
        self.assertTrue(r3.start(["B", "X", "A"], {"A": 1})[0])
        self.assertEqual([s["game"] for s in r3.stages], ["A", "B"])

    def test_skip_intro_skips_jump_game(self):
        r = make_room(seed=41)
        join(r, "가")
        r.start(["A", "B"], {"A": 1})
        r.resolve_round()
        r.host_next(r._round_no())
        self.assertEqual(r.phase, "intro")
        ok, err = r.host_skip(r._round_no())
        self.assertTrue(ok, err)
        self.assertEqual(r.phase, "final")

    def test_restart_and_replay(self):
        r = make_room(seed=42)
        p1, _ = join(r, "가")
        r.start(["B"], {})
        r.host_next(1)
        r.jump_start(p1)
        r.round_jumps[p1.id]["started_mono"] -= 15.0
        r.jump_finish(p1, 10)
        r.tick()
        r.host_next(r._round_no())
        self.assertEqual(r.phase, "final")
        self.assertEqual(p1.scores["B"], 10 * 50 + 500)
        self.assertTrue(r.host_restart()[0])
        self.assertEqual(r.phase, "lobby")
        self.assertEqual(p1.scores, {"A": 0, "B": 0})
        self.assertEqual(len(r.players), 1)
        self.assertTrue(r.start(["A"], {"A": 2})[0])
        self.assertEqual(r.phase, "question")


if __name__ == "__main__":
    unittest.main(verbosity=2)
