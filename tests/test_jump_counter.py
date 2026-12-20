# -*- coding: utf-8 -*-
"""종목 B 점프 횟수 카운터(static/jump.js)를 합성 가속도 파형으로 검증한다.

실제 폰의 센서 값이 아니라 시뮬레이션 파형이므로 "알고리즘 정확도"만 검증한다.
실제 기기에서의 정확도는 검증하지 못했다 (README 참고).

실행:  cd game/party-quiz && pip install quickjs && python3 -m unittest tests.test_jump_counter -v
(quickjs 가 없으면 건너뛴다 — 브라우저에서 같은 시나리오를 돌리려면 tests/screenshot.py 참고)
"""
import json
import os
import sys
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
        self.ctx.eval(open(JUMP_JS, encoding="utf-8").read())
        self.ctx.eval(open(SIM_JS, encoding="utf-8").read())

    def run_scenarios(self, js_list):
        js = """
        (function () {
          var SC = %s;
          function run(sc) {
            var o = Object.assign({}, sc.synth || {});
            o.jumpStarts = sc.jumps ? (typeof sc.jumps === 'string' ? eval(sc.jumps) : sc.jumps) : [];
            var samples = MotionSim.synth(o);
            var counter = new JumpCounter();
            // 실제 화면과 같이 3초 정지 상태에서 기준 중력 보정
            var cal = MotionSim.synth({ durationMs: 3000, hz: 60, noise: 0.4, seed: 99,
                                        jumpStarts: [], linear: !!o.linear, gravity: o.gravity });
            for (var i = 0; i < cal.length; i++) counter.calibrate(cal[i].mag);
            counter.start(0);
            for (var j = 0; j < samples.length; j++) counter.push(samples[j].mag, samples[j].t);
            return { name: sc.name, expected: sc.expected, got: counter.count, mode: counter.mode,
                     gravity: Math.round(counter.gravity * 100) / 100, state: counter.state };
          }
          return JSON.stringify(SC.map(run));
        })()
        """ % json.dumps(js_list)
        return json.loads(self.ctx.eval(js))

    def assertScenarios(self, scenarios):
        for r in self.run_scenarios(scenarios):
            with self.subTest(r["name"]):
                self.assertEqual(r["got"], r["expected"], r)

    # ---- 정상 점프 ----
    def test_normal_jumps_counted_exactly(self):
        self.assertScenarios([
            {"name": "15초에 24회 (0.6초 간격)", "jumps": "MotionSim.jumpTimes(24, 500, 600, 0, 1)", "expected": 24},
            {"name": "빠른 점프 35회 (0.4초 간격)", "jumps": "MotionSim.jumpTimes(35, 300, 400, 0, 2)", "expected": 35},
            {"name": "느린 점프 18회 (0.75초 간격)", "jumps": "MotionSim.jumpTimes(18, 700, 750, 20, 3)", "expected": 18},
            {"name": "불규칙 간격 30회", "jumps": "MotionSim.jumpTimes(30, 400, 480, 70, 4)", "expected": 30},
            {"name": "시끄러운 50Hz 24회", "synth": {"hz": 50, "noise": 1.2, "seed": 5},
             "jumps": "MotionSim.jumpTimes(24, 500, 600, 40, 5)", "expected": 24},
            {"name": "저사양 30Hz 20회", "synth": {"hz": 30, "noise": 1.0, "seed": 12},
             "jumps": "MotionSim.jumpTimes(20, 500, 650, 30, 13)", "expected": 20},
            {"name": "중력 보정 9.5 기기", "synth": {"gravity": 9.5, "noise": 0.5},
             "jumps": "MotionSim.jumpTimes(20, 500, 650, 0, 17)", "expected": 20},
            {"name": "중력 보정 10.3 기기", "synth": {"gravity": 10.3, "noise": 0.5},
             "jumps": "MotionSim.jumpTimes(20, 500, 650, 0, 18)", "expected": 20},
        ])

    # ---- 약한 점프 / 바운스 디바운스 ----
    def test_weak_jumps_and_bounce_debounce(self):
        self.assertScenarios([
            {"name": "약한 점프 (push5 land6 air4)", "synth": {"push": 5, "land": 6, "airMin": 4.0, "noise": 0.5},
             "jumps": "MotionSim.jumpTimes(20, 500, 700, 0, 6)", "expected": 20},
            {"name": "아주 약한 점프 (push4 land5 air3.5)", "synth": {"push": 4, "land": 5, "airMin": 3.5, "noise": 0.4},
             "jumps": "MotionSim.jumpTimes(20, 500, 700, 0, 16)", "expected": 20},
            {"name": "발구름 약함 + 착지 강함", "synth": {"push": 3, "land": 14},
             "jumps": "MotionSim.jumpTimes(20, 500, 700, 0, 8)", "expected": 20},
            # 착지 뒤 바운스 진동이 크게 남아도 중복 카운트하지 않는다 (1점프=1회)
            {"name": "강한 바운스 진동 (ring 8)", "synth": {"ring": 8},
             "jumps": "MotionSim.jumpTimes(20, 500, 700, 0, 7)", "expected": 20},
        ])

    # ---- 점프가 아닌 움직임 ----
    def test_non_jump_motion_not_counted(self):
        self.assertScenarios([
            {"name": "가만히 서 있음 (잡음 1.5)", "synth": {"noise": 1.5, "seed": 11}, "jumps": [], "expected": 0},
        ])
        # 손 흔들기(사인파)는 test_custom_swing_waveforms 에서 확인한다

    def test_isolated_spikes_without_airborne_not_counted(self):
        js = """
        (function () {
          var s = MotionSim.synth({ jumpStarts: [], noise: 0.3, seed: 3 });
          for (var k = 100; k < s.length; k += 37) s[k].mag = 22;   // 비행 구간 없는 단발 피크
          var c = new JumpCounter();
          for (var i = 0; i < 180; i++) c.calibrate(9.81);
          c.start(0);
          for (var j = 0; j < s.length; j++) c.push(s[j].mag, s[j].t);
          return c.count;
        })()
        """
        self.assertEqual(self.ctx.eval(js), 0)

    def test_linear_acceleration_fallback(self):
        # accelerationIncludingGravity 없이 acceleration 만 주는 기기(대체 경로)
        self.assertScenarios([
            {"name": "linear 모드 15회", "synth": {"linear": True, "noise": 0.3, "seed": 8},
             "jumps": "MotionSim.jumpTimes(15, 500, 800, 0, 9)", "expected": 15},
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
          var s = MotionSim.synth({ jumpStarts: MotionSim.jumpTimes(10, 200, 600, 0, 1) });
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
        # 200, 800, 1400, 2000, 2600ms 에 점프 시작 → 2900ms 착지까지 5회
        self.assertEqual(r["mid"], 5)
        self.assertEqual(r["afterStop"], r["mid"])
        self.assertEqual(r["afterStart"], 0)
        self.assertTrue(r["running"])

    def test_custom_swing_waveforms(self):
        # 위 test_non_jump_motion_not_counted 의 custom 항목을 직접 계산
        for amp, hz in [(3, 1.5), (5, 1.5), (8, 2.0), (12, 2.0)]:
            js = """
            (function () {
              var a = [], step = 1000 / 60;
              for (var t = 0; t <= 15000; t += step) {
                a.push({ t: t, mag: Math.max(0, 9.81 + %f * Math.sin(2 * Math.PI * %f * t / 1000)) + (Math.random() - 0.5) * 0.4 });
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
