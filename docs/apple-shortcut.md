# קיצור דרך: Apple Health ← הדשבורד

קיצור דרך באייפון שקורא מ-Health ושולח ל-GitHub. שם ה-workflow `apple-health` מצפין ושומר, ומיד מפעיל
סנכרון מלא (גם Garmin). האתר מתעדכן תוך דקה-שתיים.

**המינימום שצריך:** צעדים. דופק, שינה ו-HRV מגיעים מהשעון. כדי להשלים את הזמן בלי השעון צריך את שלב 4.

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

## שלב 3: אוטומציה, כמה פעמים ביום

Health נעול כל עוד האייפון נעול. לכן אוטומציה לפי שעה (**Time of Day**) נכשלת בשקט כשהטלפון נעול.
אוטומציה שרצה כשפותחים אפליקציה תמיד עובדת, כי הטלפון פתוח:

Shortcuts ← **Automation** ← + ← **App** ← Choose: Garmin Connect (או אפליקציה אחרת שנפתחת כמה פעמים ביום)
← **Is Opened** ← **Run Immediately**, בלי Notify When Run ← Next ← `בריאות לדשבורד`.

קריאות תכופות מדי (פחות מ-15 דקות, כמעט בלי שינוי) לא נשמרות, אז אין נזק בהפעלות רבות.
אפשר גם ללחוץ באפליקציה: מוכנות/היום ← שעון מול אייפון ← **למשוך עכשיו**.

## שלב 4: לפי דקות, 3 ימים אחורה (זה מה שצריך להשלמת הזמן בלי השעון)

1. ב-**Find Health Samples** של Steps: *Start Date is in the last 3 days*, ובאותה פעולה **Group By: Minute**, עם **Fill Missing כבוי**
   (כשהוא דולק נשלחת שורה לכל דקה ביממה, והאייפון חוסם: "trying to share N Health items, which is not allowed").
   אם ההודעה מופיעה גם כשהוא כבוי: Settings ← Apps ← Shortcuts ← Advanced ← Allow Sharing Large Amounts of Data.
2. תנאי נוסף: *Source is* האייפון שלך. בלי זה נספרים גם הצעדים ש-Garmin Connect כתב ל-Health.
3. למחוק את **Calculate Statistics** שאחריה.
4. במילון `day`: `steps` = המשתנה Health Samples ← **Value**. `date` = אותו משתנה ← **Start Date** (עם שעה: Time Format לא None).
   השרת מקבל שורה לכל דקה שיש בה צעדים. אם מספר השורות של הערכים והתאריכים לא זהה, הנתון נזרק.
5. לא חובה, באותה דרך אבל עם **Group By: Hour** (כדי לא לעבור את מגבלת הגודל): `km` ו-`km_dates`, `flights` ו-`flights_dates`, `active_kcal` ו-`active_kcal_dates`.

Group By: Hour עובד גם הוא, פחות מדויק: שעה שהשעון היה בה על היד חלק מהזמן נספרת באופן יחסי. Group By: Day נותן רק
סכום יומי, ואז אי אפשר להשלים את הזמן בלי השעון. למה 3 ימים ולא שבוע: ל-GitHub יש מגבלת גודל לשליחה. אם מופיעה
השגיאה `client_payload is too large`, לקצר ל-2 ימים.

## בדיקה

1. להריץ את קיצור הדרך ידנית פעם אחת.
2. ב-GitHub ← Actions ← `apple-health`: ריצה ירוקה עם `Apple Health: … day(s), fields: ...`. הלוג מציג רק שמות שדות, לא ערכים.
3. תוך דקה-שתיים, באפליקציה ← היום ← "שעון מול אייפון".

## הערות

- HRV של Apple הוא SDNN, ושל Garmin הוא RMSSD. לא משווים ערכים, רק מגמה. לכן HRV לא ממוזג בין המקורות.
- הכלל (`sync/wear.py`): השעון קודם. חור של 20 דקות ומעלה במדידת הדופק = לא על היד, אבל שעון בתיק ממשיך לספור צעדים,
  ו-Garmin לא נותן צעדים לפי שעות. לכן משווים את הסך של שני המכשירים בין סנכרון לסנכרון, ומוסיפים מהאייפון רק את
  ההפרש שהשעון לא ספר, ולא יותר ממה שהאייפון ספר בחורים.
- אם אין פירוט לפי זמן: המספר מהשעון. אם אין שעון ביום הזה בכלל: המספר מהאייפון.
- אפשר גם "1 day" במקום 3: כל שליחה מכסה את אתמול והיום. אם עוברים יותר מיומיים בלי שליחה, הימים שביניהם יישארו חסרים.
- היום הראשון בשליחה עלול להיות חתוך באמצע, ולכן הוא לא מחליף מספר גבוה יותר שכבר נשמר.
- דופק מנוחה, שינה ומשקל: Garmin קודם, Apple ממלא רק ימים חסרים.
- כל ערך נבדק מול טווח סביר (למשל דופק 25–150), וערך מחוץ לטווח נזרק.
