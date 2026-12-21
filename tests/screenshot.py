# -*- coding: utf-8 -*-
"""브라우저(Playwright Chromium)로 호스트·참가자 화면을 휴대폰 폭(390×844)에서 실제로 열고
전체 흐름(로비 → 초성 퀴즈(텔레파시 단어 대결) → 흔들기 대결 → 최종 결과)을 진행하며 스크린샷을 저장한다.

- 종목 A: 초성만 보고 단어 1개 입력. 1라운드는 민수·지우·도윤이 같은 단어(3명 겹침 767점),
  서연이는 다른 단어(단독 300점) → '텔레파시 성공' / '혼자 다른 생각' 화면을 촬영한다.
  2라운드는 지우가 사전에 없는 단어(0점), 도윤이가 초성 불일치(0점) → 오답 화면을 촬영한다.
- 종목 B(흔들기 대결)의 가속도 센서는 Chromium 헤드리스에 없으므로, 테스트에서 합성 devicemotion
  이벤트(tests/motion_sim.js 와 같은 흔들기 파형)를 주입해 클라이언트 카운터·화면 전환을 실제로 구동한다.
  (실제 폰의 센서 정확도를 검증하는 것이 아니다.)
- 참가자 4명: 민수/지우/도윤/서연. 서연이는 흔들기에서 센서 이벤트를 주지 않아 "센서를 쓸 수 없어요" 화면을 확인한다.

실행 (이 샌드박스에서는 Chromium 라이브러리 경로가 필요):
  LD_LIBRARY_PATH=/workspace/tmp/pw/libs/usr/lib/x86_64-linux-gnu python3 tests/screenshot.py
"""
import argparse
import os
import re
import socket
import subprocess
import sys
import time
from collections import defaultdict

import requests
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "screenshots")
sys.path.insert(0, ROOT)

import engine  # noqa: E402

WORDS = engine.load_words()
CHO_INDEX = defaultdict(list)
for _w in WORDS:
    if 2 <= len(_w) <= 3:
        CHO_INDEX[engine.hangul_cho(_w)].append(_w)
for _c in CHO_INDEX:
    CHO_INDEX[_c].sort()

# 화면에 보여 줄 아이들 친화적인 대표 단어 (모두 data/words.txt 에 등록된 단어)
PREFERRED = {
    "ㄱㅈ": ["과자", "감자", "가족", "가지"], "ㄱㅂ": ["가방", "교복", "기분"], "ㄱㅁ": ["고무", "거미", "가면"],
    "ㄱㅎ": ["과학", "기회", "기호"], "ㅅㄱ": ["사과", "시간", "시계", "수건"], "ㅅㅈ": ["사자", "시장", "사진", "상자"],
    "ㅅㅇ": ["서울", "생일", "수영", "새우"], "ㅅㅂ": ["수박", "신발", "새벽"], "ㅅㅎ": ["시험", "신호", "사회"],
    "ㅅㅅ": ["세상", "소설", "사슴"], "ㅅㅌ": ["사탕", "식탁", "세탁"], "ㅇㅅ": ["우산", "의사", "음식", "염소"],
    "ㅇㅈ": ["우주", "의자", "안전", "왕자"], "ㅇㄹ": ["어른", "요리", "유리", "여름"], "ㅇㅎ": ["영화", "인형", "은혜"],
    "ㅇㄷ": ["운동", "우동", "온도"], "ㅇㅂ": ["이불", "일본", "왕비"], "ㅈㅇ": ["종이", "주인", "자유", "정원"],
    "ㅈㅅ": ["자석", "점수", "주소"], "ㅈㄱ": ["지구", "지갑", "전기"], "ㅈㅁ": ["자몽", "제목", "주문"],
    "ㅊㄱ": ["친구", "축구", "천국"], "ㅎㄱ": ["학교", "한국", "화가"], "ㅎㅅ": ["학생", "회사", "호수"],
    "ㅎㅂ": ["호박", "화분", "행복"], "ㅁㄹ": ["머리", "모래", "미래"], "ㅂㄷ": ["바다", "바둑", "벽돌"],
    "ㄷㅅ": ["동생", "도시", "대상"], "ㅍㅈ": ["포장", "편지", "피자"], "ㄷㅎ": ["대화", "동화", "대학"],
    "ㄱㅇㅇ": ["고양이", "금요일", "고아원"], "ㅎㄱㅇ": ["한가위", "한겨울", "한국어"],
    "ㅁㄱㄱ": ["물고기", "만국기"], "ㅈㄷㅊ": ["자동차", "전동차"], "ㅂㄱㄱ": ["배구공", "불고기", "북극곰"],
    "ㅇㄱㄱ": ["야구공", "열기구", "외교관"], "ㅂㄷㄱ": ["바닷가", "비둘기", "반달곰"],
    "ㅇㄹㅅ": ["요리사", "유람선", "어르신"], "ㄷㅍㅇ": ["단풍잎", "달팽이", "대포알"],
    "ㅅㅈㄱ": ["사진기", "사진관", "십자가"], "ㅌㅇㅇ": ["타이어", "토요일", "태양열"],
    "ㅎㅁㅇ": ["한마음", "현무암", "해맞이"], "ㄷㄹㅈ": ["다람쥐", "도라지", "다림질"],
    "ㄱㅂㅇ": ["거북이", "금붕어", "골뱅이"], "ㅅㅁㅇ": ["식물원", "식목일", "승무원"],
    "ㅈㄱㅇ": ["자가용", "재규어", "중국어"], "ㅇㄱㅅ": ["여객선", "연구소", "응급실"],
    "ㅈㅇㄱ": ["지우개", "주인공", "지원금"], "ㅎㅅㅇ": ["회사원", "해수욕", "희생양"],
    "ㄱㅎㅇ": ["경호원", "공휴일", "교환원"],
}
CHOSUNG = list("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")
VOWELS = list("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")

os.makedirs(SHOTS, exist_ok=True)

MOTION_SHIM = r"""
(function () {
  if (typeof window.DeviceMotionEvent === 'undefined') {
    window.DeviceMotionEvent = function DeviceMotionEvent(type, init) { return new Event(type); };
  }
  try { window.DeviceMotionEvent.requestPermission = function () { return Promise.resolve('granted'); }; } catch (e) {}
  window.__pqEmitMotion = function (z) {
    var ev = new Event('devicemotion');
    ev.accelerationIncludingGravity = { x: 0, y: 0, z: z };
    ev.acceleration = null;
    ev.interval = 16;
    window.dispatchEvent(ev);
  };
  window.__pqRestStart = function () {
    if (window.__pqRestTimer) return;
    window.__pqRestTimer = setInterval(function () {
      window.__pqEmitMotion(9.81 + (Math.random() - 0.5) * 0.2);
    }, 25);
  };
  window.__pqRestStop = function () { clearInterval(window.__pqRestTimer); window.__pqRestTimer = null; };
  window.__pqSynthStart = function (opts) {
    var t0 = performance.now();
    var shakes = [];
    var waveMs = opts.waveMs || 100;
    var amp = opts.amp || 15;
    for (var i = 0; i < opts.shakeCount; i++) shakes.push(opts.startMs + i * opts.periodMs);
    window.__pqSynthTimer = setInterval(function () {
      var t = performance.now() - t0;
      var mag = 9.81 + (Math.random() - 0.5) * 0.5;
      for (var j = 0; j < shakes.length; j++) {
        var p = t - shakes[j];
        if (p < 0 || p > waveMs) continue;
        mag += amp * Math.sin(Math.PI * p / waveMs);
      }
      window.__pqEmitMotion(Math.max(0.2, mag));
    }, 16);
  };
  window.__pqSynthStop = function () { clearInterval(window.__pqSynthTimer); window.__pqSynthTimer = null; };
})();
"""

CHECKS = []


def check(cond, label, detail=""):
    if cond:
        CHECKS.append(label)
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
    log = open(os.path.join(ROOT, "tests", ".server_screenshot.log"), "w")
    proc = subprocess.Popen([sys.executable, "-m", "gunicorn", "-c", "gunicorn.conf.py", "app:app"],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    for _ in range(120):
        try:
            if requests.get(base + "/healthz", timeout=0.5).status_code == 200:
                return proc, base
        except Exception:
            time.sleep(0.1)
    proc.terminate()
    raise RuntimeError("서버가 뜨지 않았어요")


def words_for(cho, n=3):
    pref = [w for w in PREFERRED.get(cho, []) if w in WORDS and engine.hangul_cho(w) == cho]
    rest = [w for w in CHO_INDEX[cho] if w not in pref]
    out = (pref + rest)[:n]
    assert len(out) >= n, (cho, out)
    return out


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


def submit_word(page, word, wait=True):
    """참가자 화면에서 실제로 입력하고 [이 단어 내기] 버튼을 누른다."""
    page.wait_for_selector("#answerInput", timeout=8000)
    page.fill("#answerInput", word)
    page.click("#submitWordBtn")
    if wait:
        # 마지막 제출자는 제출 완료 화면 대신 바로 공개 화면을 받는다.
        page.wait_for_selector("#myWord, .banner.good, .banner.gray, .banner.bad", timeout=8000)
    return word


def shot(page, name, full=True):
    path = os.path.join(SHOTS, name)
    page.screenshot(path=path, full_page=full)
    print("  [SHOT] %s" % name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--a", type=int, default=15, help="초성 퀴즈 문제 수")
    args = ap.parse_args()

    proc = None
    if args.base_url:
        base = args.base_url.rstrip("/")
    else:
        port = free_port()
        proc, base = start_server(port)
    print("대상:", base)

    js_errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-gpu"])

            def new_ctx(mobile=True, init_script=None):
                kw = dict(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                          locale="ko-KR", timezone_id="Asia/Seoul")
                if mobile:
                    kw.update(is_mobile=True, has_touch=True)
                ctx = browser.new_context(**kw)
                if init_script:
                    ctx.add_init_script(init_script)
                return ctx

            def track(page, name):
                page.on("pageerror", lambda e: js_errors.append("%s pageerror: %s" % (name, e)))
                page.on("console", lambda m: js_errors.append("%s console: %s" % (name, m.text)) if m.type == "error" else None)

            # ---------- 0) 랜딩 ----------
            ctx_land = new_ctx()
            land = ctx_land.new_page()
            track(land, "landing")
            land.goto(base + "/")
            land.wait_for_selector("#createBtn")
            shot(land, "00_landing.png")
            ctx_land.close()

            # ---------- 1) 호스트: 방 만들기 ----------
            ctx_host = new_ctx()
            host = ctx_host.new_page()
            track(host, "host")
            host.goto(base + "/host")
            host.wait_for_selector("#roomCode", timeout=10000)
            m = re.search(r"/host/([A-Z0-9]{6})", host.url)
            check(m is not None, "호스트가 방을 만들고 호스트 화면으로 이동", host.url)
            code = m.group(1)
            shot(host, "01_host_lobby_empty.png")
            host.select_option("#countASelect", str(args.a))
            time.sleep(0.2)

            # ---------- 2) 참가자 4명 입장 ----------
            nicks = ["민수", "지우", "도윤", "서연"]
            players = []
            for i, nick in enumerate(nicks):
                ctx = new_ctx(mobile=True, init_script=MOTION_SHIM)
                pg = ctx.new_page()
                track(pg, "player:" + nick)
                pg.goto(base + "/play/" + code)
                pg.wait_for_selector("#nickInput", timeout=8000)
                if i == 0:
                    shot(pg, "02_player_join.png")
                pg.fill("#nickInput", nick)
                pg.click("#joinBtn")
                pg.wait_for_selector("#myNick", timeout=8000)
                if i == 0:
                    shot(pg, "03_player_lobby.png")
                players.append({"nick": nick, "ctx": ctx, "page": pg})
            host.wait_for_function("document.querySelectorAll('#lobbyPlayers .pill').length === 4", timeout=8000)
            time.sleep(0.3)
            shot(host, "04_host_lobby_players.png")

            # ---------- 3) 게임 시작 → 초성 퀴즈(텔레파시 단어 대결) ----------
            host.click("#startBtn")
            host.wait_for_selector("#revealBtn", timeout=8000)
            total_a = args.a
            round_words = {}
            prev_qid = None
            for r in range(1, total_a + 1):
                host.wait_for_selector(".question-card[data-cho]", timeout=8000)
                qid = host.get_attribute(".question-card[data-qid]", "data-qid")
                cho = host.get_attribute(".question-card[data-qid]", "data-cho")
                w1, w2, w3 = words_for(cho, 3)
                round_words[r] = (qid, cho, w1, w2, w3)
                for pl in players:
                    pl["page"].wait_for_selector('.question-card[data-qid="%s"]' % qid, timeout=8000)
                print("  라운드 %d/%d: %s 초성 %s → 단어 %s / %s" % (r, total_a, qid, cho, w1, w2))

                if r == 1:
                    time.sleep(0.35)
                    shot(host, "05_host_quiz_question.png")
                    shot(players[0]["page"], "06_player_quiz_input.png")
                    # 민수: 단어 입력 → 제출 완료 대기 화면
                    submit_word(players[0]["page"], w1)
                    time.sleep(0.15)
                    shot(players[0]["page"], "07_player_quiz_submitted.png")
                    # 지우·도윤: 같은 단어 w1 (3명 겹침), 서연: 다른 단어 w2 (단독)
                    submit_word(players[1]["page"], w1)
                    submit_word(players[2]["page"], w1)
                    time.sleep(0.2)
                    shot(host, "08_host_quiz_progress.png")
                    submit_word(players[3]["page"], w2)
                elif r == 2:
                    submit_word(players[0]["page"], w1)
                    submit_word(players[3]["page"], w2)
                    fake = nonsense_for_cho(cho)
                    wrong = wrong_cho_word(cho)
                    round_words[r] = (qid, cho, w1, w2, fake, wrong)
                    submit_word(players[1]["page"], fake)    # 사전에 없는 단어 → 0점
                    submit_word(players[2]["page"], wrong)   # 초성 불일치 → 0점
                else:
                    # 빠르게 진행: 4명 모두 같은 단어(1,000점)
                    for pl in players:
                        submit_word(pl["page"], w1)

                host.wait_for_selector("#nextBtn", timeout=8000)
                time.sleep(0.3)
                if r == 1:
                    shot(players[0]["page"], "09_player_quiz_reveal_telepathy.png")
                    shot(players[3]["page"], "10_player_quiz_reveal_solo.png")
                    shot(host, "11_host_quiz_reveal.png")
                    t_m = players[0]["page"].inner_text(".banner")
                    t_s = players[3]["page"].inner_text(".banner")
                    check("텔레파시 성공" in t_m and "767" in t_m, "3명 겹침(유효 4명) → '텔레파시 성공' 767점 배너",
                          t_m.replace("\n", " / ")[:60])
                    check("혼자 다른 생각" in t_s and "300" in t_s, "단독 단어 → '혼자 다른 생각' 300점 배너",
                          t_s.replace("\n", " / ")[:60])
                    host_words = host.inner_text("#topWords")
                    check(w1 in host_words and "3명 겹침" in host_words, "호스트 인기 단어 순위에 1위 단어·3명 표시",
                          host_words.replace("\n", " ")[:80])
                    # 내 순위 카드: 내가 낸 단어 표시
                    check(players[0]["page"].inner_text("#revealMyWord") == w1, "참가자 공개 화면에 내가 낸 단어 표시")
                elif r == 2:
                    qid2, cho2, w1_2, w2_2, fake, wrong = round_words[2]
                    shot(players[1]["page"], "12_player_quiz_reveal_not_in_dict.png")
                    shot(players[2]["page"], "13_player_quiz_reveal_cho_mismatch.png")
                    shot(host, "14_host_quiz_reveal_errors.png")
                    t_f = players[1]["page"].inner_text(".banner")
                    t_w = players[2]["page"].inner_text(".banner")
                    check("사전에 없는 단어" in t_f and "0점" in t_f, "사전에 없는 단어 → 0점 배너",
                          t_f.replace("\n", " / ")[:60])
                    check("초성이 맞지 않아요" in t_w and "0점" in t_w, "초성 불일치 → 0점 배너",
                          t_w.replace("\n", " / ")[:60])
                host.click("#nextBtn")
                if r < total_a:
                    host.wait_for_function(
                        "(prev) => { const e = document.querySelector('.question-card[data-qid]'); return e && e.getAttribute('data-qid') !== prev; }",
                        arg=qid, timeout=8000)
            check(len(round_words) == total_a, "초성 퀴즈 %d문제 완주" % total_a)

            # ---------- 4) 흔들기 대결 intro ----------
            host.wait_for_selector("#jumpBeginBtn", timeout=8000)
            time.sleep(0.3)
            shot(host, "15_host_jump_intro.png")
            players[0]["page"].wait_for_selector(".jump-emoji", timeout=8000)
            time.sleep(0.3)
            shot(players[0]["page"], "16_player_jump_intro.png")

            host.click("#jumpBeginBtn")
            for pl in players:
                pl["page"].wait_for_selector("#jumpStartBtn", timeout=8000)
            time.sleep(0.3)
            shot(players[0]["page"], "17_player_jump_ready.png")
            shot(host, "18_host_jump_waiting.png")

            synth_plan = {0: {"shakeCount": 26, "periodMs": 520, "startMs": 250},
                          1: {"shakeCount": 18, "periodMs": 720, "startMs": 300},
                          2: {"shakeCount": 10, "periodMs": 1200, "startMs": 400}}
            for i in (0, 1, 2):
                pg = players[i]["page"]
                pg.click("#jumpStartBtn")
                pg.evaluate("window.__pqRestStart()")
            players[3]["page"].click("#jumpStartBtn")    # 서연: 센서 이벤트 없음 → 실패 안내

            time.sleep(0.7)
            shot(players[0]["page"], "19_player_jump_countdown.png")
            for i in (0, 1, 2):
                pg = players[i]["page"]
                pg.wait_for_selector("#jumpCountNum", timeout=8000)
                pg.evaluate("window.__pqRestStop()")
                pg.evaluate("(o) => window.__pqSynthStart(o)", synth_plan[i])

            p4 = players[3]["page"]
            p4.wait_for_selector("#sensorErrorBox", timeout=10000)
            time.sleep(0.3)
            shot(p4, "20_player_jump_sensor_error.png")
            check("센서" in p4.inner_text("#sensorErrorBox"), "센서를 쓸 수 없는 폰에 안내 표시", p4.inner_text("#sensorErrorBox")[:40])

            time.sleep(6.5)
            cnt_mid = int(players[0]["page"].inner_text("#jumpCountNum") or 0)
            time_str = players[0]["page"].inner_text("#jumpTimeNum")
            shot(players[0]["page"], "21_player_jump_jumping.png")
            shot(host, "22_host_jump_progress.png")
            check(cnt_mid >= 8, "흔들기 중 실시간 카운트 표시", "7초쯤 %d회 · 남은 %s초" % (cnt_mid, time_str))

            p1 = players[0]["page"]
            p1.wait_for_selector(".banner.good", timeout=14000)
            time.sleep(0.3)
            shot(p1, "23_player_jump_reveal.png")
            shot(players[1]["page"], "24_player_jump_reveal_2.png")
            host.wait_for_selector("#nextBtn", timeout=8000)
            time.sleep(0.3)
            shot(host, "25_host_jump_reveal.png")
            final_txt = p1.inner_text(".banner.good")
            check("26회" in final_txt, "합성 흔들기 26회 → 화면 결과 26회", final_txt.replace("\n", " / ")[:50])
            b_txt = players[1]["page"].inner_text(".banner.good")
            check("18회" in b_txt, "합성 흔들기 18회 → 화면 결과 18회", b_txt.replace("\n", " / ")[:50])

            # ---------- 5) 최종 결과 ----------
            host.click("#nextBtn")
            host.wait_for_selector("#restartBtn", timeout=8000)
            time.sleep(0.4)
            shot(host, "26_host_final.png")
            p1.wait_for_selector("#winnerName", timeout=8000)
            time.sleep(0.4)
            shot(p1, "27_player_final.png")
            p2 = players[1]["page"]
            p2.wait_for_selector("#myFinalRank", timeout=8000)
            time.sleep(0.3)
            shot(p2, "28_player_final_2.png")

            host.set_viewport_size({"width": 900, "height": 1200})
            time.sleep(0.4)
            shot(host, "29_host_final_wide.png")

            winner = host.inner_text(".winner-name")
            check(len(winner) > 2, "최종 우승자 표시", winner.replace("\n", " "))
            host_txt = host.inner_text("#app")
            check("최종 순위" in host_txt and "합산" in host_txt, "최종 순위표(두 종목 합산) 표시")

            # ---------- 6) 경품 룰렛 (럭키드로우) ----------
            host.set_viewport_size({"width": 390, "height": 844})
            time.sleep(0.2)
            host.click("#rouletteOpenBtn")
            host.wait_for_selector("#rouletteSpinBtn", timeout=8000)
            time.sleep(0.3)
            shot(host, "30_host_roulette_setup.png")
            shot(p1, "31_player_roulette_preparing.png")
            check(host.is_checked("#rouletteExclude"), "룰렛 '이미 뽑힌 사람 제외' 기본 켜짐")
            check("참가자 4명" in host.inner_text("#roulettePoolInfo"), "룰렛 후보 4명 표시",
                  host.inner_text("#roulettePoolInfo"))
            host.fill("#roulettePrize", "스타벅스 기프티콘")
            time.sleep(0.2)
            shot(host, "32_host_roulette_setup_filled.png")
            host.click("#rouletteSpinBtn")
            host.wait_for_selector("#rouletteWaiting", timeout=8000)
            time.sleep(1.0)
            shot(host, "33_host_roulette_spinning.png")
            p1.wait_for_selector("#rouletteSpinning", timeout=8000)
            time.sleep(0.3)
            shot(p1, "34_player_roulette_spinning.png")
            wait_txt = p1.inner_text("#rouletteWaiting")
            check("두근두근 추첨 중..." in wait_txt, "참가자 폰에 '두근두근 추첨 중...' 표시", wait_txt)
            host.wait_for_selector("#rouletteWinner", timeout=8000)
            time.sleep(0.4)
            shot(host, "35_host_roulette_result.png")
            win_msg = host.inner_text("#rouletteWinner")
            check("님 당첨!" in win_msg, "호스트 룰렛 당첨자 표시", win_msg)
            hist_txt = host.inner_text("#rouletteHistory")
            check("스타벅스 기프티콘" in hist_txt, "호스트 당첨 이력에 경품명 표시", hist_txt.replace("\n", " ")[:80])
            winner_idx = None
            for i, pl in enumerate(players):
                pg = pl["page"]
                pg.wait_for_selector("#rouletteWin, #rouletteLose", timeout=8000)
                if pg.query_selector("#rouletteWin"):
                    winner_idx = i
            check(winner_idx is not None, "참가자 중 한 명이 당첨 축하 화면")
            for i, pl in enumerate(players):
                pg = pl["page"]
                if i == winner_idx:
                    t = pg.inner_text("#rouletteWinTitle")
                    check("🎉 축하해요! 당첨!" in t, "당첨자 폰: '🎉 축하해요! 당첨!'", t)
                    check("스타벅스 기프티콘" in pg.inner_text("#roulettePrizeName"), "당첨자 폰에 경품명 표시")
                    shot(pg, "36_player_roulette_winner.png")
                else:
                    t = pg.inner_text("#rouletteWinnerMsg")
                    check(t.endswith("님 당첨! 👏"), "비당첨자 폰: 'OOO님 당첨! 👏'", t)
                    check("스타벅스 기프티콘" in pg.inner_text("#roulettePrizeName"), "비당첨자 폰에도 경품명 표시")
                    if i == (winner_idx + 1) % len(players):
                        shot(pg, "37_player_roulette_other.png")
            # 한 번 더 돌리기 → 이미 뽑힌 사람 제외하고 두 번째 당첨
            host.click("#rouletteAgainBtn")
            host.wait_for_selector("#rouletteWaiting", timeout=8000)
            host.wait_for_selector("#rouletteWinner", timeout=8000)
            time.sleep(0.4)
            hist_txt2 = host.inner_text("#rouletteHistory")
            check(hist_txt2.count("스타벅스 기프티콘") == 2, "한 번 더 돌리기: 이력 2건 쌓임",
                  hist_txt2.replace("\n", " ")[:100])
            check("당첨 이력 (2명)" in host.inner_text("#app"), "호스트 이력 제목 2명")
            shot(host, "38_host_roulette_result2.png")
            # 게임으로 돌아가기 → 최종 결과 화면 복귀
            host.click("#rouletteCloseBtn")
            host.wait_for_selector("#restartBtn", timeout=8000)
            check("최종 순위" in host.inner_text("#app"), "게임으로 돌아가기 → 최종 결과 화면 복귀")
            check("당첨 이력" in host.inner_text("#app"), "최종 화면에도 당첨 이력 카드 표시")
            for pl in players:
                pl["page"].wait_for_selector("#myFinalRank", timeout=8000)
            shot(host, "39_host_final_with_history.png")

            browser.close()
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()

    if js_errors:
        print("자바스크립트 오류:", js_errors[:10])
        raise AssertionError("브라우저 콘솔/페이지 오류 %d건" % len(js_errors))
    print("\n스크린샷 저장 위치:", SHOTS)
    files = sorted(f for f in os.listdir(SHOTS) if f.endswith(".png"))
    print("생성된 스크린샷 %d개:" % len(files), ", ".join(files))
    print("통과한 화면 검사 %d개 · JS 오류 0건" % len(CHECKS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
