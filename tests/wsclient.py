# -*- coding: utf-8 -*-
"""WebSocket 테스트용 클라이언트 래퍼 (simple-websocket 기반, ping 자동 pong)"""
import json
import time

from simple_websocket import Client as SWClient, ConnectionClosed


class WSConn:
    def __init__(self, url):
        self.ws = SWClient(url, ping_interval=None)
        self.closed = False
        self.history = []      # 지금까지 받은 메시지 전부(최근 순서)

    def send(self, obj):
        self.ws.send(json.dumps(obj, ensure_ascii=False))

    def send_raw(self, text):
        self.ws.send(text)

    def recv(self, timeout=0.2):
        """다음 메시지(dict). 타임아웃이면 None, 닫혔으면 None + closed=True."""
        if self.closed:
            return None
        try:
            data = self.ws.receive(timeout=timeout)
        except ConnectionClosed:
            self.closed = True
            return None
        if data is None:
            return None
        try:
            m = json.loads(data)
        except (ValueError, TypeError):
            return None
        if m.get("t") == "ping":
            try:
                self.ws.send('{"type":"pong"}')
            except Exception:
                pass
            # ping 은 호출자에게 넘기지 않는다
            return self.recv(timeout=timeout)
        self.history.append(m)
        return m

    def wait_any(self, pred, timeout=5.0):
        """이전에 이미 받아 둔 메시지(history)까지 포함해 조건에 맞는 메시지를 찾는다."""
        end = time.time() + timeout
        while True:
            for m in self.history:
                if pred(m):
                    return m
            if time.time() >= end:
                break
            m = self.recv(timeout=min(0.25, max(0.01, end - time.time())))
            if m is not None:
                if pred(m):
                    return m
            elif self.closed:
                break
        raise TimeoutError("기다리던 메시지가 오지 않았어요 (timeout %.1fs)" % timeout)

    def wait(self, pred, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            m = self.recv(timeout=min(0.25, max(0.01, end - time.time())))
            if m is None:
                if self.closed:
                    break
                continue
            if pred(m):
                return m
        raise TimeoutError("기다리던 메시지가 오지 않았어요 (timeout %.1fs)" % timeout)

    def close(self):
        self.closed = True
        try:
            self.ws.close()
        except Exception:
            pass
