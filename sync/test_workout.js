// Tests for the workout text parser inside site/index.html. Run: node sync/test_workout.js
const fs = require("fs"), path = require("path"), assert = require("assert");
const file = process.argv[2] || path.join(__dirname, "..", "site", "index.html");
const src = fs.readFileSync(file, "utf8");
const code = src.slice(src.indexOf("/* WORKOUT-START"), src.indexOf("/* WORKOUT-END"));
const W = new Function(code + "; return Workout;")();
const ctx = { paces: W.paces(49.4), maxHr: 206 };
let n = 0, bad = 0;
const t = (text, want, mode) => {
  n++;
  const got = W.toIntervals(W.parse(text, ctx), ctx, mode);
  if (got !== want.join("\n")) { bad++; console.log(`FAIL: ${text}\n--- got\n${got}\n--- want\n${want.join("\n")}\n`); }
};
const ok = (name, a, b) => { n++; try { assert.deepStrictEqual(a, b); } catch { bad++; console.log(`FAIL: ${name}: got ${JSON.stringify(a)}, want ${JSON.stringify(b)}`); } };

const WARM = "- Warmup 10m intensity=warmup", COOL = "- Cooldown 10m intensity=cooldown";
const K5 = ["Main 5x", "- Fast 1km 4:25-4:35/km Pace intensity=interval", "- Recovery 2m intensity=recovery"];
t("חימום 10 דק, 5x1000 בקצב 4:30 מנוחה 2 דק, שחרור 10 דק", [WARM, "", ...K5, "", COOL]);
t("חימום 10 דק׳, 5×1000 בקצב 4:30, מנוחה 2 דק׳, שחרור 10 דק׳", [WARM, "", ...K5, "", COOL]);
t("10 דק חימום 5x1000 ב-4:30 עם 2 דק מנוחה ושחרור 10 דק", [WARM, "", ...K5, "", COOL]);
t("warm up 10 min, 5x1km @ 4:30/km rest 2 min, cool down 10 min", [WARM, "", ...K5, "", COOL]);
t("חימום\n5 חזרות של 1 ק״מ בקצב 4:25-4:35 לק״מ, 2 דקות התאוששות ביניהן\nשחרור", [WARM, "", ...K5, "", COOL]);
t("6x400 ב-1:36 מנוחה 1:30", ["Main 6x", "- Fast 400mtr 3:55-4:05/km Pace intensity=interval", "- Recovery 1m30s intensity=recovery"]);
t("ריצה קלה 40 דק", ["- Run 40m Z2 HR intensity=active"]);
t("8 ק״מ קל", ["- Run 8km Z2 HR intensity=active"]);
t("ריצה ארוכה שעה וחצי אזור 2", ["- Run 1h30m Z2 HR intensity=active"]);
t("חימום 15 דק, 20 דק טמפו, שחרור 10 דק", ["- Warmup 15m intensity=warmup", "", "- Fast 20m Z3 HR intensity=active", "", COOL]);
t("3 סטים של 10 דק סף עם 3 דק קל ביניהם", ["Main 3x", "- Fast 10m Z4 HR intensity=interval", "- Recovery 3m intensity=recovery"]);
t("3x(10 דק טמפו, 2 דק הליכה)", ["Main 3x", "- Fast 10m Z3 HR intensity=interval", "- Recovery 2m intensity=recovery"]);
t("30 דק בדופק 150-160", ["- Run 30m 73-78% HR intensity=active"]);
t("40 דק קל, 6 האצות", ["- Run 40m Z2 HR intensity=active", "", "Main 6x", "- Stride 20s intensity=interval", "- Recovery 40s intensity=recovery"]);
t("5x3 דק בקצב 4:10 2 דק קל", ["Main 5x", "- Fast 3m 4:05-4:15/km Pace intensity=interval", "- Recovery 2m intensity=recovery"]);
t("5 ק״מ קל, 3 ק״מ בקצב 4:40", ["- Run 5km 5:08-5:42/km Pace intensity=active", "", "- Fast 3km 4:35-4:45/km Pace intensity=active"]);
t("10 דק הליכה", ["- Recovery 10m intensity=recovery"]);
t("30 דק קל", ["- Run 30m intensity=active"], "none");
t("400x10 ב-1:36 מנוחה 90 שניות", ["Main 10x", "- Fast 400mtr 3:55-4:05/km Pace intensity=interval", "- Recovery 1m30s intensity=recovery"]);
t("1,000 מטר בקצב 4:30", ["- Fast 1km 4:25-4:35/km Pace intensity=active"]);
t("ריצת התאוששות 30 דק", ["- Run 30m intensity=active"]);
t("1h10m easy", ["- Run 1h10m Z2 HR intensity=active"]);

const P = ctx.paces;
ok("threshold pace for VDOT 49.4", Math.round((P.T[0] + P.T[1]) / 2), 258);
ok("no rest is pointed out", W.parse("5x1000 בקצב 4:30", ctx).warns.length, 1);
ok("nonsense is pointed out", W.parse("שלום לכולם", ctx).warns.length, 1);
ok("empty", W.parse("", ctx), { blocks: [], warns: [] });
ok("title intervals", W.title(W.parse("חימום 10, 5x1000 בקצב 4:30 מנוחה 2 דק", ctx), ctx), "5x1km @4:30");
ok("title easy", W.title(W.parse("40 דק קל", ctx), ctx), "Easy run 40min");
ok("km total", Math.round(W.all(W.parse("5x1000 בקצב 4:30 מנוחה 400 מטר", ctx)).reduce((s, x) => s + W.kmOf(x, P), 0) * 10) / 10, 7);
console.log(bad ? `FAILED ${bad}/${n}` : `OK ${n} tests`); process.exit(bad ? 1 : 0);
