/* 합성 가속도 파형 생성기 (흔들기 카운터 테스트·스크린샷 시뮬레이션용)
 *
 * 흔들기 한 번의 파형 (중력 포함 크기 |a|, 정지 시 ≈ 9.81):
 *   0~waveMs     피크: |a| 가 기준(g)에서 amp 만큼 벗어났다가 제자리로 돌아온다: g + amp·sin(π p / waveMs)
 *   backswing    true 면 뒤이어 반대 방향(아래로)으로 내려갔다 오는 반주기가 한 번 더 붙는다 (왕복 흔들기)
 *   linear 모드  중력이 빠진 acceleration: 기준 0 에서 같은 모양(정지 시 0)
 */
(function (root) {
  'use strict';

  function lcg(seed) {
    var s = seed >>> 0;
    return function () {
      s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
      return s / 4294967296 - 0.5;      // -0.5 .. 0.5
    };
  }

  function shakeTimes(count, startMs, periodMs, jitterMs, seed) {
    var r = lcg(seed || 7);
    var t = startMs, list = [];
    for (var i = 0; i < count; i++) {
      list.push(Math.round(t));
      t += periodMs + (r() * 2) * (jitterMs || 0);
    }
    return list;
  }

  // opts: {durationMs, hz, gravity, shakes, amp, waveMs, backswing, noise, seed, linear}
  function synth(opts) {
    opts = opts || {};
    var durationMs = opts.durationMs != null ? opts.durationMs : 15000;
    var hz = opts.hz || 60;
    var g = opts.gravity != null ? opts.gravity : 9.81;
    var shakes = opts.shakes || [];
    var amp = opts.amp != null ? opts.amp : 15;
    var waveMs = opts.waveMs != null ? opts.waveMs : 100;
    var backswing = !!opts.backswing;
    var noise = opts.noise != null ? opts.noise : 0.5;
    var linear = !!opts.linear;
    var rnd = lcg(opts.seed != null ? opts.seed : 12345);
    var out = [];
    var step = 1000 / hz;
    var cycleMs = backswing ? waveMs * 2 : waveMs;
    for (var t = 0; t <= durationMs; t += step) {
      var base = linear ? 0 : g;
      var mag = base + rnd() * 2 * noise;
      for (var i = 0; i < shakes.length; i++) {
        var p = t - shakes[i];
        if (p < 0 || p > cycleMs) continue;
        if (p < waveMs) {
          // 위로 솟는 피크
          mag += amp * Math.sin(Math.PI * p / waveMs);
        } else {
          // 반대 방향(아래) 반주기 — 중력 포함 모드는 0 아래로는 내려가지 않는다
          var dip = amp * Math.sin(Math.PI * (p - waveMs) / waveMs);
          mag = linear ? mag - dip : Math.max(0, mag - dip);
        }
      }
      out.push({ t: Math.round(t * 100) / 100, mag: Math.max(0, mag) });
    }
    return out;
  }

  root.MotionSim = { synth: synth, shakeTimes: shakeTimes, jumpTimes: shakeTimes };
})(typeof window !== 'undefined' ? window : globalThis);
