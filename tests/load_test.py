# -*- coding: utf-8 -*-
"""50명 가상 참가자 부하 테스트 — 종목 A(초성 퀴즈 · 텔레파시 단어 대결) 10문제 + 종목 B(흔들기 대결) 1판.

종목 A 규칙(검증 대상):
  - 초성만 출제 → 참가자마다 초성에 맞는 사전 단어 1개를 제출
  - 같은 단어를 낸 사람이 많을수록 고득점:
        gain = 300 + round(700 * (같은 단어 인원 - 1) / max(1, 유효 응답자 - 1))
    (혼자 300점, 전원 일치 1,000점, 오답·미제출 0점)

측정 항목
  - 입장(connect→joined) 지연
  - 문제 시작 방송(호스트가 넘김 → 참가자 화면 도착) 지연
  - 답 제출 ack(제출 → 내 화면 반영) 지연, 마지막 제출 → 결과 공개 방송 지연
  - 제한시간 종료 → 자동 공개 지연 (한 문제는 아무도 답하지 않고 20초를 기다림)
  - 흔들기 시작/기록 제출 ack 지연, 흔들기 공개 방송 지연
  - 오류 수(서버 error/notice, 연결 끊김), 최종 순위·점수 정합성(겹침 공식 포함)

실행:
  cd game/party-quiz && python3 tests/load_test.py                # gunicorn 자동 기동 후 50명
  python3 tests/load_test.py --base-url http://127.0.0.1:8000     # 이미 띄운 서버에 붙기
"""
import argparse
import json
import os
import random
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import engine  # noqa: E402
from wsclient import WSConn  # noqa: E402

JUMP = engine.load_jump()
WORDS = engine.load_words()
CHO_INDEX = defaultdict(list)
for _w in WORDS:
    if 2 <= len(_w) <= 3:
        CHO_INDEX[engine.hangul_cho(_w)].append(_w)
for _c in CHO_INDEX:
    CHO_INDEX[_c].sort()


def pct(values, p):
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * p / 100.0
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def stats(values):
    v = [x for x in values if x is not None]
    if not v:
        return {"n": 0}
    return {"n": len(v), "mean": round(statistics.mean(v), 2), "p50": round(pct(v, 50), 2),
            "p95": round(pct(v, 95), 2), "p99": round(pct(v, 99), 2), "max": round(max(v), 2)}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(port, mode):
    env = dict(os.environ, PORT=str(port))
    log = open(os.path.join(ROOT, "tests", ".server_load.log"), "w")
    if mode == "gunicorn":
        cmd = [sys.executable, "-m", "gunicorn", "-c", "gunicorn.conf.py", "app:app"]
    else:
        cmd = [sys.executable, "app.py"]
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    for _ in range(120):
        try:
            if requests.get(base + "/healthz", timeout=0.5).status_code == 200:
                return proc, base
        except Exception:
            time.sleep(0.1)
    proc.terminate()
    raise RuntimeError("서버가 뜨지 않았어요")


def group_plan(n, sizes):
    """참가자 i → 단어 그룹 번호. sizes=[10,10,...] 처럼 그룹별 인원."""
    assert sum(sizes) == n, (sum(sizes), n)
    out = []
    for g, cnt in enumerate(sizes):
        out.extend([g] * cnt)
    return out


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.join = []
        self.q_fanout = []          # host send → player receives question state
        self.answer_ack = []
        self.last_answer_to_reveal = []
        self.timeout_reveal_delay = []
        self.jump_q_fanout = []
        self.jump_start_ack = []
        self.jump_finish_ack = []
        self.jump_last_finish_to_reveal = []
        self.final_fanout = []
        self.intro_fanout = []
        self.errors = []
        self.disconnects = []
        self.rounds = {}
        self.player_results = {}
        self.final_ranking = None
        self.final_my = {}

    def add(self, name, value):
        with self.lock:
            getattr(self, name).append(value)


class VirtualPlayer(threading.Thread):
    def __init__(self, idx, ws_url, code, nickname, plan, metrics, barrier, cho_index):
        super().__init__(daemon=True)
        self.idx = idx
        self.ws_url = ws_url
        self.code = code
        self.nickname = nickname
        self.plan = plan            # {round_no: behavior}
        self.m = metrics
        self.barrier = barrier
        self.cho_index = cho_index
        self.conn = None
        self.token = None
        self.player_id = None
        self.done = threading.Event()
        self.round_reveal = {}      # round_no -> Event
        self.round_question = {}
        self.round_lock = threading.Lock()
        self.scores = {"A": 0, "B": 0}
        self.time_sum = {"A": 0, "B": 0}
        self.gains = defaultdict(dict)
        self.word_sent = defaultdict(dict)
        self.b_results = {}
        self.final = None
        self.my_rank = None
        self.error = None
        self.q_recv = {}           # round_no -> perf_counter (문제 상태 도착 시각)
        self.rng = random.Random(1000 + idx)
        for ev in plan:
            self.round_reveal[ev] = threading.Event()
            self.round_question[ev] = threading.Event()

    # ---- helpers
    def recv_loop_step(self, pred, timeout):
        end = time.time() + timeout
        while time.time() < end:
            m = self.conn.recv(timeout=min(0.2, max(0.01, end - time.time())))
            if m is None:
                if self.conn.closed:
                    raise ConnectionError("closed")
                continue
            if self.handle_generic(m):
                continue
            if pred(m):
                return m
        raise TimeoutError("timeout waiting")

    def handle_generic(self, m):
        t = m.get("t")
        if t == "error":
            self.m.errors.append({"player": self.nickname, "msg": m.get("message"), "action": m.get("action")})
            return True
        if t == "notice":
            self.m.errors.append({"player": self.nickname, "msg": m.get("message"), "code": m.get("code")})
            return True
        return False

    # ---- main loop (event-driven by round)
    def run(self):
        try:
            t0 = time.perf_counter()
            self.conn = WSConn(self.ws_url)
            self.conn.send({"type": "player", "code": self.code, "nickname": self.nickname})
            st = self.recv_loop_step(lambda m: m.get("t") == "state" and m.get("role") == "player", 15)
            self.m.add("join", (time.perf_counter() - t0) * 1000.0)
            self.token = st["you"]["token"]
            self.player_id = st["you"]["id"]
            self.barrier.wait(timeout=30)      # 전원 입장 대기

            last_phase = st.get("phase")
            while last_phase != "final":
                m = self.conn.recv(timeout=0.5)
                if m is None:
                    if self.conn.closed:
                        raise ConnectionError("closed by server")
                    continue
                if self.handle_generic(m):
                    continue
                if m.get("t") != "state":
                    continue
                phase = m.get("phase")
                if phase == "question":
                    rno = m["round_no"]
                    if rno in self.round_question and not self.round_question[rno].is_set():
                        self.q_recv[rno] = time.perf_counter()
                        self.round_question[rno].set()
                        self.on_question(m)
                elif phase == "intro":
                    pass
                elif phase == "reveal":
                    rno = m["round_no"]
                    self.record_reveal(m)
                    ev = self.round_reveal.get(rno)
                    if ev is not None and not ev.is_set():
                        ev.set()
                elif phase == "final":
                    self.final = m.get("final")
                    self.m.final_fanout.append(None)   # 자리만 잡음(아래에서 덮어씀)
                    self.my_rank = m["my"]["rank"]
                    self.m.final_my[self.nickname] = {"rank": m["my"]["rank"], "score": m["my"]["score"],
                                                      "scores": m["my"]["scores"]}
                    last_phase = "final"
        except Exception as e:                      # noqa: BLE001
            self.error = "%s: %s" % (type(e).__name__, e)
            self.m.disconnects.append({"player": self.nickname, "error": self.error})
        finally:
            self.done.set()
            if self.conn:
                self.conn.close()

    def on_question(self, m):
        rno = m["round_no"]
        beh = self.plan[rno]
        if beh["game"] == "A":
            self.do_answer_round(m, beh)
        else:
            self.do_jump_round(m, beh)

    def do_answer_round(self, m, beh):
        rno = m["round_no"]
        q = m["question"]
        if beh["kind"] == "timeout":
            # 아무것도 하지 않는다: 제한시간 종료 자동 공개를 기다림
            return
        words = self.cho_index[q["cho"]]
        word = words[beh["group"] % len(words)]
        self.word_sent[rno][self.nickname] = word
        delay = self.rng.uniform(0.12, 0.65)
        time.sleep(delay)
        t_send = time.perf_counter()
        self.conn.send({"type": "player:answer", "text": word})
        self.m.rounds.setdefault("last_answer_send", {})[rno] = max(
            self.m.rounds.setdefault("last_answer_send", {}).get(rno, 0.0), t_send)
        # ack: 내 화면에 answered=True 가 반영된 state
        end = time.time() + 5
        while time.time() < end:
            a = self.conn.recv(timeout=0.2)
            if a is None:
                continue
            if self.handle_generic(a):
                continue
            if a.get("t") == "state" and a.get("phase") == "question" and a.get("round_no") == rno and a["my"]["answered"]:
                self.m.add("answer_ack", (time.perf_counter() - t_send) * 1000.0)
                return
            if a.get("t") == "state" and a.get("phase") == "reveal":
                # 이미 공개가 먼저 온 경우 (마지막 응답자)
                self.m.add("answer_ack", (time.perf_counter() - t_send) * 1000.0)
                self.record_reveal(a)
                ev = self.round_reveal.get(rno)
                if ev is not None and not ev.is_set():
                    ev.set()
                return
        raise TimeoutError("answer ack timeout round %d" % rno)

    def do_jump_round(self, m, beh):
        rno = m["round_no"]
        # 시작
        t_start_send = time.perf_counter()
        self.conn.send({"type": "player:jump_start"})
        st = self.recv_loop_step(lambda x: x.get("t") == "state" and ((x.get("my") or {}).get("jump") or {}).get("state") == "jumping", 5)
        self.m.add("jump_start_ack", (time.perf_counter() - t_start_send) * 1000.0)
        jp = st["my"]["jump"]
        # 서버 deadline 기준으로 15초 뒤 기록 제출
        offset = st["server_now"] / 1000.0 - time.time()
        wait_s = max(0.0, jp["deadline"] / 1000.0 + offset - time.time()) + self.rng.uniform(0.0, 0.25)
        if beh["kind"] == "cheater":
            wait_s = 3.0
            count = 500
        else:
            count = beh["count"]
        time.sleep(max(0.0, wait_s))
        t_fin_send = time.perf_counter()
        self.conn.send({"type": "player:jump_finish", "count": count})
        self.m.rounds.setdefault("last_finish_send", {})[rno] = max(
            self.m.rounds.setdefault("last_finish_send", {}).get(rno, 0.0), t_fin_send)
        st2 = self.recv_loop_step(lambda x: x.get("t") == "state" and ((x.get("my") or {}).get("jump") or {}).get("state") == "finished", 5)
        self.m.add("jump_finish_ack", (time.perf_counter() - t_fin_send) * 1000.0)
        self.b_results["sent"] = count
        self.b_results["server"] = st2["my"]["jump"]
        if st2.get("phase") == "reveal":
            # 마지막으로 제출한 참가자는 finished ack 대신 바로 공개 상태를 받는다
            self.record_reveal(st2)
            ev = self.round_reveal.get(rno)
            if ev is not None and not ev.is_set():
                ev.set()

    def record_reveal(self, m):
        rno = m["round_no"]
        if rno in self.gains:
            return
        my = m["my"]
        res = my.get("result") or {}
        self.gains[rno] = {"gain": res.get("gain", 0), "elapsed": res.get("elapsed_ms"),
                           "status": res.get("status"), "count": res.get("count"),
                           "word": res.get("word"), "reason": res.get("reason"),
                           "total_valid": res.get("total_valid"),
                           "capped": res.get("capped"), "capped_raw": res.get("raw_count")}
        self.scores = dict(my["scores"])
        # 이번 라운드 공개 메시지 요약(첫 수신 기준)
        self.m.rounds.setdefault("reveal_msgs", {}).setdefault(rno, m.get("reveal"))
        t_recv = time.perf_counter()
        self.m.rounds.setdefault("reveal_recv", defaultdict(dict))[rno][self.nickname] = t_recv
        beh = self.plan[rno]
        if beh["game"] == "A":
            if res.get("status") == "valid":
                self.time_sum["A"] += (res.get("elapsed_ms") or 0)
        else:
            if res.get("status") == "finished":
                self.time_sum["B"] += min(res.get("elapsed_ms") or 0, JUMP["duration_ms"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--players", type=int, default=50)
    ap.add_argument("--a", type=int, default=10, help="종목 A 문제 수")
    ap.add_argument("--b", type=int, default=1, help="종목 B 판 수(항상 1)")
    ap.add_argument("--timeout-round", type=int, default=5, help="답하지 않고 20초 자동 공개를 기다릴 A 라운드 번호 (0=없음)")
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--server", default="gunicorn", choices=["gunicorn", "dev"])
    ap.add_argument("--out", default=os.path.join(ROOT, "tests", "load_result.json"))
    args = ap.parse_args()

    proc = None
    if args.base_url:
        base = args.base_url.rstrip("/")
        port = int(base.rsplit(":", 1)[1])
    else:
        port = free_port()
        proc, base = start_server(port, args.server)
    ws_url = "ws://127.0.0.1:%d/ws" % port
    print("대상: %s · 참가자 %d명 · A %d문제 + B 1판 (timeout round: %s)" % (base, args.players, args.a, args.timeout_round))

    world = {"t0": time.perf_counter()}
    try:
        room = requests.post(base + "/api/rooms", json={}).json()
        code, host_token = room["code"], room["host_token"]

        host = WSConn(ws_url)
        host.send({"type": "host", "code": code, "token": host_token})
        host.wait(lambda m: m.get("t") == "state" and m.get("phase") == "lobby", timeout=5)

        # 라운드별 행동 계획: 참가자들은 (한 라운드에서) 최대 5가지 단어로 나뉘어 겹침 정도를 만든다.
        n = args.players
        PATTERNS = [
            [10, 10, 10, 10, 10],     # r1: 5종 각 10명
            [n],                      # r2: 전원 같은 단어 (1,000점)
            [25, 15, 7, 3],           # r3: 25/15/7/3
            [35, 15],                 # r4: 35/15
            None,                     # r5: 아무도 답하지 않음 (20초 자동 공개)
            [25, 25],                 # r6: 25/25
            [30, 20],                 # r7: 30/20
            [45, 5],                  # r8: 45/5
            [10, 10, 10, 10, 10],     # r9: 5종 각 10명
            [35, 10, 5],              # r10: 35/10/5
        ]
        plan = {}
        for r in range(1, args.a + 1):
            if args.timeout_round and r == args.timeout_round:
                plan[r] = {"game": "A", "kind": "timeout"}
            else:
                pat = PATTERNS[(r - 1) % len(PATTERNS)]
                if pat is None:
                    pat = [n]
                if sum(pat) != n:
                    # 참가자 수가 50이 아니면 비슷하게 맞춘다
                    pat = [n]
                plan[r] = {"game": "A", "kind": "answer", "groups": group_plan(n, pat)}
        if args.b:
            plan[args.a + 1] = {"game": "B", "kind": "jump"}

        metrics = Metrics()
        barrier = threading.Barrier(args.players + 1)
        players = []
        t_connect = time.perf_counter()
        for i in range(args.players):
            nick = "참가자%02d" % (i + 1)
            p_plan = {}
            for r, beh in plan.items():
                if beh["game"] == "A":
                    if beh["kind"] == "timeout":
                        p_plan[r] = {"game": "A", "kind": "timeout"}
                    else:
                        p_plan[r] = {"game": "A", "kind": "answer", "group": beh["groups"][i]}
                else:
                    if i == args.players - 1:
                        p_plan[r] = {"game": "B", "kind": "cheater"}
                    else:
                        p_plan[r] = {"game": "B", "kind": "jump", "count": 22 + (i * 7) % 23}   # 22~44회
            p = VirtualPlayer(i, ws_url, code, nick, p_plan, metrics, barrier, CHO_INDEX)
            players.append(p)
            p.start()
        barrier.wait(timeout=30)     # 전원 입장
        t_joined = time.perf_counter()
        print("입장 완료: %d명, %.2fs 소요" % (args.players, t_joined - t_connect))

        t_start_sent = time.perf_counter()
        host.send({"type": "host:start", "games": ["A", "B"] if args.b else ["A"], "counts": {"A": args.a}})

        host_states = []
        host_round = {"cur": None, "deadline_local": None, "phase": None, "round_no": None}

        def drain_host(timeout=0.05):
            m = host.recv(timeout=timeout)
            while m is not None:
                if m.get("t") == "state":
                    host_states.append(m)
                    host_round["phase"] = m.get("phase")
                    host_round["round_no"] = m.get("round_no")
                    if m.get("phase") == "question":
                        host_round["deadline_local"] = time.perf_counter() + (m["deadline"] - m["server_now"]) / 1000.0
                m = host.recv(timeout=0.0)

        def wait_host(pred, timeout=10):
            end = time.time() + timeout
            while time.time() < end:
                for m in host_states:
                    if pred(m):
                        return m
                drain_host(0.05)
            raise TimeoutError("host wait timeout")

        wait_host(lambda m: m.get("phase") == "question" and m.get("round_no") == 1, 10)
        deadline = time.time() + 10
        while time.time() < deadline and not all(p.round_question[1].is_set() for p in players):
            drain_host(0.01)
        for p in players:
            if 1 in p.q_recv:
                metrics.add("q_fanout", (p.q_recv[1] - t_start_sent) * 1000.0)

        total_rounds = args.a + (1 if args.b else 0)
        for r in range(1, total_rounds + 1):
            beh = plan[r]
            deadline = time.time() + 10
            while time.time() < deadline and not all(p.round_question[r].is_set() for p in players):
                drain_host(0.02)
            got = sum(1 for p in players if p.round_question[r].is_set())
            if got != args.players:
                print("  라운드 %d: 문제 수신 %d/%d" % (r, got, args.players))
            if beh["kind"] == "timeout":
                deadline = time.time() + 30
                while time.time() < deadline and not all(p.round_reveal[r].is_set() for p in players):
                    drain_host(0.05)
                dl = host_round["deadline_local"]
                for p in players:
                    tr = metrics.rounds.get("reveal_recv", {}).get(r, {}).get(p.nickname)
                    if tr is not None and dl is not None:
                        metrics.add("timeout_reveal_delay", (tr - dl) * 1000.0)
            else:
                deadline = time.time() + 30
                while time.time() < deadline and not all(p.round_reveal[r].is_set() for p in players):
                    drain_host(0.02)
            missing = [p.nickname for p in players if not p.round_reveal[r].is_set()]
            if missing:
                raise RuntimeError("라운드 %d 공개를 못 받은 참가자: %s" % (r, missing[:5]))
            rev = metrics.rounds.get("reveal_recv", {}).get(r, {})
            t_last = None
            if beh["kind"] == "timeout":
                pass
            elif beh["game"] == "A":
                t_last = metrics.rounds.get("last_answer_send", {}).get(r)
                for nick, t in rev.items():
                    metrics.add("last_answer_to_reveal", (t - t_last) * 1000.0)
            else:
                t_last = metrics.rounds.get("last_finish_send", {}).get(r)
                for nick, t in rev.items():
                    metrics.add("jump_last_finish_to_reveal", (t - t_last) * 1000.0)
            t_recv_max = max(rev.values())
            print("  라운드 %d(%s%s): 공개 완료 (마지막 응답→공개 %.0fms)"
                  % (r, "A" if beh["game"] == "A" else "B", "·시간초과" if beh["kind"] == "timeout" else "",
                     ((t_recv_max - (t_last or t_recv_max)) * 1000.0)))
            if r < total_rounds:
                t_send_next = time.perf_counter()
                next_beh = plan[r + 1]
                host.send({"type": "host:next", "round_no": r})
                if next_beh["game"] == "A":
                    deadline = time.time() + 10
                    while time.time() < deadline and not all(p.round_question[r + 1].is_set() for p in players):
                        drain_host(0.01)
                    for p in players:
                        tr = p.q_recv.get(r + 1)
                        if tr is not None:
                            metrics.add("q_fanout", (tr - t_send_next) * 1000.0)
                else:
                    deadline = time.time() + 10
                    while time.time() < deadline and host_round["phase"] != "intro":
                        drain_host(0.02)
                    metrics.add("intro_fanout", (time.perf_counter() - t_send_next) * 1000.0)
                    t_jump_send = time.perf_counter()
                    host.send({"type": "host:next", "round_no": r + 1})
                    deadline = time.time() + 10
                    while time.time() < deadline and not all(p.round_question[r + 1].is_set() for p in players):
                        drain_host(0.01)
                    for p in players:
                        tr = p.q_recv.get(r + 1)
                        if tr is not None:
                            metrics.add("jump_q_fanout", (tr - t_jump_send) * 1000.0)
            else:
                t_send_next = time.perf_counter()
                host.send({"type": "host:next", "round_no": r})
                deadline = time.time() + 10
                while time.time() < deadline and not all(p.done.is_set() or p.final is not None for p in players):
                    drain_host(0.02)
                metrics.add("final_fanout", (time.perf_counter() - t_send_next) * 1000.0)

        deadline = time.time() + 10
        while time.time() < deadline and not all(p.done.is_set() for p in players):
            time.sleep(0.05)
        alive = [p.nickname for p in players if not p.done.is_set()]
        if alive:
            metrics.disconnects.append({"still_running": alive[:5]})

        # ---- 검증
        problems = []
        final_states = [p.final for p in players if p.final]
        if len(final_states) != args.players:
            problems.append("final 상태를 받은 참가자 %d/%d" % (len(final_states), args.players))
        ranking = final_states[0]["ranking"] if final_states else []
        if len(ranking) != args.players:
            problems.append("최종 순위 인원 %d != %d" % (len(ranking), args.players))
        for p in players:
            if p.error:
                problems.append("%s 오류: %s" % (p.nickname, p.error))
        total_gain = {p.nickname: sum(v["gain"] for v in p.gains.values()) for p in players}
        for row in ranking:
            nick = row["nickname"]
            if row["score"] != total_gain[nick]:
                problems.append("%s 최종점수 %d != 라운드 gain 합 %d" % (nick, row["score"], total_gain[nick]))
            if row["score"] != row["scores"]["A"] + row["scores"]["B"]:
                problems.append("%s 합산 불일치" % nick)
            fm = metrics.final_my.get(nick)
            if fm and fm["rank"] != row["rank"]:
                problems.append("%s 내 순위 화면 %d != 순위표 %d" % (nick, fm["rank"], row["rank"]))
        # ---- 종목 A 검증: 겹침 점수 공식·빈도·공개 요약
        a_checked = 0
        round_tops = {}
        for r in range(1, args.a + 1):
            beh = plan[r]
            if beh["kind"] == "timeout":
                for p in players:
                    g = p.gains.get(r)
                    if g is None or g["status"] != "none" or g["gain"] != 0:
                        problems.append("%s 시간초과 라운드 결과 이상: %s" % (p.nickname, g))
                        break
                summary = metrics.rounds.get("reveal_msgs", {}).get(r) or {}
                if summary.get("valid_count") != 0 or summary.get("none_count") != args.players or summary.get("top_words") != []:
                    problems.append("시간초과 라운드 공개 요약 이상: %s" % summary)
                continue
            word_counts = Counter(p.word_sent[r][p.nickname] for p in players)
            total_valid = sum(word_counts.values())
            if total_valid != args.players:
                problems.append("라운드 %d 유효 응답자 %d != %d" % (r, total_valid, args.players))
            for p in players:
                w = p.word_sent[r][p.nickname]
                g = p.gains.get(r, {})
                exp = engine.overlap_score(word_counts[w], total_valid)
                if g.get("status") != "valid" or g.get("word") != w or g.get("count") != word_counts[w] \
                        or g.get("gain") != exp or g.get("total_valid") != total_valid:
                    problems.append("%s 라운드 %d 겹침 점수 이상: 기대 %s/%d명/%d점, 실제 %s"
                                    % (p.nickname, r, w, word_counts[w], exp, g))
                    break
                a_checked += 1
            top = sorted(word_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
            round_tops[r] = [(w, c, engine.overlap_score(c, total_valid)) for w, c in top]
            summary = metrics.rounds.get("reveal_msgs", {}).get(r) or {}
            if summary.get("game") != "A" or summary.get("valid_count") != total_valid:
                problems.append("라운드 %d 공개 요약 valid_count 이상: %s" % (r, summary.get("valid_count")))
            exp_top = [{"rank": i, "word": w, "count": c, "score": engine.overlap_score(c, total_valid)}
                       for i, (w, c) in enumerate(top, 1)]
            if summary.get("top_words") != exp_top:
                problems.append("라운드 %d 인기 단어 TOP 이상: %s != %s" % (r, summary.get("top_words"), exp_top))
            if summary.get("solo_count") != sum(1 for c in word_counts.values() if c == 1):
                problems.append("라운드 %d solo_count 이상" % r)
            if summary.get("max_count") != top[0][1]:
                problems.append("라운드 %d max_count 이상" % r)
        # 흔들기 검증
        b_round = args.a + 1
        if args.b:
            cheater = players[-1]
            cg = cheater.gains.get(b_round, {})
            cl = cg.get("count") or 0
            if not (cg.get("capped") and 28 <= cl <= 34 and cg.get("capped_raw") == 500
                    and cg.get("gain") == cl * JUMP["points_per_jump"]):
                problems.append("비정상 기록 상한 처리 이상: %s" % cg)
            normal = [p for p in players[:-1]]
            max_count = max(p.plan[b_round]["count"] for p in normal)
            for p in normal:
                g = p.gains.get(b_round, {})
                exp = p.plan[b_round]["count"] * JUMP["points_per_jump"] + (JUMP["first_place_bonus"] if p.plan[b_round]["count"] == max_count else 0)
                if g.get("gain") != exp or g.get("count") != p.plan[b_round]["count"] or g.get("capped"):
                    problems.append("%s 흔들기 점수 %s != %d" % (p.nickname, g.get("gain"), exp))
                    break
            sc = [row["score"] for row in ranking]
            if sc != sorted(sc, reverse=True):
                problems.append("최종 순위표 점수가 내림차순이 아님")
        if metrics.errors:
            problems.append("서버 error/notice %d건: %s" % (len(metrics.errors), metrics.errors[:3]))
        if metrics.disconnects:
            problems.append("연결 끊김/미완료: %s" % metrics.disconnects[:3])

        # ---- 결과 정리
        spread = None
        if args.timeout_round:
            rev = metrics.rounds.get("reveal_recv", {}).get(args.timeout_round, {})
            if rev:
                spread = (max(rev.values()) - min(rev.values())) * 1000.0
        summary = {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "target": base,
            "players": args.players,
            "game_a_questions": args.a,
            "game_b_rounds": args.b,
            "timeout_round": args.timeout_round,
            "timeout_reveal_spread_ms": round(spread, 2) if args.timeout_round and spread is not None else None,
            "wall_time_s": round(time.perf_counter() - world["t0"], 2),
            "latency_ms": {
                "join": stats(metrics.join),
                "question_fanout_host_next_to_all_received": stats(metrics.q_fanout),
                "answer_ack": stats(metrics.answer_ack),
                "last_answer_to_reveal": stats(metrics.last_answer_to_reveal),
                "timeout_deadline_to_reveal": stats(metrics.timeout_reveal_delay),
                "intro_fanout": stats(metrics.intro_fanout),
                "jump_question_fanout": stats(metrics.jump_q_fanout),
                "jump_start_ack": stats(metrics.jump_start_ack),
                "jump_finish_ack": stats(metrics.jump_finish_ack),
                "jump_last_finish_to_reveal": stats(metrics.jump_last_finish_to_reveal),
                "final_fanout": stats(metrics.final_fanout),
            },
            "errors": len(metrics.errors),
            "error_samples": metrics.errors[:5],
            "disconnects": metrics.disconnects,
            "rounds_checked": total_rounds,
            "a_players_checked": a_checked,
            "a_round_tops": {str(k): v for k, v in round_tops.items()},
            "final_ranking_top5": ranking[:5],
            "verification_problems": problems,
            "passed": len(problems) == 0,
        }
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

        print("\n===== 부하 테스트 결과 (참가자 %d명) =====" % args.players)
        print("총 소요: %.1fs · 라운드 %d개(A %d + B %d)" % (summary["wall_time_s"], total_rounds, args.a, args.b))
        for k, v in summary["latency_ms"].items():
            if v.get("n"):
                print("  %-44s n=%d  p50=%.1f  p95=%.1f  p99=%.1f  max=%.1f" % (k, v["n"], v["p50"], v["p95"], v["p99"], v["max"]))
        print("오류 %d건 · 연결끊김 %d건 · A 겹침점수 검증 %d건" % (len(metrics.errors), len(metrics.disconnects), a_checked))
        for r in range(1, args.a + 1):
            if str(r) in summary["a_round_tops"]:
                print("  라운드 %d 인기 단어:" % r, summary["a_round_tops"][str(r)])
        print("검증 문제:", problems if problems else "없음 (모두 통과)")
        print("결과 저장:", args.out)
        return 0 if not problems else 1
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main())
