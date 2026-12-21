# -*- coding: utf-8 -*-
"""party-quiz — 단체 실시간 개인전 (종목 A 초성 퀴즈 + 종목 B 흔들기 대결)

실행 (로컬 개발):   python app.py            (기본 포트 5050, PORT 환경변수로 변경)
실행 (배포/운영):   gunicorn -c gunicorn.conf.py app:app
WebSocket: flask-sock (단일 프로세스, 스레드 기반). 상태는 프로세스 메모리에만 둔다.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time

from flask import Flask, jsonify, make_response, render_template, request
from flask_sock import Sock
from simple_websocket import ConnectionClosed

import engine
from engine import (Client, Room, clean_nickname, deliver, generate_code, is_valid_code,
                    now_ms)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("party-quiz")

app = Flask(__name__)
app.config["SOCK_SERVER_OPTIONS"] = {
    "ping_interval": None,          # 앱 수준 ping/pong 을 직접 한다 (전송 락 일관성)
    "max_message_size": 4096,       # 클라이언트 메시지는 작아야 한다
    "receive_bytes": 4096,
}
sock = Sock(app)

ROOMS: dict[str, Room] = {}
ROOMS_LOCK = threading.Lock()

MAX_PLAYERS = int(os.environ.get("MAX_PLAYERS", str(engine.DEFAULT_MAX_PLAYERS)))
MAX_ROOMS = int(os.environ.get("MAX_ROOMS", "300"))
ROOM_TTL_S = int(os.environ.get("ROOM_TTL_S", str(6 * 3600)))       # 마지막 활동 후 6시간
EMPTY_ROOM_TTL_S = int(os.environ.get("EMPTY_ROOM_TTL_S", str(1800)))  # 아무도 없으면 30분
PING_INTERVAL_S = float(os.environ.get("PING_INTERVAL_S", "20"))
PING_TIMEOUT_S = float(os.environ.get("PING_TIMEOUT_S", "70"))
TICK_S = 0.05

WORDS_DATA = engine.get_words()            # data/words.txt -> set (O(1) 조회, 프로세스 공용)
QUESTIONS_DATA = engine.load_questions(words=WORDS_DATA)
JUMP_DATA = engine.load_jump()


# ---------------------------------------------------------------- 방 관리

def create_room(max_players=None) -> Room | None:
    """새 방. 코드는 31^6(약 8.9억) 가지 중 무작위, 기존 방과 겹치지 않게."""
    with ROOMS_LOCK:
        if len(ROOMS) >= MAX_ROOMS:
            return None
        for _ in range(50):
            code = generate_code()
            if code not in ROOMS:
                break
        else:
            return None
        room = Room(code, secrets.token_urlsafe(24), max_players=max_players or MAX_PLAYERS,
                    questions=QUESTIONS_DATA, jump=JUMP_DATA, words=WORDS_DATA)
        ROOMS[code] = room
        return room


def get_room(code) -> Room | None:
    if not isinstance(code, str):
        return None
    code = code.strip().upper()
    if not is_valid_code(code):
        return None
    with ROOMS_LOCK:
        return ROOMS.get(code)


def _cleanup_rooms(now_mono):
    expired = []
    with ROOMS_LOCK:
        for code, room in ROOMS.items():
            with room.lock:
                idle = now_mono - room.last_activity_mono
                nobody = room.host_client is None and not any(p.connected for p in room.players.values())
                if idle > ROOM_TTL_S or (nobody and idle > EMPTY_ROOM_TTL_S):
                    expired.append(code)
        for code in expired:
            ROOMS.pop(code, None)
            log.info("room expired: %s", code)
    return expired


# ---------------------------------------------------------------- HTTP

@app.before_request
def ensure_ticker():
    # 어떤 경로(preload 여부와 무관)로 워커가 뜨더라도 타이머/ping 스레드가 살아 있게 한다
    start_ticker()


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                            "img-src 'self' data:; connect-src 'self' ws: wss:; base-uri 'none'; "
                            "form-action 'self'; frame-ancestors 'none'")
    if resp.mimetype == "text/html":
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/host")
def host_new():
    return render_template("host.html", code="")


@app.route("/host/<code>")
def host_room(code):
    code = code.strip().upper()
    room = get_room(code)
    if room is None:
        return render_template("host.html", code="", missing=code), 404
    return render_template("host.html", code=code, missing="")


@app.route("/play/<code>")
def play_room(code):
    code = code.strip().upper()
    room = get_room(code)
    if room is None:
        return render_template("play.html", code="", missing=code), 404
    return render_template("play.html", code=code, missing="")


@app.route("/healthz")
def healthz():
    with ROOMS_LOCK:
        n = len(ROOMS)
    return jsonify({"ok": True, "rooms": n})


@app.route("/api/rooms", methods=["POST"])
def api_create_room():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "잘못된 요청"}), 400
    room = create_room()
    if room is None:
        return jsonify({"ok": False, "error": "지금은 방을 만들 수 없어요. 잠시 후 다시 시도해 주세요."}), 503
    log.info("room created: %s", room.code)
    return jsonify({
        "ok": True,
        "code": room.code,
        "host_token": room.host_token,
        "play_path": "/play/" + room.code,
        "host_path": "/host/" + room.code,
        "max_players": room.max_players,
    })


# ---------------------------------------------------------------- WebSocket

def _encoder():
    return lambda obj: json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


_enc = _encoder()


def _notice(client: Client, message: str, code="notice"):
    client.send_raw(_enc({"t": "notice", "code": code, "message": message}))


def _handle_host_message(room: Room, client: Client, msg: dict):
    """host:* 메시지 처리 (room.lock 안에서 호출). outbox 반환."""
    t = msg.get("type")
    rno = msg.get("round_no")
    if not isinstance(rno, int) or isinstance(rno, bool):
        rno = None
    if t == "host:start":
        ok, err = room.start(msg.get("games"), msg.get("counts"))
    elif t == "host:next":
        ok, err = room.host_next(rno)
    elif t == "host:skip":
        ok, err = room.host_skip(rno)
    elif t == "host:reveal":
        ok, err = room.host_reveal(rno)
    elif t == "host:end":
        ok, err = room.host_end(rno)
    elif t == "host:restart":
        ok, err = room.host_restart()
    elif t == "host:roulette_open":
        ok, err = room.roulette_open()
    elif t == "host:roulette_spin":
        ok, err = room.roulette_spin(msg.get("prize"), msg.get("exclude_winners", True))
    elif t == "host:roulette_close":
        ok, err = room.roulette_close()
    else:
        return [_notice_raw(client, "알 수 없는 요청이에요.")]
    if not ok:
        return [_notice_raw(client, err or "지금은 할 수 없어요.")]
    return room.build_outbox("all")


def _notice_raw(client: Client, message: str):
    return (client, _enc({"t": "notice", "code": "notice", "message": message}))


def _handle_player_message(room: Room, client: Client, msg: dict):
    """player:* 메시지 처리 (room.lock 안에서 호출). outbox 반환."""
    p = client.player
    if p is None or p.client is not client:
        return []
    t = msg.get("type")
    if t == "player:answer":
        ok, err = room.submit_answer(p, msg)
    elif t == "player:jump_start":
        ok, err = room.jump_start(p)
    elif t == "player:jump_finish":
        ok, err = room.jump_finish(p, msg.get("count"))
    elif t == "player:jump_abort":
        ok, err = room.jump_abort(p, msg.get("reason"))
    else:
        return []
    if not ok:
        return [(client, _enc({"t": "error", "code": "action_failed", "action": t, "message": err}))]
    # 전원 응답/완료면 바로 공개
    if room.phase == "question" and room.all_connected_done():
        room.resolve_round()
        return room.build_outbox("all")
    return room.build_outbox("host_player", p)


@sock.route("/ws")
def ws_endpoint(ws):
    start_ticker()          # preload 로 fork 된 워커에서도 타이머 스레드 보장
    client = Client(ws)
    room: Room | None = None
    try:
        first = ws.receive(timeout=10)
        if first is None or isinstance(first, bytes):
            return
        try:
            msg = json.loads(first)
        except (ValueError, TypeError):
            msg = None
        if not isinstance(msg, dict):
            _notice(client, "잘못된 요청이에요.", "bad_request")
            return

        kind = msg.get("type")
        code = msg.get("code")
        if isinstance(code, str):
            code = code.strip().upper()
        room = get_room(code)

        if kind == "host":
            if room is None:
                _notice(client, "방을 찾을 수 없어요. 방 코드를 확인해 주세요.", "room_not_found")
                return
            with room.lock:
                ok = room.attach_host(client, msg.get("token"))
                outbox = room.build_outbox("host") if ok else []
            if not ok:
                _notice(client, "호스트 권한이 없어요. 방을 만든 기기에서 다시 열어 주세요.", "host_auth")
                return
            deliver(outbox)
        elif kind == "player":
            if room is None:
                _notice(client, "방을 찾을 수 없어요. 방 코드를 다시 확인해 주세요.", "room_not_found")
                return
            with room.lock:
                player, err_code, err_msg = room.join_player(client, msg.get("nickname"), msg.get("token"))
                if player is None:
                    outbox = []
                    err = {"t": "error", "code": err_code or "join_failed", "message": err_msg or "입장할 수 없어요."}
                else:
                    outbox = room.build_outbox("all")
            if player is None:
                client.send_raw(_enc(err))
                return
            deliver(outbox)
        else:
            _notice(client, "잘못된 요청이에요.", "bad_request")
            return

        # ---- 메시지 수신 루프
        while client.alive:
            data = ws.receive(timeout=0.5)
            if data is None:
                continue
            client.last_seen = time.monotonic()
            if isinstance(data, bytes):
                continue
            try:
                m = json.loads(data)
            except (ValueError, TypeError):
                continue
            if not isinstance(m, dict):
                continue
            if m.get("type") == "pong":
                continue
            with room.lock:
                if client.kind == "host":
                    outbox = _handle_host_message(room, client, m)
                else:
                    outbox = _handle_player_message(room, client, m)
            deliver(outbox)
    except ConnectionClosed:
        pass
    except Exception:                                  # noqa: BLE001
        log.exception("websocket handler error")
    finally:
        if room is not None:
            try:
                with room.lock:
                    attached = client.room is room
                    if attached:
                        room.detach(client)
                        outbox = room.build_outbox("all")
                    else:
                        outbox = []
                deliver(outbox)
            except Exception:                          # noqa: BLE001
                log.exception("detach error")


# ---------------------------------------------------------------- 타이머 / ping 스레드

_ticker_lock = threading.Lock()
_ticker_pid = None


def start_ticker():
    """타이머/ping 스레드를 '현재 프로세스'에서 한 번만 시작한다.

    gunicorn 이 --preload 로 마스터에서 app 을 먼저 import 하면 모듈 import 시점에
    만든 스레드는 fork 후 워커에 존재하지 않는다. 그래서 pid 기준으로 판단해
    워커 프로세스에서도 반드시 시작되게 한다(post_fork 훅과 요청 처리에서도 호출).
    """
    global _ticker_pid
    with _ticker_lock:
        pid = os.getpid()
        if _ticker_pid == pid:
            return
        _ticker_pid = pid
        t = threading.Thread(target=_ticker_loop, name="party-quiz-ticker", daemon=True)
        t.start()


def _ticker_loop():
    next_ping = time.monotonic() + PING_INTERVAL_S
    last_cleanup = time.monotonic()
    while True:
        try:
            now = time.monotonic()
            with ROOMS_LOCK:
                rooms = list(ROOMS.values())
            # 1) 라운드 타이머 / 전원 완료 확인
            for room in rooms:
                try:
                    outbox = room.tick(now)
                    if outbox:
                        deliver(outbox)
                except Exception:                      # noqa: BLE001
                    log.exception("tick error room=%s", room.code)
            # 2) 앱 수준 ping + 죽은 연결 판별
            if now >= next_ping:
                next_ping = now + PING_INTERVAL_S
                ping_msg = _enc({"t": "ping", "server_now": now_ms()})
                for room in rooms:
                    clients = []
                    with room.lock:
                        if room.host_client is not None and room.host_client.alive:
                            clients.append(room.host_client)
                        for p in room.players.values():
                            if p.client is not None and p.client.alive:
                                clients.append(p.client)
                    for c in clients:
                        if now - c.last_seen > PING_TIMEOUT_S:
                            c.alive = False                # 해당 연결의 수신 루프가 정리
                        else:
                            c.send_raw(ping_msg)
            # 3) 방 만료 정리
            if now - last_cleanup > 60:
                last_cleanup = now
                _cleanup_rooms(now)
        except Exception:                              # noqa: BLE001
            log.exception("ticker loop error")
        time.sleep(TICK_S)


start_ticker()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    host = os.environ.get("HOST", "0.0.0.0")
    app.run(host=host, port=port, threaded=True, debug=False, use_reloader=False)
