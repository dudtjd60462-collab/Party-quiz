/* 랜딩 페이지: 방 만들기(호스트) / 방 코드로 입장(참가자) */
(function () {
  'use strict';
  var createBtn = document.getElementById('createBtn');
  var joinBtn = document.getElementById('joinBtn');
  var codeInput = document.getElementById('codeInput');
  var errBox = document.getElementById('landingErr');
  var busy = false;

  function showErr(msg) {
    errBox.textContent = msg;
    errBox.classList.remove('hidden');
  }

  createBtn.addEventListener('click', function () {
    if (busy) return;
    busy = true;
    createBtn.disabled = true;
    createBtn.textContent = '방 만드는 중…';
    fetch('/api/rooms', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok || !res.body || !res.body.ok) throw new Error((res.body && res.body.error) || '방을 만들 수 없어요.');
        var d = res.body;
        try { localStorage.setItem('pq_host_' + d.code, d.host_token); } catch (e) {}
        // 호스트 토큰은 URL 프래그먼트(#)로만 넘긴다 — 서버로 전송되지 않음
        location.href = d.host_path + '#h=' + encodeURIComponent(d.host_token);
      })
      .catch(function (e) {
        busy = false;
        createBtn.disabled = false;
        createBtn.textContent = '방 만들기';
        showErr(e.message || '방을 만들 수 없어요. 잠시 후 다시 시도해 주세요.');
      });
  });

  function go() {
    var code = (codeInput.value || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
    if (code.length !== 6) {
      showErr('6자리 방 코드를 넣어 주세요. (예: ABC234)');
      return;
    }
    location.href = '/play/' + code;
  }

  joinBtn.addEventListener('click', go);
  codeInput.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { e.preventDefault(); go(); }
  });
  codeInput.addEventListener('input', function () {
    var v = codeInput.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 6);
    if (v !== codeInput.value) codeInput.value = v;
  });
})();
