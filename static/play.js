/* 참가자 화면: 입장 → 로비 → 초성 퀴즈(초성만 보고 단어 1개 적기, 겹칠수록 고득점) → 흔들기 대결(가속도 센서) → 최종 결과 */
(function () {
  'use strict';
  var h = PQ.h, clear = PQ.clear, fmt = PQ.fmt;
  var app = document.getElementById('app');
  var CODE = (app.dataset.code || '').trim().toUpperCase();
  var MISSING = app.dataset.missing || '';

  var state = null;
  var offset = 0;
  var wsLink = null;
  var connStatus = 'connecting';
  var joined = false;
  var joinError = '';
  var fatalRoom = '';
  var nickDraft = '';
  var textDraft = '';
  var submitPending = false;
  var toastMsg = '', toastTimer = null;
  var lastRoundKey = '';
  var lastRouletteKey = '';
  var jumpSession = null;
  var sensorError = '';

  var SENSOR_MSG = {
    unsupported: '이 폰에서는 흔들기 센서를 쓸 수 없어요. (가속도 센서 DeviceMotion 을 지원하지 않는 브라우저예요)',
    permission_denied: '센서 권한을 허용하지 않아 흔들기 횟수를 셀 수 없어요. 이 폰에서는 이번 판에 참여할 수 없어요.',
    no_events: '이 폰에서 가속도 센서 값을 받을 수 없어요. 흔들기 횟수를 셀 수 없어요.',
    no_sensor: '이 폰에서 가속도 센서 값을 받을 수 없어요. 흔들기 횟수를 셀 수 없어요.'
  };

  try { nickDraft = localStorage.getItem('pq_nick') || ''; } catch (e) {}

  function storageKey() { return 'pq_play_' + CODE; }
  function loadSaved() {
    try { return JSON.parse(localStorage.getItem(storageKey()) || 'null'); } catch (e) { return null; }
  }
  function saveSaved(obj) {
    try { localStorage.setItem(storageKey(), JSON.stringify(obj)); } catch (e) {}
  }

  function toast(msg) {
    toastMsg = msg;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastMsg = ''; render(); }, 2400);
    render();
  }

  // ------------------------------------------------------------ 연결 / 입장

  function doJoin() {
    if (!joined && wsLink && wsLink.status() === 'open' && wsLink.isOpen() && state === null) {
      // 이미 연결 중
    }
    var input = document.getElementById('nickInput');
    var nick = (input ? input.value : nickDraft).trim();
    if (!nick) { joinError = '닉네임을 입력해 주세요.'; render(); return; }
    nickDraft = nick;
    try { localStorage.setItem('pq_nick', nick); } catch (e) {}
    joinError = '';
    var saved = loadSaved();
    var token = (saved && saved.nickname === nick) ? saved.token : '';
    connect(nick, token);
  }

  function connect(nick, token) {
    if (wsLink) { wsLink.stop(); wsLink = null; }
    joined = false;
    joinError = '';
    wsLink = PQ.connect({
      onOpen: function (ws) {
        ws.send(JSON.stringify({ type: 'player', code: CODE, nickname: nick, token: token || '' }));
      },
      onMessage: onMessage,
      onStatus: function (s) { connStatus = s; render(); }
    });
  }

  function onMessage(m) {
    if (m.t === 'state') {
      state = m;
      offset = m.server_now - Date.now();
      joined = true;
      joinError = '';
      fatalRoom = '';
      if (m.you && m.you.token) saveSaved({ token: m.you.token, nickname: m.you.nickname, id: m.you.id });
      if (m.my && m.my.answered) submitPending = false;
      onStateChange(m);
      render();
    } else if (m.t === 'error') {
      if (m.code === 'room_not_found') {
        fatalRoom = m.message || '방을 찾을 수 없어요.';
        state = null; joined = false;
        if (wsLink) { wsLink.stop(); wsLink = null; }
        render();
      } else if (!joined || !state) {
        joinError = m.message || '입장할 수 없어요.';
        if (wsLink) { wsLink.stop(); wsLink = null; }
        render();
      } else {
        // 단어 제출 거부 등: 화면의 낙관적 상태 되돌리기
        if (m.action === 'player:answer') {
          submitPending = false;
          render();
        }
        toast(m.message || '잠시 후 다시 시도해 주세요.');
      }
    } else if (m.t === 'notice') {
      if (!joined || !state) { joinError = m.message || '입장할 수 없어요.'; if (wsLink) { wsLink.stop(); wsLink = null; } render(); }
      else toast(m.message || '');
    }
  }

  function onStateChange(m) {
    var rKey = m.roulette ? (m.roulette.status + ':' + (m.roulette.started_at || '') + ':' + ((m.roulette.winner && m.roulette.winner.nickname) || '')) : '';
    if (rKey !== lastRouletteKey) {
      lastRouletteKey = rKey;
      try { window.scrollTo(0, 0); } catch (e) {}
    }
    var key = m.phase + ':' + (m.round_no || 0) + ':' + (m.game || '');
    if (key !== lastRoundKey) {
      lastRoundKey = key;
      submitPending = false;
      textDraft = '';
      sensorError = '';
      if (m.phase !== 'question' || m.game !== 'B') {
        cleanupJumpSession();
      } else if (m.my && m.my.jump) {
        var js = m.my.jump.state;
        if (js === 'jumping' && !jumpSession) resumeJumpSession(m);
        else if (js === 'none' || js === 'failed' || js === 'finished') cleanupJumpSession();
      }
      try { window.scrollTo(0, 0); } catch (e) {}
      return;
    }
    if (m.phase === 'question' && m.game === 'B' && m.my && m.my.jump) {
      var jp = m.my.jump;
      if (jp.state === 'jumping' && jumpSession && jumpSession.phase === 'await_start') {
        jumpSession.phase = 'jumping';
        jumpSession.deadlineAt = jp.deadline;
        jumpSession.counter.start(Date.now());
        render();
      } else if ((jp.state === 'finished' || jp.state === 'failed') && jumpSession) {
        if (jumpSession.phase === 'jumping') finishJump();
        cleanupJumpSession();
        render();
      } else if (jp.state === 'jumping' && jumpSession && jumpSession.phase === 'submitting') {
        // 재연결 뒤 아직 서버가 기록을 못 받았으면 다시 보낸다
        wsLink.send({ type: 'player:jump_finish', count: jumpSession.finalCount || 0 });
      }
    }
  }

  // ------------------------------------------------------------ 초성 퀴즈 단어 제출

  function submitWord() {
    if (!state || state.phase !== 'question' || state.game !== 'A' || state.my.answered || submitPending) return;
    var inputEl = document.getElementById('answerInput');
    var raw = inputEl ? inputEl.value : textDraft;
    var text = (raw || '').trim();
    if (!text) { toast('단어를 입력해 주세요.'); return; }
    textDraft = text;
    submitPending = true;
    render();
    if (!wsLink.send({ type: 'player:answer', text: text })) {
      submitPending = false;
      toast('연결이 끊겼어요. 다시 연결되면 제출해 주세요.');
      render();
    }
  }

  // ------------------------------------------------------------ 흔들기 대결 (DeviceMotion)

  function onJumpStart() {
    if (jumpSession) return;
    if (!state || state.phase !== 'question' || state.game !== 'B' || !state.my.jump || state.my.jump.state !== 'none') return;
    sensorError = '';
    if (typeof window.DeviceMotionEvent === 'undefined') {
      abortJump('unsupported', SENSOR_MSG.unsupported);
      return;
    }
    var perm = null;
    try {
      if (typeof window.DeviceMotionEvent.requestPermission === 'function') {
        perm = window.DeviceMotionEvent.requestPermission();   // iOS: 사용자 제스처 안에서 호출해야 한다
      }
    } catch (e) {
      abortJump('permission_denied', SENSOR_MSG.permission_denied);
      return;
    }
    if (perm && typeof perm.then === 'function') {
      perm.then(function (res) {
        if (res === 'granted') beginListen();
        else abortJump('permission_denied', SENSOR_MSG.permission_denied);
      }, function () { abortJump('permission_denied', SENSOR_MSG.permission_denied); });
    } else {
      beginListen();
    }
  }

  function beginListen() {
    if (jumpSession) return;
    if (!state || state.phase !== 'question' || state.game !== 'B' || !state.my.jump || state.my.jump.state !== 'none') return;
    if (!wsLink || !wsLink.isOpen()) { toast('연결이 끊겼어요. 잠시 후 다시 시도해 주세요.'); return; }
    var counter = new JumpCounter();
    var session = {
      roundNo: state.round_no,
      phase: 'countdown',
      counter: counter,
      samples: 0,
      nonZero: 0,
      startedListenAt: Date.now(),
      countdownEnds: Date.now() + (state.jump.countdown_s || 3) * 1000,
      deadlineAt: 0,
      onMotion: null,
      finalCount: 0,
      retryTimer: null
    };
    session.onMotion = function (ev) {
      var mm = window.JumpCounter.magnitudeFromEvent(ev);
      if (!mm) return;
      session.samples += 1;
      if (mm.mag > 0.5) session.nonZero += 1;
      if (mm.mode === 'linear') {
        counter.mode = 'linear'; counter.calibrated = true; counter.setThresholds();
      } else if (session.phase === 'countdown') {
        counter.calibrate(mm.mag);
      }
      if (session.phase === 'jumping') counter.push(mm.mag, Date.now());
    };
    jumpSession = session;
    window.addEventListener('devicemotion', session.onMotion);
    render();
  }

  function resumeJumpSession(m) {
    var jp = m.my.jump;
    var remaining = jp.deadline - (Date.now() + offset);
    if (remaining <= 0) {
      wsLink.send({ type: 'player:jump_finish', count: 0 });
      return;
    }
    if (typeof window.DeviceMotionEvent === 'undefined') return;   // 마감에 0회로 제출된다
    var counter = new JumpCounter();
    var session = {
      roundNo: m.round_no, phase: 'jumping', counter: counter, samples: 0, nonZero: 0,
      startedListenAt: Date.now(), countdownEnds: 0, deadlineAt: jp.deadline, onMotion: null,
      finalCount: 0, retryTimer: null, resumed: true
    };
    session.onMotion = function (ev) {
      var mm = window.JumpCounter.magnitudeFromEvent(ev);
      if (!mm) return;
      session.samples += 1;
      if (mm.mag > 0.5) session.nonZero += 1;
      if (mm.mode === 'linear') { counter.mode = 'linear'; counter.calibrated = true; counter.setThresholds(); }
      counter.push(mm.mag, Date.now());
    };
    counter.start(Date.now());
    jumpSession = session;
    window.addEventListener('devicemotion', session.onMotion);
    if (typeof window.DeviceMotionEvent.requestPermission === 'function') {
      try { var p = window.DeviceMotionEvent.requestPermission(); if (p && p.catch) p.catch(function () {}); } catch (e) {}
    }
  }

  function finishJump() {
    if (!jumpSession || jumpSession.phase !== 'jumping') return;
    var session = jumpSession;
    session.phase = 'submitting';
    session.counter.stop();
    if (session.onMotion) window.removeEventListener('devicemotion', session.onMotion);
    session.finalCount = session.counter.count;
    var sent = wsLink.send({ type: 'player:jump_finish', count: session.finalCount });
    if (!sent) {
      // 연결이 끊긴 순간이면 재연결 뒤 보낸다
      session.retryTimer = setInterval(function () {
        if (!jumpSession) { clearInterval(session.retryTimer); return; }
        if (wsLink && wsLink.isOpen()) {
          wsLink.send({ type: 'player:jump_finish', count: session.finalCount });
          clearInterval(session.retryTimer);
          session.retryTimer = null;
        }
      }, 700);
    }
    render();
  }

  function cleanupJumpSession() {
    if (!jumpSession) return;
    if (jumpSession.onMotion) window.removeEventListener('devicemotion', jumpSession.onMotion);
    if (jumpSession.retryTimer) clearInterval(jumpSession.retryTimer);
    if (jumpSession.counter) jumpSession.counter.stop();
    jumpSession = null;
  }

  function abortJump(reason, message) {
    cleanupJumpSession();
    sensorError = message;
    if (wsLink) wsLink.send({ type: 'player:jump_abort', reason: reason });
    render();
  }

  // ------------------------------------------------------------ 타이머 (50ms)
  function setTimer(numId, numWrapId, fillId, barId, remMs, durationMs) {
    var n = document.getElementById(numId);
    var f = document.getElementById(fillId);
    var b = document.getElementById(barId);
    var w = document.getElementById(numWrapId);
    var rem = Math.max(0, remMs || 0);
    if (n) n.textContent = String(Math.ceil(rem / 1000));
    if (f) f.style.width = (durationMs > 0 ? Math.max(0, Math.min(100, rem / durationMs * 100)) : 0) + '%';
    var urgent = rem <= 5000;
    if (b) b.classList.toggle('urgent', urgent);
    if (w) w.classList.toggle('urgent', urgent);
  }

  function tick() {
    var s = state;
    if (!s || s.phase !== 'question') return;
    var now = Date.now() + offset;
    if (s.game === 'A') {
      setTimer('timeNumV', 'timeNum', 'timeFill', 'timeBar', s.deadline - now, s.duration_ms);
      return;
    }
    // ---- 종목 B: 흔들기 대결
    if (!jumpSession) {
      setTimer('timeNumV', 'timeNum', 'timeFill', 'timeBar', s.deadline - now, s.duration_ms);
      return;
    }
    if (jumpSession.phase === 'countdown') {
      var cd = document.getElementById('cdNum');
      var remCd = jumpSession.countdownEnds - Date.now();
      if (cd) cd.textContent = String(Math.max(1, Math.ceil(remCd / 1000)));
      // 이벤트는 오는데 값이 전부 0이면 센서를 못 쓰는 폰으로 본다
      if (jumpSession.samples > 0 && jumpSession.nonZero === 0 && Date.now() - jumpSession.startedListenAt > 1500) {
        abortJump('no_sensor', SENSOR_MSG.no_sensor);
        return;
      }
      if (remCd <= 0) {
        if (jumpSession.samples === 0) {
          abortJump('no_events', SENSOR_MSG.no_events);
          return;
        }
        jumpSession.phase = 'await_start';
        if (!wsLink.send({ type: 'player:jump_start' })) {
          jumpSession.phase = 'countdown';
          jumpSession.countdownEnds = Date.now() + 1500;
          toast('연결이 끊겼어요. 다시 연결되는 중…');
        }
      }
      return;
    }
    if (jumpSession.phase === 'jumping') {
      var rem = jumpSession.deadlineAt - now;
      var numEl = document.getElementById('jumpTimeNum');
      var cntEl = document.getElementById('jumpCountNum');
      var fillEl = document.getElementById('jumpTimeFill');
      var barEl = document.getElementById('jumpTimeBar');
      if (numEl) {
        numEl.textContent = String(Math.max(0, Math.ceil(rem / 1000)));
        numEl.classList.toggle('urgent', rem <= 5000);
      }
      if (cntEl) cntEl.textContent = String(jumpSession.counter.count);
      if (fillEl) fillEl.style.width = Math.max(0, Math.min(100, rem / s.jump.duration_ms * 100)) + '%';
      if (barEl) barEl.classList.toggle('urgent', rem <= 5000);
      if (rem <= 0) finishJump();
    }
  }
  setInterval(tick, 50);

  // ------------------------------------------------------------ 렌더
  function render() {
    var active = document.activeElement;
    var activeId = active && active.id ? active.id : null;
    var selStart = null, selEnd = null;
    if (activeId && active.setSelectionRange) {
      try { selStart = active.selectionStart; selEnd = active.selectionEnd; } catch (e) {}
    }
    clear(app);
    if (MISSING || fatalRoom) {
      PQ.append(app, notFoundView());
      PQ.append(app, connBanner());
      PQ.append(app, toastEl());
      return;
    }
    if (!state) {
      PQ.append(app, joinView());
      PQ.append(app, connBanner());
      PQ.append(app, toastEl());
      return;
    }
    var s = state;
    if (s.roulette) {
      var rv = rouletteView();
      for (var rx = 0; rx < rv.length; rx++) if (rv[rx]) PQ.append(app, rv[rx]);
      PQ.append(app, connBanner());
      PQ.append(app, toastEl());
      return;
    }
    if (s.phase === 'lobby') {
      PQ.append(app, lobbyHeader());
      PQ.append(app, lobbyView());
      PQ.append(app, lobbyFooter());
    } else if (s.phase === 'question' && s.game === 'A') {
      var qa = quizQuestionView();
      for (var i = 0; i < qa.length; i++) if (qa[i]) PQ.append(app, qa[i]);
    } else if (s.phase === 'question' && s.game === 'B') {
      var jb = jumpQuestionView();
      for (var j = 0; j < jb.length; j++) if (jb[j]) PQ.append(app, jb[j]);
    } else if (s.phase === 'reveal' && s.game === 'A') {
      var ra = quizRevealView();
      for (var k = 0; k < ra.length; k++) if (ra[k]) PQ.append(app, ra[k]);
    } else if (s.phase === 'reveal' && s.game === 'B') {
      var rb = jumpRevealView();
      for (var m = 0; m < rb.length; m++) if (rb[m]) PQ.append(app, rb[m]);
    } else if (s.phase === 'intro') {
      var iv = introView();
      for (var n = 0; n < iv.length; n++) if (iv[n]) PQ.append(app, iv[n]);
    } else if (s.phase === 'final') {
      var fv = finalView();
      for (var p = 0; p < fv.length; p++) if (fv[p]) PQ.append(app, fv[p]);
    }
    PQ.append(app, connBanner());
    PQ.append(app, toastEl());
    if (activeId) {
      var el = document.getElementById(activeId);
      if (el) {
        try { el.focus({ preventScroll: true }); } catch (e) {}
        if (selStart != null && el.setSelectionRange) {
          try { el.setSelectionRange(selStart, selEnd); } catch (e) {}
        }
      }
    }
  }

  function notFoundView() {
    return h('div', { class: 'card center' }, [
      h('div', { class: 'logo-emoji', text: '🔍' }),
      h('h2', { class: 'title-big', text: '방을 찾을 수 없어요' }),
      h('p', { class: 'muted', text: fatalRoom || '방이 만료됐거나 주소가 잘못됐어요.' }),
      h('button', { class: 'btn btn-yellow', text: '방 코드 다시 입력', onclick: function () { location.href = '/'; } })
    ]);
  }

  function connBanner() {
    if (connStatus === 'open') return null;
    return h('div', { class: 'conn-banner' }, [
      h('span', { class: 'spinner', style: { width: '14px', height: '14px', 'border-width': '2px', 'vertical-align': '-2px', 'margin-right': '6px' } }),
      state ? '연결이 끊겼어요. 다시 연결하는 중…' : '연결하는 중…'
    ]);
  }

  function toastEl() { return toastMsg ? h('div', { class: 'toast', text: toastMsg }) : null; }

  // ---------- 입장 화면 ----------
  function joinView() {
    var input = h('input', {
      type: 'text', id: 'nickInput', maxlength: '12', placeholder: '닉네임 (예: 민수)',
      autocomplete: 'off', spellcheck: 'false', enterkeyhint: 'go', value: nickDraft,
      oninput: function (e) { nickDraft = e.target.value; },
      onkeydown: function (e) { if (e.key === 'Enter') { e.preventDefault(); doJoin(); } }
    });
    return h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '12px' } }, [
      h('div', { class: 'center' }, [
        h('div', { class: 'logo-emoji', text: '🎯🫨' }),
        h('h1', { class: 'title-big', text: '파티 퀴즈 대결' }),
        h('p', { class: 'muted-light' }, ['방 코드 ', h('b', { text: CODE || '-' })])
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '닉네임을 알려 주세요' }),
        h('p', { class: 'muted', text: '회원가입 없이 닉네임만 넣으면 돼요.' }),
        input,
        h('div', { style: { height: '10px' } }),
        h('button', { class: 'btn btn-green btn-huge', id: 'joinBtn', text: '입장하기', onclick: doJoin }),
        joinError ? h('p', { class: 'err-box', style: { 'margin-top': '10px' }, text: joinError }) : null,
        connStatus !== 'open' && wsLink ? h('p', { class: 'muted center', style: { 'margin-top': '8px' }, text: '연결하는 중…' }) : null
      ]),
      h('div', { class: 'card-dark center' }, h('p', { class: 'muted-light', text: '🎯 초성 퀴즈 · 🫨 흔들기 대결 두 종목 개인전! 폰이 꼭 필요해요.' }))
    ]);
  }

  // ---------- 로비 ----------
  function lobbyHeader() {
    var s = state;
    return h('div', { class: 'center' }, [
      h('div', { class: 'logo-emoji', text: '🎉' }),
      h('h1', { class: 'title-big', text: '입장 완료!' })
    ]);
  }
  function lobbyView() {
    var s = state, my = s.my;
    return h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '12px' } }, [
      h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '내 닉네임' }),
        h('div', { class: 'winner-name', id: 'myNick', text: my.nickname }),
        h('p', { class: 'muted', text: '친구들 ' + s.player_count + '명이 기다리는 중 (최대 ' + s.max_players + '명)' })
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '🎮 오늘의 경기 (개인전)' }),
        h('p', null, [h('b', { text: '🎯 초성 퀴즈' }), ' — 초성만 보고 단어 1개 적기 (20초) · 겹칠수록 고득점!']),
        h('p', null, [h('b', { text: '🫨 흔들기 대결' }), ' — 폰을 들고 15초 힘껏 흔들기! 폰이 흔든 횟수를 세요']),
        h('p', { class: 'muted', text: '두 종목 점수를 합쳐 순위를 매겨요. 초성 퀴즈는 같은 단어를 낸 친구가 많을수록 점수가 높아요!' })
      ])
    ]);
  }
  function lobbyFooter() {
    return h('div', { class: 'card-dark center' }, h('p', { class: 'muted-light', text: '호스트가 시작하면 화면에 문제가 떠요. 이 화면을 그대로 두세요!' }));
  }

  // ---------- 상단 바 ----------
  function topbar() {
    var s = state, my = s.my;
    return h('div', { class: 'topbar' }, [
      h('div', { class: 'topbar-line' }, [
        h('span', { class: 'chip chip-yellow', text: PQ.gameLabel(s.game) }),
        h('span', { class: 'chip', text: s.round_no + ' / ' + s.total_rounds }),
        h('span', { class: 'chip', text: '👥 ' + s.connected_count })
      ]),
      h('div', { class: 'stat-row' }, [
        h('div', { class: 'stat' }, [h('div', { class: 'k', text: '내 점수' }), h('div', { class: 'v', id: 'myScore', text: fmt(my.score) })]),
        h('div', { class: 'stat' }, [h('div', { class: 'k', text: '내 순위' }), h('div', { class: 'v', id: 'myRank' }, [my.rank + '위', h('small', null, ' / ' + my.total_players + '명')])])
      ])
    ]);
  }

  // ---------- 초성 퀴즈: 문제 (초성만 · 단어 1개만 입력) ----------
  function quizQuestionView() {
    var s = state, q = s.question, my = s.my;
    var maxLen = (s.scoring && s.scoring.word_max_len) || 12;
    var base = (s.scoring && s.scoring.overlap_base) || 300;
    var top = base + ((s.scoring && s.scoring.overlap_bonus) || 700);
    var body, banner = null;
    if (my.answered) {
      body = h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '내가 낸 단어' }),
        h('div', { class: 'ans-big mine-word', id: 'myWord', text: my.text }),
        h('p', { class: 'muted', text: '한 단어만 낼 수 있어요 (바꿀 수 없어요). 결과는 라운드가 끝나면 공개!' })
      ]);
      banner = h('div', { class: 'banner wait', id: 'submittedBanner', text: '제출 완료! 친구들이 내는 중이에요' });
    } else {
      body = h('div', { class: 'card text-answer' }, [
        h('input', {
          type: 'text', id: 'answerInput', maxlength: String(maxLen), placeholder: '초성에 맞는 단어 하나',
          autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'done', value: textDraft,
          oninput: function (e) { textDraft = e.target.value; },
          onkeydown: function (e) { if (e.key === 'Enter') { e.preventDefault(); submitWord(); } }
        }),
        h('button', { class: 'btn btn-yellow btn-huge', id: 'submitWordBtn', disabled: submitPending,
          text: submitPending ? '내는 중…' : '이 단어 내기', onclick: submitWord }),
        h('p', { class: 'muted center', text: '한글 단어 1개만 · 낸 뒤에는 바꿀 수 없어요' })
      ]);
      if (submitPending) banner = h('div', { class: 'banner wait', text: '내는 중…' });
    }
    return [
      topbar(),
      h('div', { class: 'card' }, h('div', { class: 'timer-wrap' }, [
        h('div', { class: 'timer-num', id: 'timeNum' }, [h('span', { id: 'timeNumV', text: '20' }), h('small', null, '초')]),
        h('div', { class: 'bar', id: 'timeBar' }, h('i', { id: 'timeFill' }))
      ])),
      h('div', { class: 'card question-card', 'data-qid': q.id, 'data-cho': q.cho }, [
        h('div', { class: 'cho', id: 'choText', text: q.cho }),
        h('p', { class: 'hint', text: '이 초성으로 떠오르는 단어 하나!' }),
        h('p', { class: 'hint-sub', text: '같은 단어를 낸 친구가 많을수록 고득점 · 혼자 ' + fmt(base) + '점 · 모두 같으면 ' + fmt(top) + '점' })
      ]),
      body,
      banner
    ];
  }

  // ---------- 초성 퀴즈: 공개 (텔레파시 결과) ----------
  function quizRevealView() {
    var s = state, r = s.reveal, my = s.my, res = my.result || {};
    var banner;
    if (res.status === 'valid') {
      var count = res.count || 1, totalValid = res.total_valid || 0;
      if (count >= 2 && count === totalValid) {
        banner = h('div', { class: 'banner good' }, ['텔레파시 대성공! 🎉 +' + fmt(res.gain) + '점',
          h('small', null, totalValid + '명 모두 같은 단어 ‘' + res.word + '’!')]);
      } else if (count === 1 && totalValid === 1) {
        banner = h('div', { class: 'banner gray' }, ['유효한 단어는 나 혼자! +' + fmt(res.gain) + '점',
          h('small', null, '‘' + res.word + '’ — 이번 라운드 유효 답안 1명')]);
      } else if (count === 1) {
        banner = h('div', { class: 'banner gray' }, ['혼자 다른 생각… 🥲 +' + fmt(res.gain) + '점',
          h('small', null, '‘' + res.word + '’ — 나 혼자만 낸 단어예요 · 유효 ' + totalValid + '명 중 1명')]);
      } else {
        banner = h('div', { class: 'banner good' }, ['텔레파시 성공! 🎉 +' + fmt(res.gain) + '점',
          h('small', null, '유효 ' + totalValid + '명 중 ' + count + '명과 통했어요 · ‘' + res.word + '’')]);
      }
    } else if (res.status === 'wrong' && res.reason === 'not_in_dict') {
      banner = h('div', { class: 'banner bad' }, ['사전에 없는 단어예요 (0점)',
        h('small', null, '국어사전에서 ‘' + (res.word || '') + '’를 찾을 수 없어요')]);
    } else if (res.status === 'wrong') {
      banner = h('div', { class: 'banner bad' }, ['초성이 맞지 않아요 (0점)',
        h('small', null, '‘' + (res.word || '') + '’의 초성은 ' + (res.word_cho || '?') + ' · 문제 초성은 ' + r.cho)]);
    } else {
      banner = h('div', { class: 'banner gray' }, ['안 냈어요 (0점)', h('small', null, '다음엔 꼭 한 단어 적어 봐요')]);
    }
    var myCard;
    if (res.word) {
      var myChip = null;
      if (res.status === 'valid') {
        myChip = h('span', { class: 'chip ' + ((res.count || 1) === 1 ? 'chip-dark' : 'chip-green'),
          text: (res.count || 1) + '명 겹침 · +' + fmt(res.gain) + '점' });
      } else {
        myChip = h('span', { class: 'chip chip-red', text: '오답 · 0점' });
      }
      myCard = h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '내가 낸 단어' }),
        h('div', { class: 'ans-big ' + (res.status === 'valid' ? '' : 'bad-word'), id: 'revealMyWord', text: res.word }),
        myChip
      ]);
    }
    var topWords = r.top_words || [];
    var wordsCard = h('div', { class: 'card' }, [
      h('h2', { text: '🔥 인기 단어 TOP ' + Math.max(topWords.length, 1) }),
      topWords.length ? h('div', { class: 'lb', id: 'topWords' }, topWords.map(function (t) {
        var mine = res.word === t.word && res.status === 'valid';
        return h('div', { class: 'lb-row' + (mine ? ' me' : '') }, [
          h('span', { class: 'rk r' + t.rank, text: String(t.rank) }),
          h('span', { class: 'nm', text: t.word }),
          h('span', { class: 'cnt', text: t.count + '명' }),
          h('span', { class: 'gain', text: '+' + fmt(t.score) })
        ]);
      })) : h('p', { class: 'muted', text: '유효한 단어가 없었어요.' }),
      h('div', { class: 'row wrap', style: { 'justify-content': 'center', 'margin-top': '10px' } }, [
        h('span', { class: 'chip chip-green', text: '유효 ' + r.valid_count + '명' }),
        h('span', { class: 'chip chip-red', text: '오답 ' + r.wrong_count + '명' }),
        h('span', { class: 'chip chip-dark', text: '미제출 ' + r.none_count + '명' }),
        h('span', { class: 'chip chip-yellow', text: '단독 단어 ' + r.solo_count + '개' })
      ])
    ]);
    var delta = '';
    if (my.prev_rank != null && my.rank != null) {
      if (my.rank < my.prev_rank) delta = ' ▲' + (my.prev_rank - my.rank);
      else if (my.rank > my.prev_rank) delta = ' ▼' + (my.rank - my.prev_rank);
    }
    return [
      topbar(),
      banner,
      myCard,
      wordsCard,
      h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '이번 문제 초성' }),
        h('div', { class: 'cho-small', text: r.cho }),
        h('p', { class: 'muted', text: '오답 = 사전에 없는 단어 ' + r.not_in_dict_count + '명 · 초성 불일치 ' + r.cho_mismatch_count + '명' })
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '🏆 누적 순위 TOP ' + Math.min(5, my.total_players) }),
        lbList(r.top, 'A', my.nickname),
        h('p', { class: 'muted center', style: { 'margin-top': '8px' }, text: '내 순위 ' + my.rank + '위 / ' + my.total_players + '명' + delta + ' · 다음 문제는 호스트가 넘겨요' })
      ])
    ];
  }

  function lbList(items, game, myNick) {
    if (!items || !items.length) return h('p', { class: 'muted', text: '아직 기록이 없어요.' });
    return h('div', { class: 'lb' }, items.map(function (t) {
      var kids = [h('span', { class: 'rk r' + t.rank, text: String(t.rank) }), h('span', { class: 'nm', text: t.nickname })];
      if (game === 'B' && t.count != null) kids.push(h('span', { class: 'cnt', text: t.count + '회' }));
      kids.push(h('span', { class: 'sc', text: fmt(t.score) }));
      if (t.gain) kids.push(h('span', { class: 'gain', text: '+' + fmt(t.gain) }));
      return h('div', { class: 'lb-row' + (t.nickname === myNick ? ' me' : '') }, kids);
    }));
  }

  // ---------- 흔들기 대결: 준비(intro) ----------
  function introView() {
    var j = state.intro.jump;
    return [
      topbar(),
      h('div', { class: 'card center' }, [
        h('div', { class: 'jump-emoji', text: '🫨' }),
        h('h2', { class: 'title-big', text: '다음 종목: 흔들기 대결' }),
        h('ul', { class: 'rules', style: { 'text-align': 'left' } }, [
          h('li', { text: '호스트가 시작하면 화면에 [시작] 버튼이 나타나요.' }),
          h('li', { text: '[시작]을 누르면 ' + (j.duration_ms / 1000) + '초 동안 폰을 힘껏 흔들기!' }),
          h('li', { text: '폰을 꼭 잡고 팔로 크게 흔들어요. 폰이 흔든 횟수를 세어요.' }),
          h('li', { text: '점수 = 횟수 × ' + fmt(j.points_per_jump) + '점 + 최다 기록 보너스 ' + fmt(j.first_place_bonus) + '점' })
        ]),
        h('p', { class: 'warn-box', style: { 'text-align': 'left' }, text: '⚠️ 주변 사람·물건과 부딪히지 않게 안전한 자리를 잡아요.' })
      ]),
      h('div', { class: 'card-dark center' }, h('p', { class: 'muted-light', text: '호스트를 기다려 주세요…' }))
    ];
  }

  // ---------- 흔들기 대결: 진행 ----------
  function jumpQuestionView() {
    var s = state, j = s.jump, my = s.my, jp = my.jump || { state: 'none' };
    var now = Date.now() + offset;
    var windowRem = s.deadline - now;
    var js = jp.state;
    if (js === 'none' && jumpSession && (jumpSession.phase === 'countdown' || jumpSession.phase === 'await_start')) js = 'countdown';
    if (js === 'none') {
      var canStart = windowRem > j.duration_ms + 500;
      return [
        topbar(),
        h('div', { class: 'card center' }, [
          h('div', { class: 'jump-emoji', text: '🫨' }),
          h('h2', { class: 'title-big', text: '흔들기 대결' }),
          h('p', { class: 'hint', text: (j.duration_ms / 1000) + '초 동안 폰을 힘껏 흔들어요!' }),
          h('ul', { class: 'rules', style: { 'text-align': 'left' } }, [
            h('li', { text: '폰을 꼭 잡은 채 [시작]을 누르세요.' }),
            h('li', { text: '3, 2, 1 뒤에 ' + (j.duration_ms / 1000) + '초가 시작돼요.' }),
            h('li', { text: '폰이 흔든 횟수를 자동으로 세요.' })
          ]),
          h('p', { class: 'muted', text: '점수 = 횟수 × ' + fmt(j.points_per_jump) + '점 + 최다 기록 보너스 ' + fmt(j.first_place_bonus) + '점' }),
          !canStart ? h('p', { class: 'warn-box', style: { 'margin-top': '8px' }, text: '시작할 시간이 부족해요. 다음 판에 도전!' }) : null
        ]),
        sensorError
          ? h('div', { class: 'card center' }, [
              h('div', { class: 'jump-emoji', text: '📵' }),
              h('h2', { text: '센서를 쓸 수 없어요' }),
              h('p', { class: 'err-box', text: sensorError }),
              h('p', { class: 'muted', text: '이번 흔들기 대결은 기록 없이 넘어가요. (수동 입력은 지원하지 않아요) 호스트 화면을 봐 주세요.' })
            ])
          : h('button', { class: 'btn btn-green btn-huge', id: 'jumpStartBtn', disabled: !canStart, onclick: onJumpStart, text: '시작하기 🫨' }),
        sensorError ? null : h('p', { class: 'footer-note', text: '이 게임은 폰의 가속도 센서(DeviceMotion)를 사용해요. 센서를 쓸 수 없는 폰은 기록 없이 넘어가요.' })
      ];
    }
    if (js === 'countdown' && jumpSession) {
      var cdLeft = Math.max(1, Math.ceil((jumpSession.countdownEnds - Date.now()) / 1000));
      return [
        topbar(),
        h('div', { class: 'jump-stage' }, [
          h('p', { class: 'jump-lead', text: '폰을 꼭 잡고 준비!' }),
          h('div', { class: 'jump-count', id: 'cdNum', text: String(cdLeft) }),
          h('p', { class: 'muted-light', text: '3초 뒤에 시작돼요 · 지금부터 흔들 준비!' })
        ])
      ];
    }
    if (js === 'jumping') {
      var rem = jumpSession ? jumpSession.deadlineAt - (Date.now() + offset) : 0;
      var cnt = jumpSession ? jumpSession.counter.count : 0;
      return [
        topbar(),
        h('div', { class: 'jump-stage' }, [
          h('p', { class: 'jump-lead', text: '지금 흔들어요! 🫨' }),
          h('div', { class: 'jump-count', id: 'jumpCount' }, [h('span', { id: 'jumpCountNum', text: String(cnt) }), h('small', null, '회')]),
          h('div', { class: 'jump-time-row' }, [
            h('span', { class: 'jump-time', id: 'jumpTimeNum', text: String(Math.max(0, Math.ceil(rem / 1000))) }),
            h('span', { class: 'jump-time-unit', text: '초 남음' })
          ]),
          h('div', { class: 'bar', id: 'jumpTimeBar', style: { height: '20px', 'margin-top': '8px' } }, h('i', { id: 'jumpTimeFill' })),
          h('p', { class: 'muted-light', text: '폰을 꼭 잡고 계속 흔들어요! 시간이 0이 되면 자동으로 기록이 올라가요.' })
        ])
      ];
    }
    if (js === 'finished') {
      return [
        topbar(),
        h('div', { class: 'jump-stage' }, [
          h('div', { class: 'jump-emoji', text: '🎉' }),
          h('h2', { class: 'title-big', text: '기록 완료!' }),
          h('div', { class: 'jump-count' }, [h('span', { text: String(jp.count != null ? jp.count : 0) }), h('small', null, '회')]),
          jp.capped ? h('p', { class: 'warn-box', text: '⚠️ 기록이 비정상적으로 빨라서 상한(초당 ' + j.max_jumps_per_second + '회)에 맞춰 ' + jp.count + '회로 조정됐어요.' }) : null,
          h('p', { class: 'muted-light', text: '점수는 모두 끝나면 공개돼요. 호스트 화면을 봐 주세요!' })
        ])
      ];
    }
    // failed
    var reason = jp.reason || 'no_sensor';
    var msg = sensorError || SENSOR_MSG[reason] || SENSOR_MSG.no_sensor;
    return [
      topbar(),
      h('div', { class: 'card center' }, [
        h('div', { class: 'jump-emoji', text: '📵' }),
        h('h2', { class: 'title-big', text: '센서를 쓸 수 없어요' }),
        h('p', { class: 'err-box', id: 'sensorErrorBox', text: msg }),
        h('p', { class: 'muted', text: '이번 흔들기 대결은 기록 없이 넘어가요. (수동 입력은 지원하지 않아요) 호스트 화면을 봐 주세요.' })
      ])
    ];
  }

  function jumpRevealView() {
    var s = state, r = s.reveal, my = s.my, res = my.result || {};
    var banner;
    if (res.status === 'finished') {
      var txt = res.count + '회! +' + fmt(res.gain) + '점' + (res.bonus ? ' (1등 보너스 +' + fmt(res.bonus) + ')' : '');
      banner = h('div', { class: 'banner good' }, [txt, h('small', null, res.count > 0 ? '흔들기 ' + res.count + '회 × ' + fmt(r.points_per_jump) + '점' : '다음엔 더 세게!')]);
    } else if (res.status === 'failed') {
      banner = h('div', { class: 'banner gray' }, ['센서를 쓸 수 없어 기록이 없어요', h('small', null, '이번 판은 0점으로 넘어가요')]);
    } else {
      banner = h('div', { class: 'banner gray' }, ['기록 없음 (0회)', h('small', null, '시작을 누르지 않았어요')]);
    }
    var delta = '';
    if (my.prev_rank != null && my.rank != null) {
      if (my.rank < my.prev_rank) delta = ' ▲' + (my.prev_rank - my.rank);
      else if (my.rank > my.prev_rank) delta = ' ▼' + (my.rank - my.prev_rank);
    }
    return [
      topbar(),
      banner,
      res.capped ? h('div', { class: 'warn-box', text: '⚠️ ' + (res.raw_count != null ? res.raw_count + '회' : '너무 큰 기록') + '가 비정상적으로 빨라서 초당 ' + s.jump.max_jumps_per_second + '회 상한(' + res.count + '회)으로 조정됐어요.' }) : null,
      h('div', { class: 'card center' }, [
        h('div', { class: 'jump-emoji', text: '🏆' }),
        h('p', { class: 'muted', text: '최다 기록' }),
        h('div', { class: 'winner-name', text: r.max_count + '회' }),
        r.bonus_winners && r.bonus_winners.length ? h('p', { class: 'muted', text: '👑 1등 보너스 +' + fmt(r.bonus) + '점 · ' + r.bonus_winners.join(', ') }) : null
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '🏆 순위 TOP ' + Math.min(5, my.total_players) }),
        lbList(r.top, 'B', my.nickname),
        h('p', { class: 'muted center', style: { 'margin-top': '8px' }, text: '내 순위 ' + my.rank + '위 / ' + my.total_players + '명' + delta + ' · 합산 점수 ' + fmt(my.score) + '점' })
      ])
    ];
  }

  // ---------- 경품 룰렛 (럭키드로우) ----------
  function rouletteView() {
    var r = state.roulette;
    if (r.status === 'open') {
      return [
        h('div', { class: 'center' }, [h('div', { class: 'logo-emoji', text: '🎁' }), h('h1', { class: 'title-big', text: '경품 룰렛' })]),
        h('div', { class: 'card center', id: 'roulettePreparing' }, [
          h('div', { class: 'roulette-spinner', text: '🎡' }),
          h('p', { class: 'hint', text: '호스트가 경품 추첨을 준비하고 있어요!' }),
          h('p', { class: 'muted', text: '잠시만 기다려 주세요. 곧 룰렛이 돌기 시작해요.' })
        ])
      ];
    }
    if (r.status === 'spinning') {
      return [
        h('div', { class: 'card center roulette-live', id: 'rouletteSpinning' }, [
          h('div', { class: 'logo-emoji', text: '🎁' }),
          h('h2', { class: 'title-big', text: '경품 룰렛' }),
          h('p', { class: 'roulette-prize', id: 'roulettePrizeName', text: '🎁 ' + r.prize }),
          h('div', { class: 'roulette-spinner', text: '🎡' }),
          h('div', { class: 'roulette-wait', id: 'rouletteWaiting', text: '두근두근 추첨 중...' }),
          h('p', { class: 'muted-light', text: '누가 당첨될까요? 👀' })
        ])
      ];
    }
    var w = r.winner || {};
    if (r.is_winner) {
      return [
        h('div', { class: 'card center roulette-win', id: 'rouletteWin' }, [
          h('div', { class: 'roulette-confetti', text: '🎉🎊🎉' }),
          h('h2', { class: 'title-big roulette-win-title', id: 'rouletteWinTitle', text: '🎉 축하해요! 당첨!' }),
          h('div', { class: 'roulette-winner-name', id: 'rouletteWinnerName', text: w.nickname + '님' }),
          h('p', { class: 'roulette-prize', id: 'roulettePrizeName', text: '🎁 ' + w.prize }),
          h('p', { class: 'muted', text: '축하해요! 호스트 화면을 보고 상품을 받아 가세요 😊' })
        ])
      ];
    }
    return [
      h('div', { class: 'card center roulette-lose', id: 'rouletteLose' }, [
        h('div', { class: 'logo-emoji', text: '🎁' }),
        h('h2', { class: 'title-big', id: 'rouletteWinnerMsg', text: w.nickname + '님 당첨! 👏' }),
        h('p', { class: 'roulette-prize', id: 'roulettePrizeName', text: '🎁 ' + w.prize }),
        h('p', { class: 'muted', text: '다음 차례를 기다려요! 호스트가 룰렛을 닫으면 게임으로 돌아가요.' })
      ])
    ];
  }

  // ---------- 최종 결과 ----------
  function finalView() {
    var s = state, f = s.final, my = s.my;
    var top = (f.ranking || []).slice(0, 5);
    var mine = null;
    for (var i = 0; i < f.ranking.length; i++) if (f.ranking[i].nickname === my.nickname) { mine = f.ranking[i]; break; }
    var podium = f.podium || [];
    var byRank = {};
    podium.forEach(function (p) { byRank[p.rank] = p; });
    function spot(cls, medal, p) {
      return h('div', { class: 'spot ' + cls }, [h('div', { class: 'medal', text: medal }), h('div', { class: 'nm', text: p.nickname }), h('div', { class: 'sc', text: fmt(p.score) + '점' })]);
    }
    var played = f.games_played || [];
    var myRank = f.my_rank || my.rank;
    return [
      h('div', { class: 'center' }, [h('div', { class: 'logo-emoji', text: '🏆' }), h('h1', { class: 'title-big', text: '최종 결과' })]),
      f.winner ? h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '우승자' }),
        h('div', { class: 'winner-name', id: 'winnerName', text: '👑 ' + f.winner.nickname }),
        h('p', { class: 'muted', text: fmt(f.winner.score) + '점' }),
        h('div', { class: 'podium' }, [byRank[2] ? spot('p2', '🥈', byRank[2]) : null, byRank[1] ? spot('p1', '🥇', byRank[1]) : null, byRank[3] ? spot('p3', '🥉', byRank[3]) : null])
      ]) : null,
      h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '내 최종 순위' }),
        h('div', { class: 'winner-name', id: 'myFinalRank', text: myRank + '위' }),
        h('p', { class: 'my-final', id: 'myFinalScore', text: '총 ' + fmt(my.score) + '점' + (played.indexOf('A') >= 0 ? ' · 🎯 초성 ' + fmt(my.scores.A) + '점' : '') + (played.indexOf('B') >= 0 ? ' · 🫨 흔들기 ' + fmt(my.scores.B) + '점' : '') }),
        myRank === 1 ? h('p', { class: 'hint', text: '🎉 축하해요, 우승!' }) : null
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '최종 순위 TOP ' + Math.min(5, f.total_players) }),
        h('div', { class: 'lb' }, top.map(function (p) {
          return h('div', { class: 'lb-row' + (p.nickname === my.nickname ? ' me' : '') }, [
            h('span', { class: 'rk r' + p.rank, text: String(p.rank) }),
            h('span', { class: 'nm', text: p.nickname }),
            h('span', { class: 'sc', text: fmt(p.score) })
          ]);
        })),
        mine && mine.rank > 5 ? h('div', { class: 'lb', style: { 'margin-top': '8px' } }, h('div', { class: 'lb-row me' }, [
          h('span', { class: 'rk', text: String(mine.rank) }),
          h('span', { class: 'nm', text: mine.nickname }),
          h('span', { class: 'sc', text: fmt(mine.score) })
        ])) : null,
        h('p', { class: 'muted center', style: { 'margin-top': '8px' }, text: '호스트가 새 게임을 시작하면 다시 할 수 있어요' })
      ])
    ];
  }

  // ------------------------------------------------------------ 시작
  if (MISSING) {
    render();
  } else {
    var saved = loadSaved();
    render();
    if (saved && saved.token && saved.nickname) {
      // 새로고침·재접속: 저장된 토큰으로 조용히 다시 들어간다
      nickDraft = saved.nickname;
      connect(saved.nickname, saved.token);
    }
  }
})();
