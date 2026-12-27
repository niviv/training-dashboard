"""Tests for performance.py, planner.py and the readiness check-in, on synthetic data.
Run: python sync/test_plan_perf.py"""
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import intervals_sync as iv  # noqa: E402
import performance as P  # noqa: E402
import planner as PL  # noqa: E402
import readiness as R  # noqa: E402

F = iv.FIELDS
D = date(2026, 12, 19)  # a Saturday
ds = lambda i: (D - timedelta(days=i)).isoformat()


def row(cat="easy", minutes=40, km=7.0, hr=140, pace="5:43", hrx=170, sport="R", name="Run"):
    v = {f: "" for f in F}
    v.update(sport=sport, cat=cat, name=name, min=str(minutes), km=str(km), hr=str(hr) if hr else "", pace=pace,
             hrx=str(hrx) if hrx else "", load="40")
    return v


def acts(*items):
    """items: (days ago, row dict) -> {key: row}"""
    out = {}
    for i, (ago, v) in enumerate(items):
        start = f"{ds(ago)} 07:{i % 60:02d}"
        v = dict(v, start=start)
        out[f"{start}|{v['sport']}"] = "|".join(v[f] for f in F)
    return out


def garmin_rhr(rhr=50, days=60):
    return {ds(i): {"rhr": rhr} for i in range(days)}


class Performance(unittest.TestCase):
    def test_daniels_tables(self):
        self.assertAlmostEqual(P.vdot_race(5, 20), 49.8, delta=0.1)
        self.assertAlmostEqual(P.race_time(50, 10), 41.35, delta=0.1)  # 41:21

    def test_prediction_from_hr_runs(self):
        data = {"acts": acts(*[(i, row()) for i in (2, 5, 9, 12, 16)]), "garmin": garmin_rhr(),
                "athlete": {"max_hr": 190}}
        p = P.predict(data, F, D.isoformat())
        self.assertEqual(p["hrmax_src"], "intervals")
        self.assertEqual(p["n"], 5)
        # 5:43/km at 64% HRR -> VDOT ~ 43, 10K ~ 48 min
        self.assertTrue(40 < p["vdot"] < 47, p["vdot"])
        self.assertTrue(44 * 60 < p["times"]["10k"] < 53 * 60)
        self.assertLess(p["times"]["5k"], p["times"]["10k"])

    def test_race_counts_and_needs_three(self):
        data = {"acts": acts((3, row(cat="race", minutes=20, km=5.0, hr=None, pace="4:00"))), "garmin": garmin_rhr()}
        p = P.predict(data, F, D.isoformat())
        self.assertNotIn("vdot", p)  # one value is not enough
        data["acts"].update(acts((10, row(cat="race", minutes=20.5, km=5.0, hr=None, pace="4:06")),
                                 (20, row(cat="race", minutes=21, km=5.0, hr=None, pace="4:12"))))
        p = P.predict(data, F, D.isoformat())
        self.assertTrue(47 < p["vdot"] < 51)

    def test_observed_max_hr_skips_highest_spike(self):
        rs = P.runs({"acts": acts((1, row(hrx=215)), (2, row(hrx=188)), (3, row(hrx=180)))}, F)
        self.assertEqual(P.max_hr({}, rs), (188.0, "observed"))

    def test_efficiency_improves(self):
        early = [(i, row(pace="6:10", hr=140)) for i in (40, 44, 48, 52)]
        late = [(i, row(pace="5:40", hr=140)) for i in (2, 6, 10, 14)]
        e = P.efficiency({"acts": acts(*early, *late), "garmin": garmin_rhr()}, F, D.isoformat())
        self.assertEqual(e["ref_hr"], 140)
        self.assertLess(e["now"], e["then"])
        self.assertEqual(e["now"], 340)

    def test_drift(self):
        rs = P.runs({"acts": acts((1, row(minutes=60, km=10)))}, F)
        key = rs[0]["key"]
        streams = {key: {"v": [3.0] * 360, "hr": [140] * 180 + [150] * 180}}
        d = P.drift(streams, rs)
        self.assertEqual(d[0][0], key)
        self.assertAlmostEqual(d[0][1], 5.9, delta=0.2)  # halves after the 10% warm-up: HR 141.1 vs 150


def ready(score):
    return {"score": score, "band": R.band(score), "factors": {"sleep": {"v": score}}}


class Planner(unittest.TestCase):
    def base_acts(self, extra=()):
        return acts(*[(i, row(minutes=40)) for i in (2, 4, 9, 11, 16)], *extra)

    def test_bands(self):
        data = {"acts": self.base_acts(), "well": {}}
        self.assertEqual(PL.suggest(data, F, D.isoformat(), ready(20))["kind"], "rest")
        self.assertEqual(PL.suggest(data, F, D.isoformat(), ready(40))["kind"], "recovery")
        self.assertEqual(PL.suggest(data, F, D.isoformat(), ready(60))["kind"], "easy")
        self.assertIsNone(PL.suggest(data, F, D.isoformat(), None))

    def test_weekend_long_run_capped(self):
        data = {"acts": self.base_acts(), "well": {}}
        s = PL.suggest(data, F, D.isoformat(), ready(85))  # Saturday, no long run this week
        self.assertEqual(s["kind"], "long")
        self.assertLessEqual(s["min"], 50)  # max(50, 1.5 x 40 = 60) capped by 1.15 x longest (40) -> 46 -> 50 floor
        self.assertIn("Z2 HR", s["text"])

    def test_quality_on_weekday_and_alternation(self):
        wed = (D - timedelta(days=3)).isoformat()
        data = {"acts": acts(*[(i + 3, row(minutes=40)) for i in (2, 4, 9)]), "well": {}}
        s = PL.suggest(data, F, wed, ready(85))
        self.assertEqual(s["kind"], "int")
        self.assertIn("Main set", s["text"])
        data["acts"].update(acts((6, row(cat="int"))))  # intervals 3 days before Wednesday
        self.assertEqual(PL.suggest(data, F, wed, ready(85))["kind"], "tempo")

    def test_hard_yesterday_means_easy(self):
        data = {"acts": self.base_acts([(1, row(cat="int"))]), "well": {}}
        self.assertEqual(PL.suggest(data, F, D.isoformat(), ready(90))["kind"], "easy")

    def test_should_post(self):
        p = {"kind": "easy"}
        self.assertTrue(PL.should_post(p, [], False, 7))
        self.assertFalse(PL.should_post(p, [], False, 22))
        self.assertFalse(PL.should_post(p, [], True, 7))                  # already ran today
        self.assertFalse(PL.should_post(p, [{"name": "mine"}], False, 7))  # athlete's own plan
        self.assertTrue(PL.should_post(p, [{"ours": True}], False, 7))
        self.assertFalse(PL.should_post({"kind": "rest"}, [], False, 7))
        self.assertFalse(PL.should_post({"kind": "easy", "posted": True}, [], False, 7))


class CheckIn(unittest.TestCase):
    def data(self, **checkin):
        g, w = {}, {}
        for i in range(31):
            g[ds(i)] = {"hrv": 60, "sleep_h": 7.6, "stress": 25, "sleep_need_min": 480}
            w[ds(i)] = {"ctl": 40, "atl": 40}
        g[ds(0)]["sleep_score"] = 85
        w[ds(0)].update(checkin)
        return {"garmin": g, "well": w, "acts": {}}

    def test_feel_factor(self):
        good = R.compute(self.data(sore=1, fat=1, mood=1, motiv=1), ds(0))
        bad = R.compute(self.data(sore=4, fat=4, mood=3, motiv=4), ds(0))
        self.assertEqual(good["factors"]["feel"]["v"], 100)
        self.assertLess(bad["score"], good["score"] - 10)
        self.assertEqual(bad["limiter"], "feel")
        self.assertEqual(bad["algo"], good["algo"])  # the algorithm alone is unchanged

    def test_stress_alone_is_ignored(self):
        self.assertNotIn("feel", R.compute(self.data(stress=2), ds(0))["factors"])
        self.assertNotIn("feel", R.compute(self.data(sore=7), ds(0))["factors"])

    def test_agreement(self):
        rd = {}
        for i in range(10):
            s = 50 + i * 4
            rd[ds(i)] = {"algo": s, "factors": {"feel": {"v": s + 5}}}
        a = R.agreement(rd, ds(0))
        self.assertEqual(a["n"], 10)
        self.assertGreater(a["r"], 0.95)
        self.assertEqual(a["diff"], 5)
        self.assertEqual(R.agreement({ds(0): rd[ds(0)]}, ds(0)), {"n": 1})


class BuildPlan(unittest.TestCase):
    def test_plan_written_once(self):
        posted = []
        g = {"days": {ds(i): {"hrv": 60, "sleep_h": 7.5, "sleep_score": 80, "stress": 20} for i in range(10)},
             "errors": {}, "present": {}}
        got = {"rows": acts(*[(i, row()) for i in (2, 4, 9)]), "ids": {}, "well": {ds(0): {"ctl": 30, "atl": 28}},
               "skipped_strava": 0}
        now = datetime(2026, 12, 19, 5, 30, tzinfo=timezone.utc)  # 07:30 in Israel
        import os
        os.environ["DASHBOARD_PASSWORD"] = "test-password-123456"
        with tempfile.TemporaryDirectory() as tmp:
            kw = dict(site=Path(tmp), fetch=lambda d: got, fetch_streams=lambda i: None, now=now,
                      fetch_garmin=lambda d: g, fetch_events=lambda: ([], []), fetch_athlete=lambda: {"max_hr": 190},
                      post_workout=lambda day, p: posted.append((day, p["kind"])) or 123)
            build.run(10, **kw)
            build.run(10, **kw)
            box, data, _ = build.load_store(Path(tmp), os.environ["DASHBOARD_PASSWORD"])
            self.assertEqual(len(posted), 1)
            data["plan"][ds(0)].update(score=20, kind="recovery")            # readiness moved a lot since the plan was made
            build.plan_today(data, ds(0), 8, {"sources": {"intervals": {"ok": True}}}, kw["post_workout"])
            self.assertEqual(len(posted), 2)
            build.plan_today(data, ds(0), 9, {"sources": {"intervals": {"ok": True}}}, kw["post_workout"])
        self.assertEqual(len(posted), 2)
        self.assertEqual(posted[0][0], ds(0))
        self.assertTrue(data["plan"][ds(0)]["posted"])
        self.assertEqual(data["plan"][ds(0)]["event"], 123)
        self.assertEqual(data["athlete"], {"max_hr": 190})
        self.assertIn("perf", data)


if __name__ == "__main__":
    unittest.main(verbosity=1)
