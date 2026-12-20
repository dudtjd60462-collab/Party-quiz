/* 점프 횟수 카운터 (종목 B — 점프 대결)
 *
 * 기기의 devicemotion 이벤트에서 가속도 크기 |a| 를 뽑아 점프를 센다.
 *  - 대부분의 폰은 accelerationIncludingGravity(중력 포함, 정지 시 크기 ≈ 9.81 m/s²)를 준다.
 *  - 점프 한 번의 파형:  [발구름 피크] → [비행: |a| 가 낮아짐(저중력)] → [착지: |a| 가 크게 튐] → [바운스 진동]
 *  - 그래서 "비행(저중력) 구간"이 먼저 확인되고, 그 뒤 "착지 충격"이 오면 1회로 센다.
 *    비행 구간 없이 생기는 피크(손 흔들기 등)는 세지 않고, 착지 뒤 바운스 피크는 회복(recover) 상태에서 무시한다.
 *  - 중력이 빠진 acceleration 만 주는 기기는 대체 경로(피크 + 정숙 구간)로 센다.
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
    this.minIntervalMs = opts.minIntervalMs != null ? opts.minIntervalMs : 230;
    this.airTimeoutMs = opts.airTimeoutMs != null ? opts.airTimeoutMs : 750;
    this.recoverTimeoutMs = opts.recoverTimeoutMs != null ? opts.recoverTimeoutMs : 650;
    this.quietSamplesNeeded = opts.quietSamplesNeeded != null ? opts.quietSamplesNeeded : 2;
    this.reset();
    this.setThresholds();
  }

  JumpCounter.prototype.reset = function () {
    this.count = 0;
    this.samples = 0;
    this.nonZeroSamples = 0;
    this.state = 'idle';
    this.airStart = -1;
    this.airSamples = 0;
    this.softRise = 0;
    this.lastCountT = -1e9;
    this.lastT = null;
    this.quiet = 0;
    this.running = false;
  };

  JumpCounter.prototype.setThresholds = function () {
    if (this.mode === 'gravity') {
      var b = this.gravity;
      this.low = Math.max(2.5, Math.min(5.2, b * 0.45));     // 비행 구간(저중력) 진입: ≈4.4
      this.impact = Math.max(b + 4.2, b * 1.40);               // 착지 충격: ≈13.7
      this.recover = Math.max(b + 1.8, b * 1.18);              // 가라앉으면 회복 완료: ≈11.6
    } else {
      this.low = 0.7;
      this.impact = 6.5;
      this.recover = 2.2;
    }
  };

  // 시작 전(카운트다운)에 멈춰 있는 폰의 |a| 로 기준 중력을 보정한다.
  JumpCounter.prototype.calibrate = function (mag) {
    if (mag == null) return;
    if (this.calibration.length < 60) this.calibration.push(mag);
    if (this.calibration.length >= 5) {
      var arr = this.calibration.slice().sort(function (a, b) { return a - b; });
      var med = arr[Math.floor(arr.length / 2)];
      this.mode = med > 4 ? 'gravity' : 'linear';
      if (this.mode === 'gravity') this.gravity = Math.max(7.5, Math.min(12.5, med));
      this.calibrated = true;
      this.setThresholds();
    }
  };

  JumpCounter.prototype.start = function (t) {
    this.running = true;
    this.count = 0;
    this.state = this.mode === 'linear' ? 'idle' : 'idle';
    this.airStart = -1;
    this.airSamples = 0;
    this.softRise = 0;
    this.lastCountT = -1e9;
    this.quiet = 0;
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
    if (this.mode === 'linear') { this._pushLinear(mag, t); return; }

    var sinceCount = t - this.lastCountT;
    if (this.state === 'idle') {
      if (mag < this.low) {
        this.state = 'air';
        this.airStart = t;
        this.airSamples = 1;
      }
    } else if (this.state === 'air') {
      this.airSamples += 1;
      if (mag < this.low) {
        this.softRise = 0;
      } else if (mag >= this.impact) {
        if (this.airSamples >= 2 && sinceCount >= this.minIntervalMs) {
          this.count += 1;
          this.lastCountT = t;
          this.state = 'recover';
          this.quiet = 0;
        } else if (sinceCount < this.minIntervalMs) {
          // 너무 빠른 재착지(바운스) → 세지 않고 쿨다운으로
          this.state = 'recover';
          this.quiet = 0;
        }
      } else {
        // 충격 없이 천천히 올라오는 것은 점프 착지가 아닌 흔들림으로 본다
        this.softRise += 1;
        if (this.softRise >= 4) this.state = 'idle';
      }
      if (this.state === 'air' && t - this.airStart > this.airTimeoutMs) {
        this.state = 'idle';          // 비행이 너무 길면 점프가 아니었던 것으로 본다
      }
    } else if (this.state === 'recover') {
      if (mag < this.recover) this.quiet += 1; else this.quiet = 0;
      if (sinceCount >= this.minIntervalMs && this.quiet >= this.quietSamplesNeeded) {
        this.state = 'idle';
      } else if (sinceCount >= this.recoverTimeoutMs) {
        this.state = 'idle';
      }
    }
  };

  // 중력 없는 acceleration 만 주는 기기용 대체 경로: 큰 피크 + 정숙 구간으로 센다.
  JumpCounter.prototype._pushLinear = function (mag, t) {
    var sinceCount = t - this.lastCountT;
    if (this.state === 'idle') {
      if (mag < this.low) {
        this.quiet += 1;
        if (this.quiet >= 2) this.state = 'armed';
      } else {
        this.quiet = 0;
      }
    } else if (this.state === 'armed') {
      if (mag > this.impact && sinceCount >= 380) {
        this.count += 1;
        this.lastCountT = t;
        this.state = 'idle';
        this.quiet = 0;
      }
    }
  };

  JumpCounter.magnitudeFromEvent = magnitudeFromEvent;
  root.JumpCounter = JumpCounter;
  if (typeof module !== 'undefined' && module.exports) module.exports = JumpCounter;
})(typeof window !== 'undefined' ? window : globalThis);
