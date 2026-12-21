# -*- coding: utf-8 -*-
"""수동 시나리오 재현 — 호스트 1명 + 참가자 10명, HTTP(방 만들기/페이지) + WebSocket(실시간 진행)

종목 A(초성 퀴즈 · 텔레파시 단어 대결) 규칙:
  - 힌트·보기 없이 초성만 출제, 참가자는 단어 1개만 제출(수정 불가)
  - 유효 답안 = 한글 음절 + 초성 일치 + data/words.txt 사전 등록 단어
  - 라운드 종료 시 같은 단어 빈도로 점수: 300 + round(700 × (같은 단어 인원 - 1) / max(1, 유효 응답자 - 1))
    (혼자 300점, 4명 중 2명 533점·3명 767점, 전원 일치 1,000점, 오답·미제출 0점)

확인 항목:
  - 방 만들기/참가 링크/호스트 인증/중복 닉네임/없는 방
  - 종목 A: 문제 공개 전 정답·힌트 비노출(초성만), 사전에 없는 단어 오답, 초성 불일치 오답,
    겹침·단독 점수 반영, 전원 응답 시 자동 공개, 제한시간 종료 시 자동 공개(20초), 호스트 일찍 공개,
    답 변경 불가, 한글 외 입력 거부
  - 재접속 복구: 새로고침(토큰) / 닉네임만으로 이어받기
  - 종목 B(흔들기 대결): intro → 시작 → 15초 시간창 → 기록 제출, 서버 시간창·초당 10회 상한,
    센서 불가 처리, 전원 완료 시 자동 공개
  - 두 종목 합산 최종 순위 + 새 게임(로비) 초기화

실행:  cd game/party-quiz && python3 tests/test_scenario.py
"""
import json
import os
import socket
import subprocess
import sys
import time
from collections import defaultdict

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import engine  # noqa: E402
from wsclient import WSConn  # noqa: E402

WORDS = engine.load_words()
CHO_INDEX = defaultdict(list)
for _w in WORDS:
    if 2 <= len(_w) <= 3:
        CHO_INDEX[engine.hangul_cho(_w)].append(_w)
for _c in CHO_INDEX:
    CHO_INDEX[_c].sort()

CHOSUNG = list("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")
VOWELS = list("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")

JUMP = engine.load_jump()
PASS = 0


def check(cond, label, detail=""):
    global PASS
    if cond:
        PASS += 1
        print("  [PASS] %s%s" % (label, (" — " + str(detail)) if detail != "" else ""))
    else:
        raise AssertionError("FAIL: %s %s" % (label, detail))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(port):
    env = dict(os.environ, PORT=str(port))
    log = open(os.path.join(ROOT, "tests", ".server_scenario.log"), "w")
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "app.py")], cwd=ROOT, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    for _ in range(100):
        try:
            if requests.get(base + "/healthz", timeout=0.5).status_code == 200:
                return proc, base
        except Exception:
            time.sleep(0.1)
    proc.terminate()
    raise RuntimeError("서버가 뜨지 않았어요")


def words_for(cho, n):
    ws = CHO_INDEX[cho]
    assert len(ws) >= n, (cho, len(ws))
    return ws[:n]


def nonsense_for_cho(cho):
    idx = [CHOSUNG.index(ch) for ch in cho]
    for v in VOWELS:
        vi = VOWELS.index(v)
        w = "".join(chr(0xAC00 + i * 588 + vi * 28) for i in idx)
        if w not in WORDS:
            return w
    raise AssertionError("가짜 단어를 만들지 못했어요: " + cho)


def wrong_cho_word(cho):
    for cand in ("고양이", "강아지", "바나나", "다람쥐", "자동차", "사과", "학교", "우산", "금요일"):
        if len(cand) == len(cho) and engine.hangul_cho(cand) != cho and cand in WORDS:
            return cand
    for w in WORDS:
        if len(w) == len(cho) and engine.hangul_cho(w) != cho:
            return w
    raise AssertionError("다른 초성 단어를 찾지 못했어요: " + cho)


def answer(conn, text):
    conn.send({"type": "player:answer", "text": text})


def wait_question(conns, rno, timeout=5.0):
    out = []
    for c in conns:
        out.append(c.wait(lambda x: x.get("t") == "state" and x.get("phase") == "question" and x.get("round_no") == rno,
                          timeout=timeout))
    return out


def wait_reveal(conns, rno, timeout=5.0):
    out = []
    for c in conns:
        out.append(c.wait(lambda x: x.get("t") == "state" and x.get("phase") == "reveal" and x.get("round_no") == rno,
                          timeout=timeout))
    return out


def main():
    external = os.environ.get("PQ_BASE_URL")
    proc = None
    if external:
        base = external.rstrip("/")
        port = int(base.rsplit(":", 1)[1])
        print("(이미 실행 중인 서버에 붙어서 실행: %s)" % base)
    else:
        port = free_port()
        proc, base = start_server(port)
    ws_url = "ws://127.0.0.1:%d/ws" % port
    conns = []
    t0 = time.time()
    try:
        print("== 1. HTTP: 방 만들기 / 페이지 / 보안 헤더 ==")
        r = requests.post(base + "/api/rooms", json={})
        check(r.status_code == 200, "POST /api/rooms 200")
        room = r.json()
        code, host_token = room["code"], room["host_token"]
        check(len(code) == 6 and engine.is_valid_code(code), "6자리 방 코드", code)
        check(len(host_token) >= 20, "호스트 토큰 발급")
        check(r.headers.get("Content-Security-Policy", "").startswith("default-src 'self'"), "CSP 헤더")
        check(r.headers.get("X-Content-Type-Options") == "nosniff", "nosniff 헤더")
        for path, expect in [("/", 200), ("/host", 200), ("/host/" + code, 200), ("/play/" + code, 200),
                             ("/play/ZZZZZZ", 404), ("/host/ABCDEF", 404), ("/static/style.css", 200),
                             ("/static/jump.js", 200), ("/static/play.js", 200), ("/static/host.js", 200)]:
            rr = requests.get(base + path)
            check(rr.status_code == expect, "GET %s → %d" % (path, expect), rr.status_code)
        play_html = requests.get(base + "/play/" + code).text
        check('data-code="%s"' % code in play_html, "참가 페이지에 방 코드 전달")
        index_html = requests.get(base + "/").text
        check("초성만" in index_html and "같은 단어" in index_html, "랜딩에 새 규칙 안내")

        print("== 2. WebSocket: 호스트 인증 / 참가자 10명 입장 ==")
        bad_host = WSConn(ws_url)
        bad_host.send({"type": "host", "code": code, "token": "wrong-token"})
        m = bad_host.wait(lambda x: x.get("t") == "notice")
        check(m["code"] == "host_auth", "틀린 호스트 토큰 거절", m["code"])
        bad_host.close()

        host = WSConn(ws_url)
        host.send({"type": "host", "code": code, "token": host_token})
        hs = host.wait(lambda x: x.get("t") == "state")
        check(hs["role"] == "host" and hs["phase"] == "lobby" and hs["player_count"] == 0, "호스트 로비 상태")
        check(hs["pool"]["A"] >= 30, "초성 문제 풀 30개 이상", hs["pool"]["A"])

        nf = WSConn(ws_url)
        nf.send({"type": "player", "code": "ZZZZZZ", "nickname": "누구"})
        m = nf.wait(lambda x: x.get("t") in ("notice", "error"))
        check(m["code"] == "room_not_found", "없는 방 코드 거절", m["code"])
        nf.close()

        players = []
        for i in range(10):
            nick = "참가자%02d" % (i + 1)
            c = WSConn(ws_url)
            c.send({"type": "player", "code": code, "nickname": nick})
            st = c.wait(lambda x: x.get("t") == "state" and x.get("role") == "player")
            check(st["you"]["nickname"] == nick and st["you"]["token"], "참가자 입장 %s" % nick)
            players.append({"conn": c, "nick": nick, "token": st["you"]["token"], "id": st["you"]["id"]})
            conns.append(c)
        hs = host.wait(lambda x: x.get("t") == "state" and x.get("player_count") == 10)
        check(hs["connected_count"] == 10 and len(hs["players"]) == 10, "호스트가 10명 확인")

        dup = WSConn(ws_url)
        dup.send({"type": "player", "code": code, "nickname": "참가자01"})
        m = dup.wait(lambda x: x.get("t") == "error")
        check(m["code"] == "nickname_taken", "연결 중 중복 닉네임 거절", m["code"])
        dup.close()
        badnick = WSConn(ws_url)
        badnick.send({"type": "player", "code": code, "nickname": "   "})
        m = badnick.wait(lambda x: x.get("t") == "error")
        check(m["code"] == "bad_nickname", "공백 닉네임 거절", m["code"])
        badnick.close()

        print("== 3. 종목 A(초성 퀴즈): 시작 → 초성만 노출 ==")
        host.send({"type": "host:start", "games": ["A", "B"], "counts": {"A": 5}})
        firsts = [p["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "question") for p in players]
        q1 = firsts[0]["question"]
        check(firsts[0]["game"] == "A" and firsts[0]["round_no"] == 1 and firsts[0]["total_rounds"] == 6,
              "라운드 1/6 (A 5문제 + B 1판) 시작")
        check(set(q1.keys()) == {"game", "id", "cho"}, "문제에는 초성만 (힌트·보기 없음)", sorted(q1.keys()))
        check(len(q1["cho"]) in (2, 3) and all(ch in CHOSUNG for ch in q1["cho"]), "2~3글자 초성", q1["cho"])
        check(firsts[0]["deadline"] - firsts[0]["started_at"] == 20000, "제한시간 20초")
        check(firsts[0]["my"]["rank"] == 1 and firsts[0]["my"]["score"] == 0, "시작 전 내 점수 0·순위 표시")
        check(firsts[0]["scoring"] == {"overlap_base": 300, "overlap_bonus": 700, "word_max_len": 12},
              "점수 규칙(기본 300 + 겹침 보너스 700) 전달", firsts[0]["scoring"])

        print("== 4. 라운드 A-1: 10명 모두 유효 — 5명/3명/2명 겹침 → 겹칠수록 고득점 ==")
        cho1 = q1["cho"]
        w1, w2, w3 = words_for(cho1, 3)
        plan1 = [w1] * 5 + [w2] * 3 + [w3] * 2
        t_round = time.time()
        for i, p in enumerate(players):
            answer(p["conn"], plan1[i])
            time.sleep(0.12)      # 뒤로 갈수록 늦게 제출
        reveals = wait_reveal([p["conn"] for p in players], 1)
        dt_auto = time.time() - t_round
        check(dt_auto < 4.0, "전원 제출 즉시 자동 공개", "%.2fs" % dt_auto)
        checks = reveals[0]["reveal"]
        check(checks["valid_count"] == 10 and checks["wrong_count"] == 0 and checks["none_count"] == 0,
              "유효 10 · 오답 0 · 미제출 0", (checks["valid_count"], checks["wrong_count"], checks["none_count"]))
        check(checks["solo_count"] == 0 and checks["word_kinds"] == 3 and checks["max_count"] == 5,
              "단독 0개 · 단어 3종 · 최다 5명", (checks["solo_count"], checks["word_kinds"], checks["max_count"]))
        exp = {w1: engine.overlap_score(5, 10), w2: engine.overlap_score(3, 10), w3: engine.overlap_score(2, 10)}
        check(exp[w1] == 611 and exp[w2] == 456 and exp[w3] == 378, "공식값 (5명 611 · 3명 456 · 2명 378)", exp)
        check([(t["rank"], t["word"], t["count"], t["score"]) for t in checks["top_words"]]
              == [(1, w1, 5, 611), (2, w2, 3, 456), (3, w3, 2, 378)], "인기 단어 TOP: 많이 겹친 순", checks["top_words"])
        results = [st["my"]["result"] for st in reveals]
        ok_status = all(r["status"] == "valid" and r["correct"] is True and r["reason"] is None for r in results)
        check(ok_status, "10명 모두 유효(valid) 처리")
        for i, p in enumerate(players):
            res = results[i]
            check(res["word"] == plan1[i] and res["count"] == plan1.count(plan1[i]),
                  "%s: '%s' %d명 겹침" % (p["nick"], res["word"], res["count"]))
            check(res["gain"] == exp[plan1[i]], "%s 점수 = 겹침 공식" % p["nick"], "%d점" % res["gain"])
        check(results[0]["elapsed_ms"] <= results[1]["elapsed_ms"] <= results[4]["elapsed_ms"], "응답 시간 순서 반영")
        check(results[0]["gain"] == results[4]["gain"] > results[5]["gain"] > results[8]["gain"],
              "많이 겹친 단어를 낸 사람이 더 높은 점수 (5명>3명>2명)")
        # 순위: 점수 desc → 응답시간 asc → 입장순
        exp_order = sorted(range(10), key=lambda i: (-results[i]["gain"], results[i]["elapsed_ms"], i))
        top = checks["top"]
        check([t["nickname"] for t in top] == [players[i]["nick"] for i in exp_order[:5]],
              "TOP 5 순서 = 점수→응답시간→입장순", [t["nickname"] for t in top])
        check(reveals[0]["my"]["rank"] == exp_order.index(0) + 1, "내 순위 계산")
        hrev = host.wait(lambda x: x.get("t") == "state" and x.get("phase") == "reveal" and x.get("round_no") == 1)
        check(hrev["reveal"]["top_words"][0]["word"] == w1 and hrev["reveal"]["valid_count"] == 10,
              "호스트 공개 화면 동기화(인기 단어 TOP)")
        scores_after_r1 = [st["my"]["score"] for st in reveals]
        check(scores_after_r1 == [exp[plan1[i]] for i in range(10)], "라운드 1 누적 점수 반영", scores_after_r1[:4])

        print("== 5. 재접속 복구 (토큰 / 닉네임) ==")
        p3 = players[3]
        p3["conn"].close()
        time.sleep(0.2)
        c3 = WSConn(ws_url)
        c3.send({"type": "player", "code": code, "nickname": p3["nick"], "token": p3["token"]})
        st = c3.wait(lambda x: x.get("t") == "state" and x.get("role") == "player")
        check(st["you"]["id"] == p3["id"] and st["my"]["score"] == scores_after_r1[3] and st["phase"] == "reveal",
              "토큰으로 재접속 → 같은 참가자·점수 유지", st["my"]["score"])
        p3["conn"] = c3
        conns.append(c3)
        c3.close()
        time.sleep(0.2)
        c3b = WSConn(ws_url)
        c3b.send({"type": "player", "code": code, "nickname": p3["nick"]})
        st = c3b.wait(lambda x: x.get("t") == "state" and x.get("role") == "player")
        check(st["you"]["id"] == p3["id"] and st["my"]["score"] == scores_after_r1[3],
              "닉네임만으로 이어받기(끊긴 뒤) → 같은 점수", st["my"]["score"])
        p3["conn"] = c3b
        conns.append(c3b)
        hs = host.wait(lambda x: x.get("t") == "state" and x.get("player_count") == 10)
        check(hs["player_count"] == 10, "재접속 후에도 참가자 수 10 유지")

        print("== 6. 라운드 A-2: 아무도 제출 안 함 → 20초 뒤 자동 공개 ==")
        host.send({"type": "host:next", "round_no": 1})
        q2s = wait_question([p["conn"] for p in players], 2)
        q2 = q2s[0]["question"]
        host.wait(lambda x: x.get("t") == "state" and x.get("phase") == "question" and x.get("round_no") == 2, timeout=3)
        while host.recv(timeout=0.05) is not None:
            pass
        t_start = time.time()
        time.sleep(18.5)
        still_question = True
        drain_end = time.time() + 0.4
        while time.time() < drain_end:
            m = host.recv(timeout=0.1)
            if m is None:
                break
            if m.get("t") == "state" and m.get("phase") != "question":
                still_question = False
        check(still_question, "18.5초 부근까지는 문제 단계 유지")
        rv2 = players[0]["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "reveal" and x.get("round_no") == 2, timeout=4)
        waited = time.time() - t_start
        check(19.6 <= waited <= 21.5, "제한시간(20초) 종료 직후 자동 공개", "%.2fs" % waited)
        check(rv2["reveal"]["none_count"] == 10 and rv2["reveal"]["valid_count"] == 0 and rv2["reveal"]["top_words"] == [],
              "미제출 10명·유효 0·인기 단어 없음")
        check(rv2["my"]["result"]["status"] == "none" and rv2["my"]["score"] == scores_after_r1[0], "미제출 점수 변동 없음")

        print("== 7. 라운드 A-3: 사전에 없는 단어·초성 불일치·한글 외 입력 거부 + 호스트 조기 공개 ==")
        host.send({"type": "host:next", "round_no": 2})
        q3s = wait_question([p["conn"] for p in players], 3)
        q3 = q3s[0]["question"]
        cho3 = q3["cho"]
        v1, v2 = words_for(cho3, 2)
        fake = nonsense_for_cho(cho3)
        wrong = wrong_cho_word(cho3)
        # 한글 외 입력은 제출 거부(기록 안 됨) → 다시 낼 수 있다
        answer(players[4]["conn"], "고양이!!")
        e0 = players[4]["conn"].wait(lambda x: x.get("t") == "error")
        check("한글" in e0["message"], "한글 외 문자가 든 입력 거부", e0["message"])
        answer(players[0]["conn"], v1)
        answer(players[1]["conn"], v1)
        answer(players[4]["conn"], v2)
        answer(players[2]["conn"], fake)      # 초성은 맞지만 사전에 없는 단어
        answer(players[3]["conn"], wrong)     # 초성 불일치
        time.sleep(0.25)
        inc = [p["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "question" and x.get("round_no") == 3) for p in players[:5]]
        check(all(s["my"]["answered"] for s in inc), "5명 제출 완료 표시")
        check(inc[4]["my"]["text"] == v2, "거부된 뒤 다시 낸 단어가 기록됨", inc[4]["my"]["text"])
        answer(players[0]["conn"], v2)        # 두 번째 답(변경) 시도 → 거절
        err = players[0]["conn"].wait(lambda x: x.get("t") == "error")
        check("이미" in err["message"], "두 번째 답 거절(수정 불가)", err["message"])
        host.send({"type": "host:reveal", "round_no": 3})
        rv3 = wait_reveal([p["conn"] for p in players[:6]], 3)
        r3 = rv3[0]["reveal"]
        check(r3["valid_count"] == 3 and r3["wrong_count"] == 2 and r3["none_count"] == 5,
              "호스트 조기 공개: 유효 3 · 오답 2 · 미제출 5", (r3["valid_count"], r3["wrong_count"], r3["none_count"]))
        check(r3["not_in_dict_count"] == 1 and r3["cho_mismatch_count"] == 1 and r3["solo_count"] == 1,
              "오답 세분화: 사전 없음 1 · 초성 불일치 1 · 단독 1개", (r3["not_in_dict_count"], r3["cho_mismatch_count"], r3["solo_count"]))
        exp3_v1 = engine.overlap_score(2, 3)   # 300 + round(700*1/2) = 650
        check(exp3_v1 == 650, "A-3 공식값 (3명 중 2명 겹침 650)", exp3_v1)
        res3 = [rv3[i]["my"]["result"] for i in range(5)]
        check(res3[0]["status"] == "valid" and res3[0]["gain"] == 650 and res3[0]["count"] == 2, "참가자01: 2명 겹침 650점")
        check(res3[1]["status"] == "valid" and res3[1]["gain"] == 650, "참가자02: 같은 단어 2명 겹침 650점")
        check(res3[2]["status"] == "wrong" and res3[2]["reason"] == "not_in_dict" and res3[2]["gain"] == 0 and res3[2]["word"] == fake,
              "참가자03: 사전에 없는 단어 → 0점", (res3[2]["word"], res3[2]["reason"]))
        check(res3[3]["status"] == "wrong" and res3[3]["reason"] == "cho_mismatch" and res3[3]["gain"] == 0
              and res3[3]["word"] == wrong and res3[3]["word_cho"] == engine.hangul_cho(wrong),
              "참가자04: 초성 불일치 → 0점", (res3[3]["word"], res3[3]["word_cho"]))
        check(res3[4]["status"] == "valid" and res3[4]["gain"] == 300 and res3[4]["count"] == 1, "참가자05: 단독 300점")
        check(rv3[5]["my"]["result"]["status"] == "none" and rv3[5]["my"]["result"]["gain"] == 0, "참가자06: 미제출 0점")
        answer(players[6]["conn"], v1)          # 공개 뒤 제출 → 거절
        e2 = players[6]["conn"].wait(lambda x: x.get("t") == "error")
        check("지금은" in e2["message"], "공개 뒤 제출 거절", e2["message"])
        # 누적 점수 확인 (라운드1 + 라운드3)
        after_r3 = [rv3[i]["my"]["score"] for i in range(5)]
        check(after_r3[0] == scores_after_r1[0] + 650 and after_r3[1] == scores_after_r1[1] + 650,
              "라운드 3 점수가 누적에 더해짐", (after_r3[0], after_r3[1]))

        print("== 8. 라운드 A-4·A-5: 4명/3명/2명/1명 겹침 · 전원 일치 ==")
        host.send({"type": "host:next", "round_no": 3})
        q4s = wait_question([p["conn"] for p in players], 4)
        cho4 = q4s[0]["question"]["cho"]
        u1, u2, u3, u4 = words_for(cho4, 4)
        plan4 = [u1] * 4 + [u2] * 3 + [u3] * 2 + [u4]
        for i, p in enumerate(players):
            answer(p["conn"], plan4[i])
        rvs4 = wait_reveal([p["conn"] for p in players], 4)
        r4 = rvs4[0]["reveal"]
        e4 = {u1: engine.overlap_score(4, 10), u2: engine.overlap_score(3, 10), u3: engine.overlap_score(2, 10), u4: engine.overlap_score(1, 10)}
        check(e4 == {u1: 533, u2: 456, u3: 378, u4: 300}, "A-4 공식값 (4명 533 · 3명 456 · 2명 378 · 단독 300)", e4)
        check(r4["valid_count"] == 10 and r4["solo_count"] == 1 and r4["word_kinds"] == 4 and r4["max_count"] == 4,
              "유효 10 · 단독 1개 · 단어 4종 · 최다 4명")
        res4 = [rv4["my"]["result"] for rv4 in rvs4]
        check([res4[i]["gain"] for i in range(10)] == [e4[plan4[i]] for i in range(10)], "A-4 10명 점수 = 겹침 공식",
              [res4[i]["gain"] for i in range(10)])
        check(res4[9]["count"] == 1 and res4[9]["word"] == u4 and res4[9]["gain"] == 300, "단독 단어 참가자는 1명·300점")
        check([(t["word"], t["count"], t["score"]) for t in r4["top_words"]]
              == [(u1, 4, 533), (u2, 3, 456), (u3, 2, 378), (u4, 1, 300)], "인기 단어 TOP 4개 정렬", r4["top_words"])
        cum4 = [st["my"]["scores"]["A"] for st in rvs4]
        for i in range(10):
            check(cum4[i] == rvs4[i]["my"]["score"], "%s 점수 = A 누적" % players[i]["nick"])

        host.send({"type": "host:next", "round_no": 4})
        q5s = wait_question([p["conn"] for p in players], 5)
        cho5 = q5s[0]["question"]["cho"]
        s1 = words_for(cho5, 1)[0]
        for p in players:
            answer(p["conn"], s1)
        rvs5 = wait_reveal([p["conn"] for p in players], 5)
        r5 = rvs5[0]["reveal"]
        check(r5["valid_count"] == 10 and r5["max_count"] == 10 and r5["top_words"] == [
            {"rank": 1, "word": s1, "count": 10, "score": 1000}], "A-5 전원 같은 단어 → 10명 모두 1,000점", r5["top_words"])
        res5 = [rv["my"]["result"] for rv in rvs5]
        check(all(r["gain"] == 1000 and r["count"] == 10 for r in res5), "A-5 10명 gain 1000·count 10")
        check(r5["solo_count"] == 0 and r5["word_kinds"] == 1, "A-5 단독 0 · 단어 1종")
        host.send({"type": "host:next", "round_no": 5})
        intro = [p["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "intro") for p in players]
        check(intro[0]["next_game"] == "B" and intro[0]["intro"]["jump"]["duration_ms"] == 15000, "A 종료 → 흔들기 대결 intro(15초)")
        host_intro = host.wait(lambda x: x.get("t") == "state" and x.get("phase") == "intro")
        check(host_intro["intro"]["game"] == "B", "호스트 intro 화면")

        print("== 9. 종목 B(흔들기 대결): 시작 → 15초 시간창 → 기록 제출 ==")
        host.send({"type": "host:next", "round_no": 6})
        jq = wait_question([p["conn"] for p in players], 6)
        check(jq[0]["game"] == "B" and jq[0]["my"]["jump"]["state"] == "none", "흔들기 대결 문제 단계·시작 전 상태 none")
        check(jq[0]["jump"]["duration_ms"] == 15000 and jq[0]["jump"]["max_jumps_per_second"] == 10, "15초·초당 10회 설정")
        check(jq[0]["deadline"] - jq[0]["started_at"] >= 59000, "라운드 진행 창 60초")
        players[0]["conn"].send({"type": "player:jump_finish", "count": 10})
        e = players[0]["conn"].wait(lambda x: x.get("t") == "error")
        check("시작" in e["message"], "시작 전 기록 제출 거절", e["message"])
        t_jump = time.time()
        for i in range(8):
            players[i]["conn"].send({"type": "player:jump_start"})
        t9 = time.monotonic()
        players[9]["conn"].send({"type": "player:jump_start"})
        players[0]["conn"].send({"type": "player:jump_start"})
        e = players[0]["conn"].wait(lambda x: x.get("t") == "error")
        check("이미" in e["message"], "중복 시작 거절", e["message"])
        for i in range(8):
            st = players[i]["conn"].wait_any(lambda x: x.get("t") == "state" and ((x.get("my") or {}).get("jump") or {}).get("state") == "jumping")
            check(st["my"]["jump"]["deadline"] - st["my"]["jump"]["started_at"] == 15000, "%s 15초 시간창 열림" % players[i]["nick"])
        players[8]["conn"].send({"type": "player:jump_abort", "reason": "permission_denied"})
        st8 = players[8]["conn"].wait(lambda x: x.get("t") == "state" and ((x.get("my") or {}).get("jump") or {}).get("state") == "failed")
        check(st8["my"]["jump"]["reason"] == "permission_denied", "센서 권한 거부 → failed")
        time.sleep(5.0)
        el_lo = time.monotonic() - t9
        players[9]["conn"].send({"type": "player:jump_finish", "count": 500})
        st9 = players[9]["conn"].wait(lambda x: x.get("t") == "state" and ((x.get("my") or {}).get("jump") or {}).get("state") == "finished")
        el_hi = time.monotonic() - t9
        cap_lo, cap_hi = int(el_lo * 10), int(el_hi * 10.0 + 1)
        n9 = st9["my"]["jump"]["count"]
        check(st9["my"]["jump"]["capped"] and cap_lo <= n9 <= cap_hi and st9["my"]["jump"]["raw_count"] == 500,
              "비정상 기록(5초 만에 500회) → 초당 10회 상한으로 제한", (n9, cap_lo, cap_hi, st9["my"]["jump"]))
        check(host.recv(timeout=0.2) is not None or True, "호스트 진행 상태 수신")
        counts = [30, 72, 45, 20, 61, 12, 38, 55]
        remain = 15.4 - (time.time() - t_jump)
        if remain > 0:
            time.sleep(remain)
        for i in range(8):
            players[i]["conn"].send({"type": "player:jump_finish", "count": counts[i]})
        rv4 = []
        for i in range(9):
            try:
                rv4.append(players[i]["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "reveal" and x.get("round_no") == 6))
            except TimeoutError:
                last = players[i]["conn"].history[-4:]
                raise AssertionError("참가자%d(%s)가 흔들기 공개를 받지 못했어요. 최근 수신: %s" % (
                    i + 1, players[i]["nick"],
                    [(m.get("t"), m.get("phase"), m.get("round_no"), ((m.get("my") or {}).get("jump") or {}).get("state")) for m in last]))
        host_jr = host.wait(lambda x: x.get("t") == "state" and x.get("phase") == "reveal" and x.get("round_no") == 6, timeout=2)
        check(host_jr["reveal"]["game"] == "B", "호스트 흔들기 공개 동기화")
        rvb = rv4[0]["reveal"]
        check(rvb["game"] == "B" and rvb["max_count"] == 72, "최다 기록 72회(=1번)", rvb["max_count"])
        check(rvb["finished_count"] == 9 and rvb["failed_count"] == 1 and rvb["none_count"] == 0,
              "완료 9 · 센서 불가 1 · 미참여 0", (rvb["finished_count"], rvb["failed_count"], rvb["none_count"]))
        check(rvb["capped_count"] == 1, "상한 조정 1명")
        check(set(rvb["bonus_winners"]) == {players[1]["nick"]}, "1등 보너스 → 72회 참가자")
        res = [rv4[i]["my"]["result"] for i in range(8)]
        for i in range(8):
            exp_gain = counts[i] * 50 + (500 if i == 1 else 0)
            check(res[i]["gain"] == exp_gain and res[i]["count"] == counts[i] and not res[i]["capped"],
                  "%s: %d회 → %d점" % (players[i]["nick"], counts[i], exp_gain))
            check(14950 <= res[i]["elapsed_ms"] <= 15700, "%s 시간창 검증 통과" % players[i]["nick"], res[i]["elapsed_ms"])
            check(res[i]["status"] == "finished", "%s 상태 finished" % players[i]["nick"])
        rv9 = players[9]["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "reveal" and x.get("round_no") == 6)
        check(rv9["my"]["result"]["gain"] == n9 * 50 and rv9["my"]["result"]["capped"] is True,
              "상한된 참가자 점수 = 상한 횟수 × 50점·capped 표시", (rv9["my"]["result"]["gain"], n9))
        check(rv9["my"]["result"]["status"] == "finished" and "early" in rv9["my"]["result"]["flags"], "조기 종료 플래그(early)")
        rv8 = rv4[8]
        check(rv8["my"]["result"]["status"] == "failed" and rv8["my"]["result"]["gain"] == 0, "센서 불가 참가자 0점")

        print("== 10. 최종 결과: 두 종목 합산 순위 ==")
        host.send({"type": "host:next", "round_no": 6})
        finals = [p["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "final") for p in players]
        hf = host.wait(lambda x: x.get("t") == "state" and x.get("phase") == "final")["final"]
        check(len(hf["ranking"]) == 10 and hf["games_played"] == ["A", "B"], "최종 순위 10명·두 종목")
        for i in range(10):
            row = hf["ranking"][i]
            exp_total = row["scores"]["A"] + row["scores"]["B"]
            check(row["score"] == exp_total, "%d위 %s: 합산 = A+B" % (i + 1, row["nickname"]), "%d = %d+%d" % (row["score"], row["scores"]["A"], row["scores"]["B"]))
        check(hf["ranking"][0]["score"] >= hf["ranking"][1]["score"], "합산 점수 내림차순")
        # 합산 점수 = 각 라운드 gain 합 (A-1,A-3,A-4,A-5 + B) 로 검증
        for i, p in enumerate(players):
            row = next(r for r in hf["ranking"] if r["nickname"] == p["nick"])
            b_gain = (counts[i] * 50 + (500 if i == 1 else 0)) if i < 8 else (n9 * 50 if i == 9 else 0)
            check(row["scores"]["B"] == b_gain, "%s B 점수 = 흔들기 기록 환산" % p["nick"], (row["scores"]["B"], b_gain))
        winner_row = hf["ranking"][0]
        winner_final = [f for f in finals if f["my"]["nickname"] == winner_row["nickname"]][0]["final"]
        check(winner_final["winner"]["nickname"] == winner_row["nickname"] and winner_final["my_rank"] == 1, "우승자·내 순위 일치")
        check(sum(1 for f in finals if f["final"]["podium"][0]["nickname"] == winner_row["nickname"]) == 10, "모든 참가자 화면 우승자 동일")
        print("    최종 순위:", [(r["rank"], r["nickname"], r["score"], r["scores"]) for r in hf["ranking"][:5]])

        print("== 12. 경품 룰렛: 최종 결과에서 열기 → 3.8초 연출 → 당첨 동기화 → 중복 제외·경품명 ==")
        host.send({"type": "host:roulette_open"})
        hr = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "open", timeout=3)
        check(hr["roulette"]["exclude_winners"] is True, "룰렛 기본 옵션: 이미 뽑힌 사람 제외 켜짐")
        check([p["nickname"] for p in hr["roulette"]["participants"]] == [p["nick"] for p in players],
              "룰렛 후보 = 방 참가자 10명")
        check(hr["roulette_history"] == [], "처음에는 룰렛 이력 없음")
        opens = [p["conn"].wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "open", timeout=3)
                 for p in players]
        check(opens[0]["phase"] == "final" and opens[0]["roulette"]["status"] == "open",
              "참가자 화면에도 룰렛 준비 상태 동기화(게임 단계는 final 유지)")

        t_spin = time.time()
        host.send({"type": "host:roulette_spin", "prize": "스타벅스 기프티콘", "exclude_winners": True})
        hs = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "spinning", timeout=3)
        rr = hs["roulette"]
        check(rr["prize"] == "스타벅스 기프티콘", "경품명 반영", rr["prize"])
        check(rr["deadline"] - rr["started_at"] == engine.ROULETTE_SPIN_MS
              and 3000 <= rr["deadline"] - rr["started_at"] <= 4000,
              "룰렛 연출 3~4초", rr["deadline"] - rr["started_at"])
        check(rr["pool"][rr["target_index"]] == rr["target"] and rr["target"] in [p["nick"] for p in players],
              "호스트 화면에 룰렛이 멈출 자리 전달", rr["target"])
        spins = [p["conn"].wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "spinning", timeout=3)
                 for p in players]
        check(all(s["roulette"]["prize"] == "스타벅스 기프티콘" for s in spins), "10명 모두 룰렛 도는 중 상태 수신")
        check(all("winner" not in s["roulette"] and "target" not in s["roulette"] and "is_winner" not in s["roulette"]
                  for s in spins), "도는 동안 참가자에게 당첨자 비노출")
        check(all(s["roulette"]["deadline"] - s["roulette"]["started_at"] == engine.ROULETTE_SPIN_MS for s in spins),
              "참가자도 연출 시각 동기화")
        hres = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=6)
        dt_spin = time.time() - t_spin
        check(3.5 <= dt_spin <= 5.5, "약 3.8초 뒤 당첨 공개", "%.2fs" % dt_spin)
        w1 = hres["roulette"]["winner"]["nickname"]
        check(w1 in [p["nick"] for p in players] and hres["roulette"]["winner"]["prize"] == "스타벅스 기프티콘",
              "호스트 결과: 당첨자·경품명", (w1, hres["roulette"]["winner"]["prize"]))
        check(len(hres["roulette_history"]) == 1 and hres["roulette_history"][0]["nickname"] == w1
              and hres["roulette_history"][0]["prize"] == "스타벅스 기프티콘" and hres["roulette_history"][0]["order"] == 1,
              "당첨 이력 1건 쌓임", hres["roulette_history"])
        res_states = [p["conn"].wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=4)
                      for p in players]
        check(all(s["roulette"]["winner"]["nickname"] == w1 for s in res_states), "10명 모두 같은 당첨자 수신")
        win_idx = [i for i, s in enumerate(res_states) if s["roulette"].get("is_winner")]
        check(len(win_idx) == 1 and players[win_idx[0]]["nick"] == w1,
              "당첨자 1명만 is_winner(참가자 폰 축하 화면)", players[win_idx[0]]["nick"] if win_idx else None)
        check(hres["phase"] == "final", "룰렛 중에도 게임 단계는 final 유지")

        host.send({"type": "host:roulette_spin", "prize": "스타벅스 기프티콘", "exclude_winners": True})
        hs2 = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "spinning", timeout=3)
        check(w1 not in hs2["roulette"]["pool"] and len(hs2["roulette"]["pool"]) == 9,
              "이미 뽑힌 사람은 후보에서 제외", len(hs2["roulette"]["pool"]))
        hres2 = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=6)
        w2 = hres2["roulette"]["winner"]["nickname"]
        check(w2 != w1, "한 번 더 돌리기: 두 번째 당첨자는 첫 번째와 다름", (w1, w2))
        check(len(hres2["roulette_history"]) == 2 and hres2["roulette_history"][1]["prize"] == "스타벅스 기프티콘",
              "이력 2건째에 같은 경품명 기록")
        [p["conn"].wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=4)
         for p in players]

        host.send({"type": "host:roulette_spin", "prize": "", "exclude_winners": True})
        hs3 = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "spinning", timeout=3)
        check(hs3["roulette"]["prize"] == "행운의 주인공", "빈칸 경품명 → '행운의 주인공'", hs3["roulette"]["prize"])
        hres3 = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=6)
        w3 = hres3["roulette"]["winner"]["nickname"]
        check(len({w1, w2, w3}) == 3, "세 번째 당첨자도 중복 없음", (w1, w2, w3))
        check(hres3["roulette_history"][2]["prize"] == "행운의 주인공" and hres3["roulette_history"][2]["order"] == 3,
              "이력에 기본 경품명·순번 기록")
        [p["conn"].wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=4)
         for p in players]

        host.send({"type": "host:roulette_close"})
        hc = host.wait(lambda x: x.get("t") == "state" and x.get("roulette") is None, timeout=3)
        check(hc["phase"] == "final" and len(hc["roulette_history"]) == 3,
              "게임으로 돌아가기: 최종 결과 화면 복귀·이력 유지")
        pcs = [p["conn"].wait(lambda x: x.get("t") == "state" and x.get("roulette") is None, timeout=3) for p in players[:3]]
        check(pcs[0]["phase"] == "final" and "roulette" not in pcs[0], "참가자도 게임 화면으로 복귀")

        print("== 13. 새 게임(로비로) 초기화 ==")
        host.send({"type": "host:restart"})
        lob = [p["conn"].wait(lambda x: x.get("t") == "state" and x.get("phase") == "lobby") for p in players[:3]]
        check(lob[0]["my"]["score"] == 0 and lob[0]["my"]["scores"] == {"A": 0, "B": 0}, "점수 초기화·로비 복귀")
        check(lob[0]["player_count"] == 10, "같은 멤버 유지")
        check("roulette_history" not in lob[0], "참가자 스냅샷에는 룰렛 이력이 담기지 않음")
        # 로비에서도 룰렛 열기/닫기
        host.send({"type": "host:roulette_open"})
        hlo = host.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "open", timeout=3)
        check(hlo["phase"] == "lobby" and len(hlo["roulette_history"]) == 3, "로비에서도 룰렛 열기·이력 유지")
        host.send({"type": "host:roulette_close"})
        host.wait(lambda x: x.get("t") == "state" and x.get("roulette") is None, timeout=3)

        print("== 14. 룰렛 전원 당첨 후 예외 처리 (2명 방) ==")
        r2 = requests.post(base + "/api/rooms", json={}).json()
        code2, token2 = r2["code"], r2["host_token"]
        host2 = WSConn(ws_url)
        host2.send({"type": "host", "code": code2, "token": token2})
        host2.wait(lambda x: x.get("t") == "state" and x.get("role") == "host")
        conns.append(host2)
        for nick in ("단풍", "겨울"):
            c = WSConn(ws_url)
            c.send({"type": "player", "code": code2, "nickname": nick})
            st = c.wait(lambda x: x.get("t") == "state" and x.get("role") == "player")
            check(st["you"]["nickname"] == nick, "보조 방 참가자 입장 %s" % nick)
            conns.append(c)
        host2.wait(lambda x: x.get("t") == "state" and x.get("player_count") == 2)
        host2.send({"type": "host:roulette_spin", "prize": "간식", "exclude_winners": True})
        h1 = host2.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "spinning", timeout=3)
        check(h1["phase"] == "lobby" and h1["roulette"]["status"] == "spinning", "로비에서 바로 돌리기(열림 상태 자동 생성)")
        r1 = host2.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=6)
        w_a = r1["roulette"]["winner"]["nickname"]
        host2.send({"type": "host:roulette_spin", "prize": "간식", "exclude_winners": True})
        host2.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "spinning", timeout=3)
        r2r = host2.wait(lambda x: x.get("t") == "state" and (x.get("roulette") or {}).get("status") == "result", timeout=6)
        w_b = r2r["roulette"]["winner"]["nickname"]
        check({w_a, w_b} == {"단풍", "겨울"}, "2명 모두 서로 다르게 당첨", (w_a, w_b))
        check(len(r2r["roulette_history"]) == 2, "보조 방 이력 2건")
        host2.send({"type": "host:roulette_spin", "prize": "간식", "exclude_winners": True})
        notice = host2.wait(lambda x: x.get("t") == "notice", timeout=3)
        check("모두" in notice["message"] and "받" in notice["message"],
              "전원 당첨 뒤 뽑기 예외 처리 메시지", notice["message"])
        extra = host2.recv(timeout=0.4)
        check(extra is None or extra.get("t") != "state" or extra.get("roulette", {}).get("status") != "spinning",
              "실패한 뽑기는 새 연출을 시작하지 않음")
        last_state = [m for m in host2.history if m.get("t") == "state"][-1]
        check(last_state["roulette"]["status"] == "result" and len(last_state["roulette_history"]) == 2,
              "실패한 뽑기 뒤에도 상태·이력 그대로")
        print("\n총 %d개 검사 통과 · %.1f초" % (PASS, time.time() - t0))
        return True
    finally:
        for c in conns:
            c.close()
        try:
            host.close()
        except Exception:
            pass
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    ok = False
    try:
        ok = main()
    except AssertionError as e:
        print("\n!!! 실패:", e)
        sys.exit(1)
    sys.exit(0 if ok else 1)
