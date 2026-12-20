/* 합성 가속도 파형 생성기 (점프 카운터 테스트·스크린샷 시뮬레이션용)
 *
 * 한 번의 점프 파형 (중력 포함 크기 |a|, 정지 시 ≈ 9.81):
 *   0~90ms    발구름: +push * sin
 *   90~300ms  비행(저중력): |a| 가 airMin 근처로 떨어짐
 *   300~365ms 착지: +land * sin (큰 피크)
 *   365~560ms 바운스 진동: ring * exp(-q/90) * sin(2π q / 55)  ← 중복 카운트 유혹 구간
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

  function jumpTimes(count, startMs, periodMs, jitterMs, seed) {
    var r = lcg(seed || 7);
    var t = startMs, list = [];
    for (var i = 0; i < count; i++) {
      list.push(Math.round(t));
      t += periodMs + (r() * 2) * (jitterMs || 0);
    }
    return list;
  }

  // opts: {durationMs, hz, gravity, jumpStarts, push, land, airMin, ring, noise, seed, linear}
  function synth(opts) {
    opts = opts || {};
    var durationMs = opts.durationMs != null ? opts.durationMs : 15000;
    var hz = opts.hz || 60;
    var g = opts.gravity != null ? opts.gravity : 9.81;
    var jumps = opts.jumpStarts || [];
    var push = opts.push != null ? opts.push : 11;
    var land = opts.land != null ? opts.land : 16;
    var airMin = opts.airMin != null ? opts.airMin : 2.6;
    var ring = opts.ring != null ? opts.ring : 4.5;
    var noise = opts.noise != null ? opts.noise : 0.5;
    var linear = !!opts.linear;
    var rnd = lcg(opts.seed != null ? opts.seed : 12345);
    var out = [];
    var step = 1000 / hz;
    for (var t = 0; t <= durationMs; t += step) {
      var base = linear ? 0 : g;
      var mag = base + rnd() * 2 * noise;
      for (var i = 0; i < jumps.length; i++) {
        var p = t - jumps[i];
        if (p < 0 || p > 560) continue;
        if (linear) {
          // 중력이 빠진 가속도: 정지 시 0, 발구름·착지에서만 큰 값
          if (p < 90) mag += push * Math.sin(Math.PI * p / 90);
          else if (p < 300) mag = Math.abs(mag) * 0.3;
          else if (p < 350) mag += (land + 4) * Math.sin(Math.PI * (p - 300) / 50);
          else { var q0 = p - 350; mag += ring * 0.4 * Math.exp(-q0 / 90) * Math.sin(2 * Math.PI * q0 / 55); }
          continue;
        }
        if (p < 90) {
          mag += push * Math.sin(Math.PI * p / 90);
        } else if (p < 300) {
          var k = (p - 90) / 210;
          mag = airMin + (g - airMin) * Math.max(0, (k - 0.92) / 0.08) + rnd() * 2 * noise;
        } else if (p < 350) {
          mag += land * Math.sin(Math.PI * (p - 300) / 50);
        } else {
          var q = p - 350;
          mag += ring * Math.exp(-q / 90) * Math.sin(2 * Math.PI * q / 55);
        }
      }
      var m = Math.max(0, mag);
      out.push({ t: Math.round(t * 100) / 100, mag: m });
    }
    return out;
  }

  root.MotionSim = { synth: synth, jumpTimes: jumpTimes };
})(typeof window !== 'undefined' ? window : globalThis);
