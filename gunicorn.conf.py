# gunicorn 실행 설정 (Render / Railway 같은 무료 호스팅용)
#   gunicorn -c gunicorn.conf.py app:app
# 반드시 workers=1 (방 상태를 프로세스 메모리에 두므로 워커가 여러 개면 방이 쪼개진다)
import os

bind = "0.0.0.0:" + os.environ.get("PORT", "8000")
workers = 1
worker_class = "gthread"
# WebSocket 연결 1개가 스레드 1개를 차지한다(참가자 60 + 호스트 + 여유분)
threads = int(os.environ.get("GUNICORN_THREADS", "220"))
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "120"))
graceful_timeout = 20
keepalive = 5
loglevel = os.environ.get("GUNICORN_LOGLEVEL", "info")
accesslog = "-"
# Render/Railway 프록시 뒤에서 X-Forwarded-* 를 신뢰
forwarded_allow_ips = "*"
proxy_allow_ips = "*"


# preload 여부와 관계없이 워커 프로세스에서 타이머/ping 스레드를 반드시 시작
# (--preload 로 마스터에서 import 하면 import 시점 스레드는 fork 후 사라진다)
def post_fork(server, worker):
    try:
        import app
        app.start_ticker()
    except Exception:  # noqa: BLE001
        pass
