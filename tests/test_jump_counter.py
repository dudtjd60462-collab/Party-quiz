# -*- coding: utf-8 -*-
"""종목 B 흔들기 횟수 카운터(static/jump.js)를 합성 가속도 파형으로 검증한다.

실제 폰의 센서 값이 아니라 시뮬레이션 파형이므로 "알고리즘 정확도"만 검증한다.
실제 기기에서의 정확도는 검증하지 못했다 (README 참고).

실행:  cd game/party-quiz && pip install quickjs && python3 -m unittest tests.test_jump_counter -v
(quickjs 가 없으면 건너뛴다 — 브라우저에서 같은 시나리오를 돌리려면 tests/screenshot.py 참고)
"""
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JUMP_JS = os.path.join(ROOT, "static", "jump.js")
SIM_JS = os.path.join(ROOT, "tests", "motion_sim.js")

try:
    import quickjs  # type: ignore
except ImportError:  # pragma: no cover
    quickjs = None


@unittest.skipIf(quickjs is None, "quickjs 미설치 — pip install quickjs 후 실행")
class JumpCounterSyntheticTests(unittest.TestCase):
    def setUp(self):
        self.ctx = quickjs.Context()
        with open(JUMP_JS, encoding="utf-8") as f:
            self.ctx.eval(f.read())
        with open(SIM_JS, encoding="utf-8") as f:
            self.ctx.eval(f.read())

    def run_scenarios(self, js_list):
        js = """
        (function () {
          var SC = %s;
          function run(sc) {
            var o = Object.assign({}, sc.synth || {});
            o.shakes = sc.shakes ? (typeof sc.shakes === 'string' ? eval(sc.shakes) : sc.shakes) : [];
            var samples = MotionSim.synth(o);
            var counter = new JumpCounter();
            // 실제 화면과 같이 3초 정지 상태에서 기준 중력 보정
            var cal = MotionSim.synth({ durationMs: 3000, hz: 60, noise: 0.4, seed: 99,
                                        shakes: [], linear: !!o.linear, gravity: o.gravity });
            for (var i = 0; i < cal.length; i++) counter.calibrate(cal[i].mag);
            counter.start(0);
            for (var j = 0; j < samples.length; j++) counter.push(samples[j].mag, samples[j].t);
            return { name: sc.name, expected: sc.expected != null ? sc.expected : null,
                     min: sc.min != null ? sc.min : null, max: sc.max != null ? sc.max : null,
                     got: counter.count, mode: counter.mode,
                     gravity: Math.round(counter.gravity * 100) / 100,
                     threshold: Math.round(counter.shakeThreshold * 100) / 100,
                     returnDev: counter.returnDev, state: counter.state };
          }
          return JSON.stringify(SC.map(run));
        })()
        """ % json.dumps(js_list)
        return json.loads(self.ctx.eval(js))

    def assertScenarios(self, scenarios):
        for r in self.run_scenarios(scenarios):
            with self.subTest(r["name"]):
                if r["expected"] is not None:
                    self.assertEqual(r["got"], r["expected"], r)
                else:
                    self.assertGreaterEqual(r["got"], r["min"], r)
                    self.assertLessEqual(r["got"], r["max"], r)

    # ---- 기준 중력 보정 ----
    def test_calibration_requires_15_samples_and_clamps(self):
        js = """
        (function () {
          function fresh() { return new JumpCounter(); }
          var out = {};
          // 1) 15샘플 미만이면 보정하지 않는다
          var c1 = fresh();
          for (var i = 0; i < 14; i++) c1.calibrate(10.5);
          out.before15 = { calibrated: c1.calibrated, gravity: c1.gravity };
          c1.calibrate(10.5);
          out.after15 = { calibrated: c1.calibrated, gravity: c1.gravity };
          // 2) 위로 치솟은 값은 10.8 로 제한
          var c2 = fresh();
          for (var i = 0; i < 20; i++) c2.calibrate(12.5);
          out.high = { gravity: c2.gravity, mode: c2.mode, gravityClamped: c2.gravity <= 10.8 };
          // 3) 아래로 내려간 값은 8.8 로 제한
          var c3 = fresh();
          for (var i = 0; i < 20; i++) c3.calibrate(7.2);
          out.low = { gravity: c3.gravity, mode: c3.mode };
          // 4) 움직이며 시작: 정지 10샘플 + 크게 흔든 5샘플 → 중앙값은 정지값 9.81
          var c4 = fresh();
          var seq = [9.81, 9.81, 9.81, 18, 9.81, 1.5, 9.81, 9.81, 16, 9.81, 2.2, 9.81, 9.81, 9.81, 9.81];
          for (var i = 0; i < seq.length; i++) c4.calibrate(seq[i]);
          out.outliers = { gravity: c4.gravity, mode: c4.mode };
          // 5) 기준 9.81 의 임계값: 편차 0.6g (5.5~6.5), 복귀 2.8, 쿨다운 120ms
          var c5 = fresh();
          for (var i = 0; i < 30; i++) c5.calibrate(9.81);
          out.gravityTh = { threshold: c5.shakeThreshold, returnDev: c5.returnDev, cooldown: c5.minIntervalMs };
          // 6) 중력이 빠진 acceleration 만 주는 기기 → linear 모드, 피크 6.0 · 복귀 2.5
          var c6 = fresh();
          for (var i = 0; i < 30; i++) c6.calibrate(0.25 + (i % 5) * 0.1);
          out.linearTh = { mode: c6.mode, calibrated: c6.calibrated, threshold: c6.shakeThreshold,
                           returnDev: c6.returnDev, cooldown: c6.minIntervalMs };
          return JSON.stringify(out);
        })()
        """
        r = json.loads(self.ctx.eval(js))
        self.assertFalse(r["before15"]["calibrated"])
        self.assertEqual(r["before15"]["gravity"], 9.81)
        self.assertTrue(r["after15"]["calibrated"])
        self.assertEqual(r["after15"]["gravity"], 10.5)
        self.assertAlmostEqual(r["high"]["gravity"], 10.8, places=6)
        self.assertEqual(r["high"]["mode"], "gravity")
        self.assertAlmostEqual(r["low"]["gravity"], 8.8, places=6)
        self.assertEqual(r["low"]["mode"], "gravity")
        self.assertAlmostEqual(r["outliers"]["gravity"], 9.81, places=6)
        self.assertEqual(r["outliers"]["mode"], "gravity")
        self.assertAlmostEqual(r["gravityTh"]["threshold"], 9.81 * 0.60, places=6)
        self.assertTrue(5.5 <= r["gravityTh"]["threshold"] <= 6.5)
        self.assertEqual(r["gravityTh"]["returnDev"], 2.8)
        self.assertEqual(r["gravityTh"]["cooldown"], 120)
        self.assertEqual(r["linearTh"]["mode"], "linear")
        self.assertTrue(r["linearTh"]["calibrated"])
        self.assertEqual(r["linearTh"]["threshold"], 6.0)
        self.assertEqual(r["linearTh"]["returnDev"], 2.5)
        self.assertEqual(r["linearTh"]["cooldown"], 120)

    # ---- 정상 흔들기 ----
    def test_normal_shakes_counted_exactly(self):
        self.assertScenarios([
            {"name": "15초에 30회 흔들기 (500ms 간격)",
             "shakes": "MotionSim.shakeTimes(30, 300, 500, 0, 1)", "expected": 30},
            {"name": "빠른 흔들기 80회 (150ms 간격 — 쿨다운 120ms 보다 길면 매번)",
             "shakes": "MotionSim.shakeTimes(80, 300, 150, 0, 2)", "expected": 80},
            {"name": "느린 흔들기 15회 (900ms 간격)",
             "shakes": "MotionSim.shakeTimes(15, 700, 900, 20, 3)", "expected": 15},
            {"name": "불규칙 간격 35회 (280~420ms)",
             "shakes": "MotionSim.shakeTimes(35, 300, 350, 70, 4)", "expected": 35},
            {"name": "시끄러운 50Hz 40회",
             "synth": {"hz": 50, "noise": 1.2, "seed": 5},
             "shakes": "MotionSim.shakeTimes(40, 300, 350, 30, 5)", "expected": 40},
            {"name": "저사양 30Hz 30회",
             "synth": {"hz": 30, "noise": 1.0, "seed": 12},
             "shakes": "MotionSim.shakeTimes(30, 400, 450, 20, 13)", "expected": 30},
            {"name": "느린 샘플링 20Hz(50ms) 25회",
             "synth": {"hz": 20, "noise": 0.8, "seed": 21},
             "shakes": "MotionSim.shakeTimes(25, 500, 550, 0, 22)", "expected": 25},
            {"name": "중력 보정 8.8 기기",
             "synth": {"gravity": 8.8, "noise": 0.5},
             "shakes": "MotionSim.shakeTimes(25, 500, 550, 0, 17)", "expected": 25},
            {"name": "중력 보정 9.5 기기",
             "synth": {"gravity": 9.5, "noise": 0.5},
             "shakes": "MotionSim.shakeTimes(25, 500, 550, 0, 17)", "expected": 25},
            {"name": "중력 보정 10.3 기기",
             "synth": {"gravity": 10.3, "noise": 0.5},
             "shakes": "MotionSim.shakeTimes(25, 500, 550, 0, 18)", "expected": 25},
            {"name": "중력 보정 10.8 기기",
             "synth": {"gravity": 10.8, "noise": 0.5},
             "shakes": "MotionSim.shakeTimes(25, 500, 550, 0, 19)", "expected": 25},
        ])

    # ---- 살살/약한 흔들기 ----
    def test_weak_shakes(self):
        self.assertScenarios([
            {"name": "약한 흔들기 (진폭 9, 확실히 기준 초과)", "synth": {"amp": 9, "noise": 0.4},
             "shakes": "MotionSim.shakeTimes(20, 500, 600, 0, 6)", "expected": 20},
            {"name": "아주 약한 흔들기 (진폭 7, 160ms 파형) — 느린 샘플링 30Hz",
             "synth": {"amp": 7, "noise": 0.4, "hz": 30, "waveMs": 160},
             "shakes": "MotionSim.shakeTimes(20, 500, 600, 0, 16)", "expected": 20},
        ])

    # ---- 흔들기가 아닌 움직임 ----
    def test_non_shake_motion_not_counted(self):
        self.assertScenarios([
            {"name": "가만히 들고 있음 (잡음 1.5)", "synth": {"noise": 1.5, "seed": 11}, "shakes": [], "expected": 0},
            {"name": "가만히 들고 있음 (잡음 2.4, 임계값 5.89 미만)", "synth": {"noise": 2.4, "seed": 31},
             "shakes": [], "expected": 0},
        ])

    def test_light_movement_waveforms_not_counted(self):
        # 살살 움직이거나 가벼운 손목 흔들기(진폭 3~5 m/s²)는 세지 않는다 (임계값 ≈5.89)
        for amp, hz in [(3, 1.5), (4, 1.5), (5, 1.5), (5, 2.0), (4, 2.5)]:
            js = """
            (function () {
              var a = [], step = 1000 / 60, seed = 7;
              function rnd() { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 4294967296 - 0.5; }
              for (var t = 0; t <= 15000; t += step) {
                a.push({ t: t, mag: Math.max(0, 9.81 + %f * Math.sin(2 * Math.PI * %f * t / 1000)) + rnd() * 0.4 });
              }
              var c = new JumpCounter();
              for (var i = 0; i < 180; i++) c.calibrate(9.81);
              c.start(0);
              for (var j = 0; j < a.length; j++) c.push(a[j].mag, a[j].t);
              return c.count;
            })()
            """ % (amp, hz)
            with self.subTest(amp=amp, hz=hz):
                self.assertEqual(self.ctx.eval(js), 0)

    def test_vigorous_continuous_shake_waveforms(self):
        # 팔 전체로 세차게 흔들기(사인파, 진폭 14 m/s² · 3Hz) → 위·아래 피크가 번갈아 잡혀 초당 6회
        # (2초 진폭 3Hz = 6 피크/초 → 10초에 60회; 쿨다운 120ms 보다 간격이 길어 빠짐없이 잡힌다)
        for amp, hz, dur, exp in [(14, 3.0, 10000, 60)]:
            js = """
            (function () {
              var a = [], step = 1000 / 60, seed = 41;
              function rnd() { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 4294967296 - 0.5; }
              for (var t = 0; t <= %d; t += step) {
                a.push({ t: Math.round(t * 100) / 100, mag: Math.max(0, 9.81 + %f * Math.sin(2 * Math.PI * %f * t / 1000)) + rnd() * 0.4 });
              }
              var c = new JumpCounter();
              for (var i = 0; i < 180; i++) c.calibrate(9.81);
              c.start(0);
              for (var j = 0; j < a.length; j++) c.push(a[j].mag, a[j].t);
              return JSON.stringify({ count: c.count, seconds: %f });
            })()
            """ % (dur, amp, hz, dur / 1000.0)
            r = json.loads(self.ctx.eval(js))
            with self.subTest(amp=amp, hz=hz):
                self.assertEqual(r["count"], exp, r)

    # ---- 왕복 흔들기 / 복귀·쿨다운 ----
    def test_backswing_and_cooldown(self):
        self.assertScenarios([
            # 왕복 흔들기 1회 = 위로 솟는 피크 + 아래로 꺼지는 피크 → 2회로 잡힌다 (쿨다운 120ms, 간격 100ms 여유)
            {"name": "왕복 흔들기 12회 (backswing) → 24회", "synth": {"backswing": True},
             "shakes": "MotionSim.shakeTimes(12, 500, 500, 0, 23)", "expected": 24},
            # 같은 피크 안에서 샘플 간격이 쿨다운보다 짧으면 한 번만 센다
            {"name": "단발 피크 두 개가 60ms 간격 → 1회", "synth": {"amp": 20, "waveMs": 60},
             "shakes": "[1000, 1060]", "expected": 1},
            {"name": "단발 피크 두 개가 140ms 간격 → 2회", "synth": {"amp": 20, "waveMs": 60},
             "shakes": "[1000, 1140]", "expected": 2},
        ])

    def test_linear_acceleration_fallback(self):
        # accelerationIncludingGravity 없이 acceleration 만 주는 기기: 피크 |a| ≥ 6.0, 복귀 < 2.5, 쿨다운 120ms
        self.assertScenarios([
            {"name": "linear 모드 20회 (500ms 간격)", "synth": {"linear": True, "noise": 0.3, "seed": 8},
             "shakes": "MotionSim.shakeTimes(20, 500, 500, 0, 9)", "expected": 20},
            {"name": "linear 모드 빠른 흔들기 60회 (180ms 간격)", "synth": {"linear": True, "noise": 0.3, "seed": 10},
             "shakes": "MotionSim.shakeTimes(60, 400, 180, 0, 11)", "expected": 60},
            {"name": "linear 모드 저사양 30Hz 20회", "synth": {"linear": True, "noise": 0.3, "seed": 14, "hz": 30},
             "shakes": "MotionSim.shakeTimes(20, 500, 500, 0, 15)", "expected": 20},
            {"name": "linear 모드 약한 움직임 (진폭 4.5) → 0회", "synth": {"linear": True, "amp": 4.5, "noise": 0.2, "seed": 16},
             "shakes": "MotionSim.shakeTimes(20, 500, 500, 0, 17)", "expected": 0},
            {"name": "linear 모드 피크가 120ms 넘게 이어지면 쿨다운마다 센다 (긴 파형 2회 → 4회)",
             "synth": {"linear": True, "amp": 8, "waveMs": 400, "noise": 0.2, "seed": 18},
             "shakes": "[1000, 1800]", "expected": 4},
        ])

    def test_magnitude_from_event(self):
        js = """
        JSON.stringify({
          gravity: JumpCounter.magnitudeFromEvent({ accelerationIncludingGravity: { x: 0, y: 0, z: 9.81 } }),
          diag: JumpCounter.magnitudeFromEvent({ accelerationIncludingGravity: { x: 3, y: 4, z: 0 } }),
          linear: JumpCounter.magnitudeFromEvent({ accelerationIncludingGravity: null, acceleration: { x: 3, y: 4, z: 0 } }),
          none: JumpCounter.magnitudeFromEvent({}),
          nan: JumpCounter.magnitudeFromEvent({ accelerationIncludingGravity: { x: 'a', y: 0, z: 0 } }),
          zero: JumpCounter.magnitudeFromEvent({ accelerationIncludingGravity: { x: 0, y: 0, z: 0 } })
        })
        """
        r = json.loads(self.ctx.eval(js))
        self.assertAlmostEqual(r["gravity"]["mag"], 9.81, places=3)
        self.assertEqual(r["gravity"]["mode"], "gravity")
        self.assertAlmostEqual(r["diag"]["mag"], 5.0, places=3)
        self.assertEqual(r["linear"]["mode"], "linear")
        self.assertAlmostEqual(r["linear"]["mag"], 5.0, places=3)
        self.assertIsNone(r["none"])
        self.assertIsNone(r["nan"])
        self.assertEqual(r["zero"]["mag"], 0)

    def test_stop_and_reset(self):
        js = """
        (function () {
          var c = new JumpCounter();
          for (var i = 0; i < 60; i++) c.calibrate(9.81);
          c.start(0);
          var s = MotionSim.synth({ shakes: MotionSim.shakeTimes(10, 200, 600, 0, 1) });
          for (var j = 0; j < s.length; j++) {
            if (s[j].t < 3000) c.push(s[j].mag, s[j].t);
          }
          var mid = c.count;
          c.stop();
          for (var k = 0; k < s.length; k++) if (s[k].t >= 3000) c.push(s[k].mag, s[k].t);
          var afterStop = c.count;
          c.start(0);
          return JSON.stringify({ mid: mid, afterStop: afterStop, afterStart: c.count, running: c.running });
        })()
        """
        r = json.loads(self.ctx.eval(js))
        # 200, 800, 1400, 2000, 2600ms 에 흔들기 시작 → 피크는 2616ms 쯤에 잡혀 5회
        self.assertEqual(r["mid"], 5)
        self.assertEqual(r["afterStop"], r["mid"])
        self.assertEqual(r["afterStart"], 0)
        self.assertTrue(r["running"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
