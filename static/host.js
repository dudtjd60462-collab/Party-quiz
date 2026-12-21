/* 호스트 화면: 방 생성/안내, 종목 선택, 라운드 진행(공개·다음·건너기·끝내기), 최종 순위 */
(function () {
  'use strict';
  var h = PQ.h, clear = PQ.clear, fmt = PQ.fmt;
  var app = document.getElementById('app');
  var CODE = (app.dataset.code || '').trim().toUpperCase();
  var MISSING = app.dataset.missing || '';
  var TOKEN = '';
  var state = null;
  var offset = 0;
  var wsLink = null;
  var connStatus = 'connecting';
  var fatal = '';           // room_not_found | host_auth | no_token
  var toastMsg = '', toastTimer = null;
  var busyUntil = 0;
  var lastAct = { type: '', t: 0 };
  var cfg = null;           // { A: bool, B: bool, countA: number }
  var rPrizeDraft = null;   // 경품 룰렛 입력값 (null 이면 서버 상태에서 초기화)
  var rExcludeDraft = null;
  var rouletteAnim = null;  // requestAnimationFrame id

  function toast(msg) {
    toastMsg = msg;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastMsg = ''; render(); }, 2400);
    render();
  }

  function tokenKey() { return 'pq_host_' + CODE; }

  function readToken() {
    // 다른 기기에서 호스트 링크(/host/CODE#h=토큰)로 들어온 경우: 저장하고 주소에서 지운다
    var m = /(?:^|[#&])h=([^&]+)/.exec(location.hash || '');
    if (m) {
      var t = '';
      try { t = decodeURIComponent(m[1]); } catch (e) { t = m[1]; }
      try { localStorage.setItem(tokenKey(), t); } catch (e) {}
      try { history.replaceState(null, '', location.pathname); } catch (e) {}
      return t;
    }
    try { return localStorage.getItem(tokenKey()) || ''; } catch (e) { return ''; }
  }

  function copyText(text, okMsg) {
    function fallback() {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) {}
      document.body.removeChild(ta);
      toast(ok ? okMsg : '복사가 안 됐어요. 링크를 길게 눌러 직접 복사해 주세요.');
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { toast(okMsg); }, fallback);
    } else fallback();
  }

  // ------------------------------------------------------------ 연결

  function connect() {
    if (!TOKEN) { fatal = 'no_token'; render(); return; }
    wsLink = PQ.connect({
      onOpen: function (ws) {
        ws.send(JSON.stringify({ type: 'host', code: CODE, token: TOKEN }));
      },
      onMessage: function (m) {
        if (m.t === 'state') {
          state = m;
          offset = m.server_now - Date.now();
          if (!cfg && m.config) {
            cfg = { A: m.config.games.indexOf('A') >= 0, B: m.config.games.indexOf('B') >= 0, countA: m.config.counts.A || 10 };
          }
          render();
        } else if (m.t === 'notice') {
          if (m.code === 'host_auth' || m.code === 'room_not_found') {
            fatal = m.code;
            render();
          } else {
            toast(m.message || '지금은 할 수 없어요.');
          }
        }
      },
      onStatus: function (s) { connStatus = s; render(); }
    });
  }

  function act(type, extra) {
    if (!wsLink || !wsLink.isOpen()) { toast('연결 중이에요. 잠시 후 다시 눌러 주세요.'); return; }
    var now = Date.now();
    // 같은 버튼을 아주 빠르게 두 번 누른 경우만 무시 (다른 버튼/다른 단계는 그대로 보낸다)
    if (type === lastAct.type && now - lastAct.t < 150) return;
    lastAct = { type: type, t: now };
    var msg = { type: type };
    if (extra) for (var k in extra) msg[k] = extra[k];
    if (msg.round_no == null && state && ['host:next', 'host:skip', 'host:reveal', 'host:end'].indexOf(type) >= 0) {
      msg.round_no = state.round_no;
    }
    wsLink.send(msg);
  }

  function confirmEnd() {
    if (window.confirm('지금 점수로 게임을 끝낼까요?\n(현재 라운드는 점수에 들어가지 않아요)')) act('host:end');
  }

  function startGame() {
    if (!state) return;
    var games = [];
    if (cfg.A) games.push('A');
    if (cfg.B) games.push('B');
    if (!games.length) { toast('종목을 하나 이상 골라 주세요.'); return; }
    act('host:start', { games: games, counts: { A: cfg.countA } });
  }

  // ------------------------------------------------------------ 렌더

  function render() {
    var active = document.activeElement;
    var activeId = active && active.id ? active.id : null;
    var selStart = null, selEnd = null;
    if (activeId && active.setSelectionRange) {
      try { selStart = active.selectionStart; selEnd = active.selectionEnd; } catch (e) {}
    }
    clear(app);
    if (MISSING) { PQ.append(app, notFoundView('방을 찾을 수 없어요', '방 코드 ' + MISSING + ' 인 방이 없어요. 방이 만료됐거나 주소가 잘못됐어요.')); PQ.append(app, connBanner()); return; }
    if (!CODE) {
      PQ.append(app, h('div', { class: 'card center' }, [
        h('div', { class: 'spinner' }),
        h('h2', { text: '방 만드는 중…' }),
        h('p', { class: 'muted', text: '잠시만 기다려 주세요.' }),
        h('p', { class: 'err-box hidden', id: 'createErr' })
      ]));
      return;
    }
    if (fatal) {
      var title = fatal === 'no_token' ? '호스트 권한이 없어요' : (fatal === 'host_auth' ? '호스트 권한이 없어요' : '방을 찾을 수 없어요');
      var desc = fatal === 'no_token'
        ? '이 방은 방을 만든 기기(또는 호스트 링크)에서만 진행할 수 있어요.'
        : (fatal === 'host_auth' ? '호스트 토큰이 이 방과 맞지 않아요.' : '방이 만료됐거나 주소가 잘못됐어요.');
      PQ.append(app, notFoundView(title, desc));
      return;
    }
    if (!state) {
      PQ.append(app, h('div', { class: 'card center' }, [h('div', { class: 'spinner' }), h('h2', { text: '방에 연결하는 중…' })]));
      PQ.append(app, connBanner());
      return;
    }
    if (!cfg) cfg = { A: true, B: true, countA: (state.defaults && state.defaults.counts.A) || 10 };

    if (!state.roulette) { rPrizeDraft = null; rExcludeDraft = null; }
    if (state.roulette) {
      cancelRouletteAnim();
      var rv = hostRouletteView();
      for (var r = 0; r < rv.length; r++) if (rv[r]) PQ.append(app, rv[r]);
      PQ.append(app, connBanner());
      PQ.append(app, toastEl());
      afterRouletteRender();
      if (activeId === 'roulettePrize') {
        var pel = document.getElementById(activeId);
        if (pel) {
          try { pel.focus({ preventScroll: true }); } catch (e) {}
          if (selStart != null) { try { pel.setSelectionRange(selStart, selEnd); } catch (e) {} }
        }
      }
      return;
    }

    var parts;
    if (state.phase === 'lobby') {
      PQ.append(app, lobbyView());
    } else if (state.phase === 'question') {
      parts = state.game === 'A' ? hostQuizQuestion() : hostJumpQuestion();
      for (var i = 0; i < parts.length; i++) if (parts[i]) PQ.append(app, parts[i]);
    } else if (state.phase === 'reveal') {
      parts = state.game === 'A' ? hostQuizReveal() : hostJumpReveal();
      for (var j = 0; j < parts.length; j++) if (parts[j]) PQ.append(app, parts[j]);
    } else if (state.phase === 'intro') {
      parts = hostIntro();
      for (var k = 0; k < parts.length; k++) if (parts[k]) PQ.append(app, parts[k]);
    } else if (state.phase === 'final') {
      parts = hostFinal();
      for (var q = 0; q < parts.length; q++) if (parts[q]) PQ.append(app, parts[q]);
    }
    PQ.append(app, connBanner());
    PQ.append(app, toastEl());
  }

  function notFoundView(title, desc) {
    return h('div', { class: 'card center' }, [
      h('div', { class: 'logo-emoji', text: '🔍' }),
      h('h2', { class: 'title-big', text: title }),
      h('p', { class: 'muted', text: desc }),
      h('div', { style: { height: '10px' } }),
      h('button', { class: 'btn btn-yellow', text: '새 방 만들기', onclick: function () { location.href = '/host'; } }),
      h('div', { style: { height: '8px' } }),
      h('button', { class: 'btn btn-ghost', text: '처음 화면으로', onclick: function () { location.href = '/'; } })
    ]);
  }

  function connBanner() {
    if (connStatus === 'open') return null;
    return h('div', { class: 'conn-banner' }, [h('span', { class: 'spinner', style: { width: '14px', height: '14px', 'border-width': '2px', 'vertical-align': '-2px', 'margin-right': '6px' } }), '연결이 끊겼어요. 다시 연결하는 중…']);
  }

  function toastEl() { return toastMsg ? h('div', { class: 'toast', text: toastMsg }) : null; }

  function topbar() {
    var s = state;
    return h('div', { class: 'topbar' }, [
      h('div', { class: 'topbar-line' }, [
        h('span', { class: 'chip chip-yellow', text: PQ.gameLabel(s.game) }),
        h('span', { class: 'chip', text: '문제 ' + s.round_no + ' / ' + s.total_rounds }),
        h('span', { class: 'chip', text: '👥 ' + s.connected_count + '/' + s.player_count }),
        h('span', { class: 'chip', text: '방 ' + s.code })
      ]),
      h('button', { class: 'btn btn-sm btn-roulette', id: 'rouletteOpenBtn', text: '🎁 경품 룰렛', onclick: rouletteOpenAction })
    ]);
  }

  function timerCard(numId, numWrapId) {
    return h('div', { class: 'card' }, h('div', { class: 'timer-wrap' }, [
      h('div', { class: 'timer-num', id: numWrapId }, [h('span', { id: numId, text: '0' }), h('small', null, '초')]),
      h('div', { class: 'bar', id: 'timeBar' }, h('i', { id: 'timeFill' }))
    ]));
  }

  // ---------- 로비 ----------
  function lobbyView() {
    var s = state;
    var link = location.origin + '/play/' + s.code;
    var players = s.players || [];
    var canStart = s.connected_count > 0 && (cfg.A || cfg.B);
    var poolA = s.pool.A;
    var counts = [5, 10, 15, 20, 30, poolA].filter(function (n, i, arr) { return n <= poolA && arr.indexOf(n) === i; }).sort(function (a, b) { return a - b; });
    if (counts.indexOf(cfg.countA) < 0) cfg.countA = Math.min(cfg.countA, poolA);

    var select = h('select', { disabled: !cfg.A, id: 'countASelect', onchange: function (e) { cfg.countA = parseInt(e.target.value, 10); } },
      counts.map(function (n) {
        return h('option', { value: String(n), selected: cfg.countA === n, text: n === poolA ? '전체 ' + n + '문제' : n + '문제' });
      }));

    var hostLink = location.origin + '/host/' + s.code + '#h=' + encodeURIComponent(TOKEN);

    return h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '12px' } }, [
      h('div', { class: 'center' }, [
        h('div', { class: 'logo-emoji', text: '🎉' }),
        h('h1', { class: 'title-big', text: '파티 퀴즈 대결' }),
        h('p', { class: 'muted-light', text: '개인전 · 두 종목 합산 순위' })
      ]),
      h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '참가자는 이 코드로 입장해요' }),
        h('div', { class: 'code-big', id: 'roomCode', text: s.code }),
        h('div', { class: 'link-box' }, [
          h('span', { id: 'playLink', text: link }),
          h('button', { class: 'btn btn-sm btn-dark', id: 'copyLinkBtn', text: '복사', onclick: function () { copyText(link, '참가 링크를 복사했어요!'); } })
        ])
      ]),
      h('div', { class: 'card' }, [
        h('h2', { id: 'lobbyCount', text: '👥 참가자 ' + s.player_count + ' / ' + s.max_players + '명' }),
        players.length
          ? h('div', { class: 'pill-list', id: 'lobbyPlayers' }, players.map(function (p) { return h('span', { class: 'pill' + (p.connected ? '' : ' off'), text: p.nickname }); }))
          : h('p', { class: 'muted', text: '아직 아무도 없어요. 참가 링크나 방 코드를 알려 주세요!' })
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '🎮 종목 고르기 (진행 순서: A → B)' }),
        h('div', { class: 'setting-row' }, [
          h('label', { class: 'chk' }, [
            h('input', { type: 'checkbox', id: 'chkA', checked: cfg.A, onchange: function (e) { cfg.A = e.target.checked; render(); } }),
            '🎯 초성 퀴즈'
          ]),
          select
        ]),
        h('div', { class: 'setting-row' }, [
          h('label', { class: 'chk' }, [
            h('input', { type: 'checkbox', id: 'chkB', checked: cfg.B, onchange: function (e) { cfg.B = e.target.checked; render(); } }),
            '🫨 흔들기 대결 (15초)'
          ]),
          h('span', { class: 'muted', text: '1판' })
        ]),
        h('p', { class: 'muted', text: '둘 다 고르면 초성 퀴즈 → 흔들기 대결 순서로 이어서 하고, 두 종목 점수를 합산해 순위를 매겨요. 초성 퀴즈는 초성만 보고 단어 1개 적기 — 같은 단어를 낸 사람이 많을수록 점수가 높아요(전원 일치 1,000점).' }),
        h('button', { class: 'btn btn-yellow btn-huge', id: 'startBtn', disabled: !canStart, onclick: startGame, text: '게임 시작 ▶' }),
        !s.connected_count ? h('p', { class: 'muted center', text: '참가자가 한 명 이상 들어오면 시작할 수 있어요.' }) : null
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '🎁 경품 룰렛 (럭키드로우)' }),
        h('p', { class: 'muted', text: '게임 진행과 상관없이 언제든 열어서 경품을 추첨할 수 있어요. 게임을 시작한 뒤에도 상단 [🎁 경품 룰렛] 버튼으로 열 수 있어요.' }),
        h('button', { class: 'btn btn-pink', id: 'rouletteOpenBtn', text: '🎁 경품 룰렛 열기', onclick: rouletteOpenAction })
      ]),
      h('div', { class: 'card' }, [
        h('button', { class: 'btn btn-sm btn-ghost', style: { width: '100%', 'min-height': '44px', 'font-size': '14px' }, text: '🔑 호스트 링크 복사 (다른 기기에서 이어하기)', onclick: function () { copyText(hostLink, '호스트 링크를 복사했어요. 다른 기기에서 열면 이어서 진행할 수 있어요.'); } })
      ])
    ]);
  }

  // ---------- 종목 A 문제 (초성만) ----------
  function hostQuizQuestion() {
    var s = state, q = s.question, p = s.progress;
    var pct = p.total > 0 ? Math.round(p.answered / p.total * 100) : 0;
    var sc = s.scoring || {};
    return [
      topbar(),
      timerCard('timeNumV', 'timeNum'),
      h('div', { class: 'card question-card', 'data-qid': q.id, 'data-cho': q.cho }, [
        h('div', { class: 'cho', text: q.cho }),
        h('p', { class: 'hint', text: '이 초성으로 단어 하나씩!' }),
        h('p', { class: 'hint-sub', text: '같은 단어를 낸 사람이 많을수록 고득점 · 혼자 ' + fmt(sc.overlap_base || 300) + '점 · 전원 일치 ' + fmt((sc.overlap_base || 300) + (sc.overlap_bonus || 700)) + '점' })
      ]),
      h('div', { class: 'card' }, [
        h('div', { class: 'row' }, [
          h('b', { id: 'progressText', text: '제출 ' + p.answered + ' / ' + p.total + '명' }),
          h('span', { class: 'grow' }),
          h('span', { class: 'muted', text: '전원 제출하면 자동 공개' })
        ]),
        h('div', { class: 'bar', style: { 'margin-top': '8px', background: '#e5e3f7' } }, h('i', { id: 'progressFill', style: { background: '#8b5cf6', width: pct + '%' } }))
      ]),
      h('div', { class: 'card', style: { display: 'flex', 'flex-direction': 'column', gap: '10px' } }, [
        h('button', { class: 'btn btn-yellow btn-huge', id: 'revealBtn', text: '결과 공개 👀', onclick: function () { act('host:reveal'); } }),
        h('div', { class: 'row' }, [
          h('button', { class: 'btn btn-ghost', text: '건너기 ⏭', onclick: function () { act('host:skip'); } }),
          h('button', { class: 'btn btn-ghost', text: '끝내기 🏁', onclick: confirmEnd })
        ])
      ])
    ];
  }

  function hostQuizReveal() {
    var s = state, r = s.reveal;
    var topWords = r.top_words || [];
    return [
      topbar(),
      h('div', { class: 'card center' }, [
        h('p', { class: 'muted', text: '이번 문제 초성' }),
        h('div', { class: 'cho-mid', text: r.cho }),
        topWords.length && topWords[0].count >= 2
          ? h('p', { class: 'hint', text: '가장 많이 겹친 단어: ' + topWords[0].word + ' (' + topWords[0].count + '명!)' })
          : (topWords.length ? h('p', { class: 'hint', text: '겹친 단어 없이 모두 달랐어요!' }) : h('p', { class: 'hint', text: '유효한 단어가 없었어요' })),
        h('div', { class: 'row wrap', style: { 'justify-content': 'center', 'margin-top': '10px' } }, [
          h('span', { class: 'chip chip-green', text: '유효 ' + r.valid_count + '명' }),
          h('span', { class: 'chip chip-red', text: '오답 ' + r.wrong_count + '명' }),
          h('span', { class: 'chip chip-dark', text: '미제출 ' + r.none_count + '명' }),
          h('span', { class: 'chip chip-yellow', text: '단독 단어 ' + r.solo_count + '개' })
        ]),
        h('p', { class: 'muted', style: { 'margin-top': '8px' }, text: '오답 = 사전에 없는 단어 ' + r.not_in_dict_count + '명 · 초성 불일치 ' + r.cho_mismatch_count + '명' })
      ]),
      h('div', { class: 'card' }, [
        h('h2', { id: 'topWordsTitle', text: '🔥 인기 단어 순위 (TOP ' + Math.max(topWords.length, 1) + ')' }),
        topWords.length ? h('div', { class: 'lb', id: 'topWords' }, topWords.map(function (t) {
          return h('div', { class: 'lb-row' }, [
            h('span', { class: 'rk r' + t.rank, text: String(t.rank) }),
            h('span', { class: 'nm', text: t.word }),
            h('span', { class: 'cnt', text: t.count + '명 겹침' }),
            h('span', { class: 'gain', text: '+' + fmt(t.score) + '점' })
          ]);
        })) : h('p', { class: 'muted', text: '이번 라운드에는 유효한 단어가 없었어요.' })
      ]),
      top5Card(),
      nextControls()
    ];
  }

  // ---------- 종목 B 흔들기 대결 ----------
  function hostIntro() {
    var j = state.intro.jump;
    return [
      topbar(),
      h('div', { class: 'card center' }, [
        h('div', { class: 'jump-emoji', text: '🫨' }),
        h('h2', { class: 'title-big', text: '다음 종목: 흔들기 대결' }),
        h('ul', { class: 'rules', style: { 'text-align': 'left' } }, [
          h('li', { text: '참가자가 [시작]을 누르면 ' + (j.duration_ms / 1000) + '초 동안 폰을 힘껏 흔들어요.' }),
          h('li', { text: '폰이 가속도 센서로 흔든 횟수를 자동으로 세요. (폰 없이는 못 해요!)' }),
          h('li', { text: '점수 = 횟수 × ' + fmt(j.points_per_jump) + '점 · 최다 기록에는 +' + fmt(j.first_place_bonus) + '점 보너스!' }),
          h('li', { text: '폰을 꼭 잡고 팔로 크게 흔들어요. 주변 사람·물건과 부딪히지 않게 자리를 잡아요.' })
        ]),
        h('p', { class: 'warn-box', style: { 'text-align': 'left' }, text: '⚠️ 폰을 놓치지 않게 꼭 잡아 주세요! 좁으면 주변 물건을 먼저 치워 주세요.' })
      ]),
      h('div', { class: 'card', style: { display: 'flex', 'flex-direction': 'column', gap: '10px' } }, [
        h('button', { class: 'btn btn-yellow btn-huge', id: 'jumpBeginBtn', text: '흔들기 대결 시작 ▶', onclick: function () { act('host:next'); } }),
        h('div', { class: 'row' }, [
          h('button', { class: 'btn btn-ghost', text: '건너기 ⏭', onclick: function () { act('host:skip'); } }),
          h('button', { class: 'btn btn-ghost', text: '끝내기 🏁', onclick: confirmEnd })
        ])
      ])
    ];
  }

  function hostJumpQuestion() {
    var s = state, p = s.progress;
    return [
      topbar(),
      h('div', { class: 'card center' }, [
        h('div', { class: 'jump-emoji', text: '🫨' }),
        h('h2', { class: 'title-big', text: '흔들기 대결 진행 중!' }),
        h('p', { class: 'muted', text: '참가자마다 [시작]을 누른 뒤 ' + (s.jump.duration_ms / 1000) + '초 동안 폰을 흔들어요' })
      ]),
      timerCard('timeNumV', 'timeNum'),
      h('div', { class: 'card' }, [
        h('div', { class: 'jump-progress', id: 'jumpProgress' }, [
          h('span', { class: 'chip', text: '🫨 시작 ' + p.started + '명' }),
          h('span', { class: 'chip chip-green', text: '✅ 완료 ' + p.finished + '명' }),
          h('span', { class: 'chip chip-red', text: '📵 센서 불가 ' + p.failed + '명' }),
          h('span', { class: 'chip chip-dark', text: '전체 ' + p.total + '명' })
        ]),
        h('p', { class: 'muted center', style: { 'margin-top': '10px' }, text: '모두 끝내면 자동으로 결과가 공개돼요. 위 시간이 지나도 자동 공개!' })
      ]),
      h('div', { class: 'card', style: { display: 'flex', 'flex-direction': 'column', gap: '10px' } }, [
        h('button', { class: 'btn btn-yellow btn-huge', id: 'jumpEndBtn', text: '대결 종료 · 결과 보기 👀', onclick: function () { act('host:reveal'); } }),
        h('div', { class: 'row' }, [
          h('button', { class: 'btn btn-ghost', text: '건너기 ⏭', onclick: function () { act('host:skip'); } }),
          h('button', { class: 'btn btn-ghost', text: '끝내기 🏁', onclick: confirmEnd })
        ])
      ])
    ];
  }

  function hostJumpReveal() {
    var s = state, r = s.reveal;
    var winners = (r.bonus_winners || []).join(', ');
    return [
      topbar(),
      h('div', { class: 'card center' }, [
        h('div', { class: 'jump-emoji', text: '🏆' }),
        h('h2', { class: 'title-big', text: '최다 기록 ' + r.max_count + '회!' }),
        winners ? h('p', null, h('span', { class: 'chip chip-yellow', text: '👑 1등 보너스 +' + fmt(r.bonus) + '점 · ' + winners })) : null,
        h('p', { class: 'muted', style: { 'margin-top': '8px' }, text: '흔들기 1회 = ' + fmt(r.points_per_jump) + '점 · 최다 기록 보너스 +' + fmt(r.bonus) + '점' }),
        h('div', { class: 'row wrap', style: { 'justify-content': 'center', 'margin-top': '8px' } }, [
          h('span', { class: 'chip chip-green', text: '완료 ' + r.finished_count + '명' }),
          h('span', { class: 'chip chip-dark', text: '미참여 ' + r.none_count + '명' }),
          h('span', { class: 'chip chip-red', text: '센서 불가 ' + r.failed_count + '명' })
        ]),
        r.capped_count ? h('p', { class: 'warn-box', style: { 'margin-top': '10px' }, text: '⚠️ 비정상적으로 큰 기록 ' + r.capped_count + '명은 초당 ' + s.jump.max_jumps_per_second + '회 상한(최대 ' + Math.floor(s.jump.duration_ms / 1000 * s.jump.max_jumps_per_second) + '회)으로 조정했어요.' }) : null
      ]),
      top5Card(),
      nextControls()
    ];
  }

  // ---------- 공용 조각 ----------
  function top5Card() {
    var r = state.reveal || {};
    var top = r.top || [];
    var game = r.game;
    return h('div', { class: 'card' }, [
      h('h2', { text: '🏆 이번 라운드 순위 TOP ' + Math.min(5, state.player_count) }),
      top.length ? h('div', { class: 'lb' }, top.map(function (t) {
        var kids = [h('span', { class: 'rk r' + t.rank, text: String(t.rank) }), h('span', { class: 'nm', text: t.nickname })];
        if (game === 'B' && t.count != null) kids.push(h('span', { class: 'cnt', text: t.count + '회' }));
        if (game === 'B' && t.bonus) kids.push(h('span', { class: 'cnt', text: '👑+' + fmt(t.bonus) }));
        kids.push(h('span', { class: 'sc', text: fmt(t.score) }));
        if (t.gain) kids.push(h('span', { class: 'gain', text: '+' + fmt(t.gain) }));
        return h('div', { class: 'lb-row' }, kids);
      })) : h('p', { class: 'muted', text: '아직 기록이 없어요.' })
    ]);
  }

  function nextControls() {
    var nh = state.next_hint || { kind: 'final' };
    var label;
    if (nh.kind === 'final') label = '최종 결과 보기 🏆';
    else if (nh.kind === 'intro') label = '다음: 🫨 흔들기 대결 →';
    else label = '다음 문제 →';
    return h('div', { class: 'card', style: { display: 'flex', 'flex-direction': 'column', gap: '10px' } }, [
      h('button', { class: 'btn btn-yellow btn-huge', id: 'nextBtn', text: label, onclick: function () { act('host:next'); } }),
      h('div', { class: 'row' }, [
        h('button', { class: 'btn btn-ghost', text: '건너기 ⏭', onclick: function () { act('host:skip'); } }),
        h('button', { class: 'btn btn-ghost', text: '끝내기 🏁', onclick: confirmEnd })
      ])
    ]);
  }

  function hostFinal() {
    var f = state.final;
    var played = f.games_played || [];
    var podium = f.podium || [];
    var byRank = {};
    podium.forEach(function (p) { byRank[p.rank] = p; });
    function spot(cls, medal, p) {
      return h('div', { class: 'spot ' + cls }, [
        h('div', { class: 'medal', text: medal }),
        h('div', { class: 'nm', text: p.nickname }),
        h('div', { class: 'sc', text: fmt(p.score) + '점' })
      ]);
    }
    function medal(r) { return r === 1 ? '🥇' : (r === 2 ? '🥈' : (r === 3 ? '🥉' : String(r))); }
    return [
      h('div', { class: 'center' }, [h('div', { class: 'logo-emoji', text: '🏆' }), h('h1', { class: 'title-big', text: '최종 결과' })]),
      h('div', { class: 'card center' }, [
        podium[0] ? h('div', null, [
          h('p', { class: 'muted', text: '우승자' }),
          h('div', { class: 'winner-name', text: '👑 ' + podium[0].nickname }),
          h('p', { class: 'muted', text: fmt(podium[0].score) + '점' + (played.indexOf('A') >= 0 ? ' · 🎯 ' + fmt(podium[0].scores.A) : '') + (played.indexOf('B') >= 0 ? ' · 🫨 ' + fmt(podium[0].scores.B) : '') })
        ]) : h('p', { class: 'muted', text: '참가자가 없어요.' }),
        h('div', { class: 'podium' }, [
          byRank[2] ? spot('p2', '🥈', byRank[2]) : null,
          byRank[1] ? spot('p1', '🥇', byRank[1]) : null,
          byRank[3] ? spot('p3', '🥉', byRank[3]) : null
        ])
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '📊 최종 순위 (두 종목 합산)' }),
        h('div', { class: 'scroll-box' }, h('table', { class: 'rank-table' }, [
          h('thead', null, h('tr', null, [
            h('th', { text: '순위' }),
            h('th', { class: 'nm', text: '닉네임' }),
            played.indexOf('A') >= 0 ? h('th', { text: '🎯 초성' }) : null,
            played.indexOf('B') >= 0 ? h('th', { text: '🫨 흔들기' }) : null,
            h('th', { text: '합계' })
          ])),
          h('tbody', null, f.ranking.map(function (p) {
            return h('tr', { class: p.rank <= 3 ? 'me' : '' }, [
              h('td', { text: medal(p.rank) }),
              h('td', { class: 'nm', text: p.nickname }),
              played.indexOf('A') >= 0 ? h('td', { text: fmt(p.scores.A) }) : null,
              played.indexOf('B') >= 0 ? h('td', { text: fmt(p.scores.B) + (p.hits && p.hits.B ? ' (' + p.hits.B + '회)' : '') }) : null,
              h('td', { text: fmt(p.score) })
            ]);
          }))
        ]))
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '🎁 경품 룰렛 추첨' }),
        h('p', { class: 'muted', text: '순위와 별개로 경품을 추첨해요. 경품명을 적고 [돌리기! 🎰]를 누르면 3~4초 동안 룰렛이 돌아요.' }),
        h('button', { class: 'btn btn-pink btn-huge', id: 'rouletteOpenBtn', text: '🎁 경품 룰렛 열기', onclick: rouletteOpenAction })
      ]),
      (state.roulette_history && state.roulette_history.length) ? rouletteHistoryCard(state.roulette_history) : null,
      h('div', { class: 'card' }, [
        h('button', { class: 'btn btn-yellow btn-huge', id: 'restartBtn', text: '새 게임 (같은 멤버로 로비로)', onclick: function () { act('host:restart'); } }),
        h('p', { class: 'muted center', text: '점수만 초기화하고 같은 참가자로 다시 시작해요.' })
      ])
    ];
  }

  // ---------- 경품 룰렛 (럭키드로우) ----------
  var ROULETTE_COLORS = ['#ff6b6b', '#ffd43b', '#4ade80', '#3b82f6', '#f472b6', '#a78bfa', '#fb923c', '#2dd4bf'];
  var ROULETTE_DARK_TEXT = { '#ffd43b': true, '#4ade80': true, '#2dd4bf': true };

  function rouletteOpenAction() { act('host:roulette_open'); }

  function hostRouletteView() {
    var r = state.roulette;
    var hist = state.roulette_history || [];
    if (r.status === 'open') return hostRouletteSetup(r, hist);
    if (r.status === 'spinning') return hostRouletteSpinning(r);
    return hostRouletteResult(r, hist);
  }

  function hostRouletteSetup(r, hist) {
    if (rPrizeDraft === null) rPrizeDraft = r.prize || '';
    if (rExcludeDraft === null) rExcludeDraft = r.exclude_winners !== false;
    var parts = r.participants || [];
    var wonCount = parts.filter(function (p) { return p.won; }).length;
    var exclude = rExcludeDraft !== false;
    var eligibleCount = exclude ? parts.length - wonCount : parts.length;
    var noPlayers = parts.length === 0;
    var noneLeft = parts.length > 0 && eligibleCount === 0;
    return [
      h('div', { class: 'center' }, [
        h('div', { class: 'logo-emoji', text: '🎁' }),
        h('h1', { class: 'title-big', text: '경품 룰렛 추첨' }),
        h('p', { class: 'muted-light', text: '럭키드로우 · 게임 진행과 상관없이 언제든 열 수 있어요' })
      ]),
      h('div', { class: 'card' }, [
        h('h2', { text: '경품 이름 적기 (선택)' }),
        h('input', {
          type: 'text', id: 'roulettePrize', maxlength: '40',
          placeholder: '예: 스타벅스 기프티콘 (비우면 ‘행운의 주인공’)', value: rPrizeDraft || '',
          autocomplete: 'off', enterkeyhint: 'go',
          oninput: function (e) { rPrizeDraft = e.target.value; },
          onkeydown: function (e) { if (e.key === 'Enter') { e.preventDefault(); spinRoulette(); } }
        }),
        h('div', { class: 'setting-row', style: { 'margin-top': '10px' } }, [
          h('label', { class: 'chk' }, [
            h('input', { type: 'checkbox', id: 'rouletteExclude', checked: exclude, onchange: function (e) { rExcludeDraft = e.target.checked; render(); } }),
            '이미 뽑힌 사람 제외'
          ])
        ]),
        h('p', { class: 'muted', id: 'roulettePoolInfo', text: '참가자 ' + parts.length + '명 · 뽑을 후보 ' + eligibleCount + '명' + (wonCount ? ' (이미 당첨 ' + wonCount + '명)' : '') }),
        parts.length ? h('div', { class: 'pill-list', id: 'rouletteCandidates', style: { 'margin-top': '8px' } }, parts.map(function (p) {
          return h('span', { class: 'pill' + (p.won ? ' won' : '') + (p.connected ? '' : ' off'), text: p.nickname + (p.won ? ' 🎁' : '') });
        })) : null
      ]),
      noneLeft ? h('p', { class: 'warn-box', text: '모두 이미 상품을 받았어요! ‘이미 뽑힌 사람 제외’를 끄면 다시 뽑을 수 있어요.' }) : null,
      noPlayers ? h('p', { class: 'warn-box', text: '참가자가 아직 없어요. 한 명 이상 입장하면 뽑을 수 있어요.' }) : null,
      h('button', { class: 'btn btn-pink btn-huge', id: 'rouletteSpinBtn', disabled: noPlayers || noneLeft, onclick: spinRoulette, text: '돌리기! 🎰' }),
      hist.length ? rouletteHistoryCard(hist) : null,
      h('button', { class: 'btn btn-ghost', id: 'rouletteCloseBtn', text: '↩ 게임으로 돌아가기', onclick: function () { act('host:roulette_close'); } })
    ];
  }

  function spinRoulette() {
    if (!state || !state.roulette) return;
    act('host:roulette_spin', { prize: (rPrizeDraft || '').trim(), exclude_winners: rExcludeDraft !== false });
  }

  function hostRouletteSpinning(r) {
    return [
      h('div', { class: 'center' }, [
        h('div', { class: 'logo-emoji', text: '🎁' }),
        h('h1', { class: 'title-big', text: '경품 룰렛' })
      ]),
      h('div', { class: 'card center roulette-card' }, [
        h('div', { class: 'row wrap', style: { 'justify-content': 'center' } }, [
          h('span', { class: 'chip chip-yellow', text: '🎁 ' + r.prize }),
          h('span', { class: 'chip chip-dark', text: '후보 ' + ((r.pool || []).length) + '명' })
        ]),
        h('div', { class: 'roulette-wrap' }, h('canvas', { id: 'rouletteCanvas', class: 'roulette-canvas' })),
        h('div', { class: 'roulette-wait', id: 'rouletteWaiting', text: '두근두근 추첨 중...' }),
        h('p', { class: 'muted', text: '룰렛이 빙글빙글 돌고 있어요! 곧 당첨자가 나와요 🎉' })
      ])
    ];
  }

  function hostRouletteResult(r, hist) {
    var w = r.winner || {};
    return [
      h('div', { class: 'center' }, [
        h('div', { class: 'logo-emoji', text: '🎉' }),
        h('h1', { class: 'title-big', text: '당첨 발표!' })
      ]),
      h('div', { class: 'card center roulette-result' }, [
        h('div', { class: 'roulette-wrap' }, h('canvas', { id: 'rouletteCanvas', class: 'roulette-canvas' })),
        h('div', { class: 'roulette-winner-name', id: 'rouletteWinner', text: '🎉 ' + w.nickname + '님 당첨!' }),
        h('p', { class: 'roulette-prize', id: 'roulettePrizeName', text: '🎁 ' + w.prize }),
        h('p', { class: 'hint', text: '축하해요! 👏' })
      ]),
      h('div', { class: 'card', style: { display: 'flex', 'flex-direction': 'column', gap: '10px' } }, [
        h('button', { class: 'btn btn-pink btn-huge', id: 'rouletteAgainBtn', text: '🎰 한 번 더 돌리기',
          onclick: function () { act('host:roulette_spin', { prize: r.prize, exclude_winners: r.exclude_winners }); } }),
        h('div', { class: 'row' }, [
          h('button', { class: 'btn btn-ghost', id: 'rouletteSetupBtn', text: '⚙️ 경품 바꾸기',
            onclick: function () { rPrizeDraft = null; rExcludeDraft = null; act('host:roulette_open'); } }),
          h('button', { class: 'btn btn-ghost', id: 'rouletteCloseBtn', text: '↩ 게임으로 돌아가기',
            onclick: function () { act('host:roulette_close'); } })
        ])
      ]),
      rouletteHistoryCard(hist)
    ];
  }

  function rouletteHistoryCard(hist) {
    return h('div', { class: 'card' }, [
      h('h2', { text: '🏅 당첨 이력 (' + hist.length + '명)' }),
      h('div', { class: 'roulette-history', id: 'rouletteHistory' }, hist.slice().reverse().map(function (x) {
        return h('div', { class: 'roulette-history-row' }, [
          h('span', { class: 'rk', text: String(x.order) }),
          h('span', { class: 'nm', text: x.nickname }),
          h('span', { class: 'prize', text: '🎁 ' + x.prize })
        ]);
      }))
    ]);
  }

  function cancelRouletteAnim() {
    if (rouletteAnim != null) {
      try { cancelAnimationFrame(rouletteAnim); } catch (e) {}
      rouletteAnim = null;
    }
  }

  function rouletteFinalAngle(seg, idx, turns) {
    return Math.PI * 2 * turns - (idx + 0.5) * seg;
  }

  function drawRoulette(canvas, names, angle, highlightIdx) {
    if (!canvas || !canvas.getContext) return;
    var rect = canvas.getBoundingClientRect();
    var size = Math.max(160, Math.round(rect.width || 300));
    var dpr = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(size * dpr)) {
      canvas.width = Math.round(size * dpr);
      canvas.height = Math.round(size * dpr);
    }
    var ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size, size);
    var cx = size / 2, cy = size / 2, R = size / 2 - 10;
    var n = names.length;
    if (!n) return;
    var seg = Math.PI * 2 / n;
    var start0 = -Math.PI / 2 + angle;
    for (var i = 0; i < n; i++) {
      var a0 = start0 + i * seg, a1 = a0 + seg;
      var color = ROULETTE_COLORS[i % ROULETTE_COLORS.length];
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.arc(cx, cy, R, a0, a1);
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = 'rgba(255,255,255,0.75)';
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(a0) * R, cy + Math.sin(a0) * R); ctx.stroke();
      if (highlightIdx === i) {
        ctx.save();
        ctx.lineWidth = 6;
        ctx.strokeStyle = '#ffffff';
        ctx.stroke();
        ctx.restore();
      }
      var fs = n <= 10 ? 18 : (n <= 18 ? 15 : (n <= 30 ? 12 : 10));
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(a0 + seg / 2);
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      ctx.font = '900 ' + fs + 'px -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif';
      ctx.fillStyle = ROULETTE_DARK_TEXT[color] ? '#2b1a00' : '#ffffff';
      ctx.fillText(names[i], R - 16, 0, Math.max(24, R * 0.68));
      ctx.restore();
    }
    ctx.lineWidth = 8;
    ctx.strokeStyle = '#ffd43b';
    ctx.beginPath(); ctx.arc(cx, cy, R + 2, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.arc(cx, cy, Math.max(20, R * 0.14), 0, Math.PI * 2);
    ctx.fillStyle = '#1e1b4b'; ctx.fill();
    ctx.lineWidth = 3; ctx.strokeStyle = '#ffd43b'; ctx.stroke();
    ctx.fillStyle = '#ffffff';
    ctx.font = '900 ' + Math.round(Math.max(16, R * 0.13)) + 'px sans-serif';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText('🎁', cx, cy + 1);
    ctx.beginPath();
    ctx.moveTo(cx - 13, 2); ctx.lineTo(cx + 13, 2); ctx.lineTo(cx, 30); ctx.closePath();
    ctx.fillStyle = '#ef4444'; ctx.fill();
    ctx.lineWidth = 3; ctx.strokeStyle = '#ffffff'; ctx.stroke();
  }

  function afterRouletteRender() {
    var r = state && state.roulette;
    if (!r) return;
    var canvas = document.getElementById('rouletteCanvas');
    if (!canvas) return;
    var names = r.pool || [];
    if (!names.length) return;
    var idx = (typeof r.target_index === 'number') ? r.target_index : -1;
    var seg = Math.PI * 2 / names.length;
    var finalAngle = idx >= 0 ? rouletteFinalAngle(seg, idx, 7) : Math.PI * 2 * 3;
    if (r.status === 'spinning') {
      var startAt = r.started_at || (Date.now() + offset);
      var duration = Math.max(1, (r.deadline || (startAt + (r.duration_ms || 3800))) - startAt);
      function frame() {
        if (!state || !state.roulette || state.roulette.status !== 'spinning') { rouletteAnim = null; return; }
        var c = document.getElementById('rouletteCanvas');
        if (!c) { rouletteAnim = null; return; }
        var now = Date.now() + offset;
        var p = Math.max(0, Math.min(1, (now - startAt) / duration));
        var ease = 1 - Math.pow(1 - p, 3);
        if (p < 1) {
          drawRoulette(c, names, finalAngle * ease, -1);
          rouletteAnim = requestAnimationFrame(frame);
        } else {
          drawRoulette(c, names, finalAngle, idx);
          rouletteAnim = null;
        }
      }
      cancelRouletteAnim();
      rouletteAnim = requestAnimationFrame(frame);
    } else if (r.status === 'result') {
      drawRoulette(canvas, names, finalAngle, idx);
    }
  }

  // ------------------------------------------------------------ 타이머 갱신 (50ms)
  function tick() {
    var s = state;
    if (!s || s.phase !== 'question') return;
    var num = document.getElementById('timeNumV');
    var fill = document.getElementById('timeFill');
    var bar = document.getElementById('timeBar');
    var wrap = document.getElementById('timeNum');
    if (!num) return;
    var rem = Math.max(0, s.deadline - (Date.now() + offset));
    num.textContent = String(Math.ceil(rem / 1000));
    var ratio = s.duration_ms > 0 ? Math.max(0, Math.min(1, rem / s.duration_ms)) : 0;
    if (fill) fill.style.width = (ratio * 100) + '%';
    var urgent = rem <= 5000;
    if (bar) bar.classList.toggle('urgent', urgent);
    if (wrap) wrap.classList.toggle('urgent', urgent);
  }
  setInterval(tick, 50);

  // ------------------------------------------------------------ 시작
  if (MISSING) {
    render();
  } else if (!CODE) {
    render();
    fetch('/api/rooms', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok || !res.body || !res.body.ok) throw new Error((res.body && res.body.error) || '방을 만들 수 없어요.');
        var d = res.body;
        try { localStorage.setItem('pq_host_' + d.code, d.host_token); } catch (e) {}
        location.replace(d.host_path + '#h=' + encodeURIComponent(d.host_token));
      })
      .catch(function (e) {
        clear(app);
        PQ.append(app, h('div', { class: 'card center' }, [
          h('h2', { class: 'title-big', text: '방을 만들 수 없어요' }),
          h('p', { class: 'err-box', text: e.message || '잠시 후 다시 시도해 주세요.' }),
          h('button', { class: 'btn btn-yellow', text: '다시 시도', onclick: function () { location.reload(); } }),
          h('button', { class: 'btn btn-ghost', text: '처음 화면으로', onclick: function () { location.href = '/'; } })
        ]));
      });
  } else {
    TOKEN = readToken();
    render();
    connect();
  }
})();
