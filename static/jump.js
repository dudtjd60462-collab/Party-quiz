/* 흔들기 횟수 카운터 (종목 B — 15초 폰 흔들기 대결)
 *
 * 기기의 devicemotion 이벤트에서 가속도 크기 |a| 를 뽑아 "폰을 흔든 횟수"를 센다.
 *  - 대부분의 폰은 accelerationIncludingGravity(중력 포함, 정지 시 크기 ≈ 9.81 m/s²)를 준다.
 *    정지 상태에서는 |a| ≈ g 이고, 폰을 흔들면 |a| 가 g 에서 크게 벗어났다가(위로 솟거나 아래로 꺼짐)
 *    다시 g 근처로 돌아온다.
 *  - 그래서 "기준에서 벗어난 정도 |mag - g|" 가 임계값(≈0.6g, 5.5~6.5 m/s²)을 넘으면 1회로 센다.
 *    피크를 세면 상태는 recover 가 되고, 편차가 잦아들거나(returnDev 미만) 쿨다운(120ms)이 지나면
 *    다음 흔들기를 받을 준비(idle)를 한다. → 아주 빠른 흔들기도 쿨다운 간격으로 빠짐없이 세고,
 *    같은 피크가 길게 이어져도 중복으로 세지 않는다.
 *  - 시작 전(카운트다운)에 모은 |a| 의 중앙값으로 기준 중력을 보정한다.
 *    15샘플 이상 모였을 때만 적용하고, 기준 중력은 8.8~10.8 범위로 제한해
 *    시작 직전에 폰을 움직여도 기준이 망가지지 않는다.
 *  - 중력이 빠진 acceleration 만 주는 기기는 기준 0(편차 = |a|)으로 같은 규칙을 적용한다:
 *    피크 |a| ≥ 6.0, 복귀 |a| < 2.5, 쿨다운 120ms.
 *  - 가만히 있거나 살살 움직이는 정도(편차 < 임계값)는 세지 않는다.
 */
(function (root) {
  'use strict';

  function magnitudeFromEvent(e) {
    if (!e) return null;
    var a = e.accelerationIncludingGravity || null;
    var mode = 'gravity';
    if (!a || (a.x == null && a.y == null && a.z == null)) {
      a = e.acceleration || null;
      mode = 'linear';
    }
    if (!a) return null;
    var x = Number(a.x != null ? a.x : 0);
    var y = Number(a.y != null ? a.y : 0);
    var z = Number(a.z != null ? a.z : 0);
    if (!isFinite(x) || !isFinite(y) || !isFinite(z)) return null;
    return { mag: Math.sqrt(x * x + y * y + z * z), mode: mode };
  }

  function JumpCounter(opts) {
    opts = opts || {};
    this.gravity = 9.81;
    this.mode = 'gravity';
    this.calibration = [];
    this.calibrated = false;
    this.maxCalibration = 60;
    this.calibrateSamples = opts.calibrateSamples != null ? opts.calibrateSamples : 15;
    this.minIntervalMs = opts.minIntervalMs != null ? opts.minIntervalMs : 120;
    this.reset();
    this.setThresholds();
  }

  JumpCounter.prototype.reset = function () {
    this.count = 0;
    this.samples = 0;
    this.nonZeroSamples = 0;
    this.state = 'idle';
    this.lastCountT = -1e9;
    this.lastT = null;
    this.running = false;
  };

  JumpCounter.prototype.setThresholds = function () {
    if (this.mode === 'gravity') {
      var b = this.gravity;
      // 흔들기 피크로 인정할 편차: ≈0.6g (5.5~6.5 m/s²)
      //  - 가만히 들고 있거나 살살 움직이는 정도(편차 < 5)는 걸러지고, 팔·손목으로 확실히 흔들면 매번 넘는다
      this.shakeThreshold = Math.max(5.5, Math.min(6.5, b * 0.60));
      this.returnDev = 2.8;          // 피크가 이 아래로 잦아들면 다음 흔들기를 받을 준비
    } else {
      this.shakeThreshold = 6.0;     // acceleration(중력 없음) 피크
      this.returnDev = 2.5;          // 정지(≈0)로 돌아온 것으로 보는 기준
    }
  };

  // 시작 전(카운트다운)에 모은 |a| 의 중앙값으로 기준 중력을 보정한다.
  //  - 15샘플 이상 모여야 적용한다(움직이며 시작한 1~2샘플에 기준이 끌리지 않게).
  //  - 최대 60샘플까지 중앙값을 다시 계산하고, 기준 중력은 8.8~10.8 범위로 제한한다.
  JumpCounter.prototype.calibrate = function (mag) {
    if (mag == null) return;
    if (this.calibration.length < this.maxCalibration) this.calibration.push(mag);
    if (this.calibration.length < this.calibrateSamples) return;
    var arr = this.calibration.slice().sort(function (a, b) { return a - b; });
    var med = arr[Math.floor(arr.length / 2)];
    this.mode = med > 4 ? 'gravity' : 'linear';
    if (this.mode === 'gravity') this.gravity = Math.max(8.8, Math.min(10.8, med));
    this.calibrated = true;
    this.setThresholds();
  };

  JumpCounter.prototype.start = function (t) {
    this.running = true;
    this.count = 0;
    this.state = 'idle';
    this.lastCountT = -1e9;
    this.lastT = t != null ? t : null;
    if (!this.calibrated) this.setThresholds();
  };

  JumpCounter.prototype.stop = function () {
    this.running = false;
  };

  // mag: 가속도 크기(m/s²), t: 시각(ms)
  JumpCounter.prototype.push = function (mag, t) {
    if (mag == null) return;
    this.samples += 1;
    if (mag > 0.5) this.nonZeroSamples += 1;
    if (!this.calibrated) this.calibrate(mag);
    if (!this.running) return;
    if (this.lastT != null && t < this.lastT) t = this.lastT;
    this.lastT = t;

    // 기준(중력 모드: 보정한 g, linear 모드: 0)에서 벗어난 정도
    var base = this.mode === 'gravity' ? this.gravity : 0;
    var dev = Math.abs(mag - base);
    var sinceCount = t - this.lastCountT;

    if (this.state === 'recover') {
      // 쿨다운이 지났는데도 아직 크게 벗어나 있으면 이어지는 흔들기로 보고 한 번 더 센다
      if (sinceCount >= this.minIntervalMs && dev >= this.shakeThreshold) {
        this.count += 1;
        this.lastCountT = t;
        return;
      }
      // 피크가 잦아들었거나(복귀) 쿨다운이 지나면 다음 피크를 받을 준비
      if (dev < this.returnDev || sinceCount >= this.minIntervalMs) this.state = 'idle';
      return;
    }

    // idle: 편차가 임계값을 넘고 쿨다운이 지났으면 1회
    if (dev >= this.shakeThreshold && sinceCount >= this.minIntervalMs) {
      this.count += 1;
      this.lastCountT = t;
      this.state = 'recover';
    }
  };

  JumpCounter.magnitudeFromEvent = magnitudeFromEvent;
  root.JumpCounter = JumpCounter;
  if (typeof module !== 'undefined' && module.exports) module.exports = JumpCounter;
})(typeof window !== 'undefined' ? window : globalThis);
