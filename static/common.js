/* 공용 유틸: DOM 생성(사용자 입력은 항상 textContent), WebSocket 자동 재연결, 숫자 포맷 */
(function () {
  'use strict';
  var PQ = window.PQ = window.PQ || {};

  // h('div', {class:'x', text:'안전', onclick: fn}, child1, '문자열', [child...])
  PQ.h = function (tag, attrs) {
    var children = Array.prototype.slice.call(arguments, 2);
    if (attrs == null || attrs.nodeType || typeof attrs === 'string' || typeof attrs === 'number' || Array.isArray(attrs)) {
      children.unshift(attrs);
      attrs = null;
    }
    var e = document.createElement(tag);
    if (attrs) {
      for (var k in attrs) {
        if (!Object.prototype.hasOwnProperty.call(attrs, k)) continue;
        var v = attrs[k];
        if (v == null || v === false) continue;
        if (k === 'class') e.className = v;
        else if (k === 'text') e.textContent = v;
        else if (k === 'style' && typeof v === 'object') {
          for (var s in v) e.style.setProperty(s, v[s]);
        } else if (k.slice(0, 2) === 'on' && typeof v === 'function') {
          e.addEventListener(k.slice(2), v);
        } else if (v === true) e.setAttribute(k, '');
        else e.setAttribute(k, v);
      }
    }
    for (var i = 0; i < children.length; i++) PQ.append(e, children[i]);
    return e;
  };

  PQ.append = function (parent, child) {
    if (child == null || child === false || child === true) return;
    if (Array.isArray(child)) {
      for (var i = 0; i < child.length; i++) PQ.append(parent, child[i]);
      return;
    }
    if (child.nodeType) parent.appendChild(child);
    else parent.appendChild(document.createTextNode(String(child)));
  };

  PQ.clear = function (node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  };

  PQ.fmt = function (n) {
    return Number(n || 0).toLocaleString('ko-KR');
  };

  PQ.shapes = ['○', '△', '□', '◇'];
  PQ.letters = ['A', 'B', 'C', 'D'];

  PQ.wsUrl = function () {
    return (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws';
  };

  PQ.gameLabel = function (g) {
    return g === 'A' ? '🎯 초성 퀴즈' : (g === 'B' ? '🫨 흔들기 대결' : '');
  };

  // WebSocket 자동 재연결. 끊기면 0.3s → 최대 3s 간격으로 다시 붙는다.
  // 서버가 20초마다 ping 을 보내므로, 45초 넘게 아무 메시지가 없으면 죽은 연결로 보고 다시 붙는다.
  PQ.connect = function (opts) {
    var ws = null, tries = 0, stopped = false, timer = null, lastMsg = 0, status = 'connecting';

    function setStatus(s) {
      if (status !== s) {
        status = s;
        if (opts.onStatus) opts.onStatus(s);
      }
    }
    function schedule() {
      if (stopped) return;
      tries += 1;
      var d = Math.min(3000, 300 * Math.pow(1.7, Math.min(tries, 5)));
      clearTimeout(timer);
      timer = setTimeout(open, d);
    }
    function kick() {
      var old = ws;
      ws = null;
      if (old) { try { old.close(); } catch (e) {} }
      schedule();
    }
    function open() {
      if (stopped) return;
      if (ws && (ws.readyState === 0 || ws.readyState === 1)) return;
      clearTimeout(timer);
      setStatus('connecting');
      var myws;
      try { myws = new WebSocket(PQ.wsUrl()); } catch (e) { schedule(); return; }
      ws = myws;
      myws.onopen = function () {
        if (ws !== myws) return;
        tries = 0;
        lastMsg = Date.now();
        setStatus('open');
        try { if (opts.onOpen) opts.onOpen(myws); } catch (e) { /* noop */ }
      };
      myws.onmessage = function (ev) {
        if (ws !== myws) return;
        lastMsg = Date.now();
        var m;
        try { m = JSON.parse(ev.data); } catch (e) { return; }
        if (m && m.t === 'ping') {
          try { myws.send('{"type":"pong"}'); } catch (e) {}
          return;
        }
        if (opts.onMessage) opts.onMessage(m);
      };
      myws.onclose = function () {
        if (ws !== myws) return;
        ws = null;
        setStatus('closed');
        schedule();
      };
      myws.onerror = function () { try { myws.close(); } catch (e) {} };
    }

    var watchdog = setInterval(function () {
      if (stopped) return;
      if (ws && ws.readyState === 1 && Date.now() - lastMsg > 45000) kick();
    }, 5000);

    document.addEventListener('visibilitychange', function () {
      if (!document.hidden && !stopped && (!ws || ws.readyState !== 1)) open();
    });
    window.addEventListener('online', function () {
      if (!stopped && (!ws || ws.readyState !== 1)) open();
    });

    open();
    return {
      send: function (obj) {
        if (ws && ws.readyState === 1) {
          try { ws.send(JSON.stringify(obj)); return true; } catch (e) { return false; }
        }
        return false;
      },
      isOpen: function () { return !!(ws && ws.readyState === 1); },
      status: function () { return status; },
      stop: function () {
        stopped = true;
        clearInterval(watchdog);
        clearTimeout(timer);
        try { if (ws) ws.close(); } catch (e) {}
      }
    };
  };

  // 서버 시각 보정: offset = server_now - Date.now()
  PQ.serverNow = function (offset) { return Date.now() + offset; };
})(window);
