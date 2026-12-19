# קיצור דרך: Apple Health ← הדשבורד

קיצור דרך באייפון שרץ פעם ביום, קורא מ-Health את נתוני אתמול ואת השינה של הלילה, ושולח אותם ל-GitHub.
שם ה-workflow `apple-health` מצפין ושומר, והאתר מתעדכן בסנכרון הבא (עד ~30 דקות).

## שלב 1: טוקן GitHub (פעם אחת, במחשב או באייפון)

1. github.com/settings/personal-access-tokens/new (Fine-grained token).
2. Token name: `iphone-health`. Expiration: שנה.
3. Repository access: **Only select repositories** ← `training-dashboard`.
4. Permissions ← Repository permissions ← **Contents: Read and write**. שום הרשאה אחרת.
5. Generate token ← להעתיק. הטוקן נכנס **רק** לקיצור הדרך (שלב 2, פעולה 12). לא לשלוח אותו לאף אחד.

## שלב 2: קיצור הדרך (אפליקציית Shortcuts / קיצורים)

קיצור דרך חדש, שם: `בריאות לדשבורד`. הפעולות לפי הסדר (שמות הפעולות באנגלית, ובסוגריים בערך כפי שמופיעות בעברית):

**תאריכים**
1. **Date** (תאריך) ← Current Date.
2. **Adjust Date** (התאמת תאריך) ← Subtract 1 day. לשנות את שם המשתנה ל-`אתמול`.
3. **Format Date** (עיצוב תאריך) על `אתמול` ← Date Format: Custom ← `yyyy-MM-dd`. שם: `תאריך אתמול`.
4. **Format Date** על Current Date ← Custom ← `yyyy-MM-dd`. שם: `תאריך היום`.

**נתוני אתמול** (בכל אחד: Find Health Samples עם התנאי *Start Date is `אתמול`*, ואחריו Calculate Statistics):
5. **Find Health Samples** (מציאת דגימות בריאות): Type = Steps ← **Calculate Statistics** (חישוב סטטיסטיקה) = Sum. שם: `צעדים`.
6. אותו דבר עם Type = Active Energy, Sum. שם: `קלוריות`.
7. Type = Resting Heart Rate, Average. שם: `דופק מנוחה`.
8. Type = Heart Rate Variability, Average. שם: `HRV`.
9. Type = Weight, *Start Date is in the last 7 days*, Sort by Start Date, Latest First, Limit 1 ← **Get Details of Health Sample** = Value. שם: `משקל`.

**השינה של הלילה**
10. **Find Health Samples**: Type = Sleep Analysis, *End Date is today*, Value **is not** In Bed, Value **is not** Awake ← **Get Details of Health Sample** = Duration ← **Calculate Statistics** = Sum. שם: `שינה`.

**שליחה**
11. **Dictionary** (מילון), עם המפתחות:
    - `v` (Number) = 1
    - `day` (Dictionary) = `date`: `תאריך אתמול`, `steps`: `צעדים`, `active_kcal`: `קלוריות`, `rhr`: `דופק מנוחה`, `hrv_sdnn`: `HRV`, `weight`: `משקל`
    - `night` (Dictionary) = `date`: `תאריך היום`, `sleep_h`: `שינה`
12. **Get Contents of URL** (קבלת תוכן של URL):
    - URL: `https://api.github.com/repos/niviv/training-dashboard/dispatches`
    - Method: **POST**
    - Headers: `Authorization` = `Bearer <הטוקן משלב 1>`, `Accept` = `application/vnd.github+json`
    - Request Body: **JSON**, שני שדות: `event_type` (Text) = `apple_health`, `client_payload` (Dictionary) = המילון מפעולה 11.

הצלחה = תשובה ריקה (GitHub מחזיר 204). שדה שאין לו נתונים (למשל משקל) פשוט נשמט, וזה בסדר.

## שלב 3: אוטומציה יומית

Shortcuts ← **Automation** (אוטומציה) ← + ← **Time of Day** (שעה ביום) ← 09:00, Daily ← **Run Immediately** (הפעל מיד) ← לבחור את `בריאות לדשבורד`.

## בדיקה

1. להריץ את קיצור הדרך ידנית פעם אחת.
2. ב-GitHub ← Actions ← `apple-health`: ריצה ירוקה עם `Apple Health: 2 day(s), fields: ...`. הלוג מציג רק שמות שדות, לא ערכים.
3. אחרי הסנכרון הבא, באפליקציה ← עוד: "Apple Health: תקין", ו"השוואת מקורות" מול Garmin.

## הערות

- HRV של Apple הוא SDNN, ושל Garmin הוא RMSSD. לא משווים ערכים, רק מגמה. לכן HRV לא ממוזג בין המקורות.
- צעדים: האפליקציה לוקחת את המספר הגדול מבין השעון והטלפון (הטלפון סופר גם כשהשעון לא על היד).
- דופק מנוחה, שינה ומשקל: Garmin קודם, Apple ממלא רק ימים חסרים.
- כל ערך נבדק מול טווח סביר (למשל דופק 25–150), וערך מחוץ לטווח נזרק.
