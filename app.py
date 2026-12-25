import base64
import csv
import io
from collections import deque
import requests
import streamlit as st
from fitparse import FitFile

PACE_THRESHOLD_SEC_PER_KM = 480  # 8:00 דק'/ק"מ
MAX_GAP_SEC = 15                 # סובלנות לעצירה קצרה (רמזור/פנייה)
MAX_REALISTIC_SPEED_MPS = 9.0    # סינון קפיצות GPS לא סבירות
PEAK_WINDOW_SEC = 5.0            # חלון ממוצע למהירות שיא (מונע קפיצות של שנייה)

GITHUB_REPO = "eliranfr-collab/garmin-run-parser"
HISTORY_PATH = "history.csv"
FIELDNAMES = [
    "date",
    "filename",
    "run_km",
    "walk_km",
    "best_streak_km",
    "avg_hr",
    "max_speed_kmh",
    "best_pace",
]


def format_pace(sec_per_km):
    if sec_per_km is None or sec_per_km <= 0:
        return "--:--"
    minutes = int(sec_per_km // 60)
    seconds = int(round(sec_per_km % 60))
    if seconds == 60:
        minutes += 1
        seconds = 0
    return f"{minutes}:{seconds:02d}"


def analyze_fit(uploaded_file):
    fitfile = FitFile(uploaded_file)
    records = []

    for msg in fitfile.get_messages("record"):
        data = {d.name: d.value for d in msg}
        ts = data.get("timestamp")
        dist = data.get("distance")
        hr = data.get("heart_rate")
        if ts is not None and dist is not None:
            records.append((ts, float(dist), hr))

    if len(records) < 2:
        return None

    run_dist_m = 0.0
    walk_dist_m = 0.0
    run_hr_values = []
    current_streak_m = 0.0
    best_streak_m = 0.0
    gap_sec = 0.0
    max_speed_mps = 0.0
    speed_window = deque()  # (timestamp, dd, dt)

    for i in range(1, len(records)):
        t0, d0, _ = records[i - 1]
        t1, d1, hr1 = records[i]
        dt = (t1 - t0).total_seconds()
        dd = max(0.0, d1 - d0)

        if dt <= 0 or dd == 0:
            gap_sec += max(0.0, dt)
            if gap_sec > MAX_GAP_SEC:
                current_streak_m = 0.0
            continue

        inst_speed_mps = dd / dt
        if inst_speed_mps <= MAX_REALISTIC_SPEED_MPS:
            speed_window.append((t1, dd, dt))
            while speed_window and (t1 - speed_window[0][0]).total_seconds() > PEAK_WINDOW_SEC:
                speed_window.popleft()

            win_dist = sum(x[1] for x in speed_window)
            win_dt = sum(x[2] for x in speed_window)
            if win_dt >= 3.0:
                win_speed_mps = win_dist / win_dt
                if win_speed_mps > max_speed_mps:
                    max_speed_mps = win_speed_mps

        pace_sec_per_km = dt / (dd / 1000.0)
        is_run = pace_sec_per_km < PACE_THRESHOLD_SEC_PER_KM

        if is_run:
            run_dist_m += dd
            current_streak_m += dd
            gap_sec = 0.0
            if hr1 is not None:
                run_hr_values.append(hr1)
            if current_streak_m > best_streak_m:
                best_streak_m = current_streak_m
        else:
            walk_dist_m += dd
            gap_sec += dt
            if gap_sec > MAX_GAP_SEC:
                current_streak_m = 0.0

    avg_hr = round(sum(run_hr_values) / len(run_hr_values)) if run_hr_values else None
    max_speed_kmh = max_speed_mps * 3.6 if max_speed_mps > 0 else 0.0
    best_pace_sec = (1000.0 / max_speed_mps) if max_speed_mps > 0 else None
    activity_date = records[0][0].strftime("%Y-%m-%d")

    return {
        "date": activity_date,
        "walk_km": walk_dist_m / 1000.0,
        "run_km": run_dist_m / 1000.0,
        "best_streak_km": best_streak_m / 1000.0,
        "avg_hr": avg_hr,
        "max_speed_kmh": max_speed_kmh,
        "best_pace_str": format_pace(best_pace_sec),
    }


def github_headers():
    token = st.secrets.get("GITHUB_TOKEN")
    if not token:
        return None
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }


def load_history():
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{HISTORY_PATH}"
    headers = github_headers() or {}
    r = requests.get(url, headers=headers, timeout=10)
    if r.status_code != 200:
        return [], None
    data = r.json()
    content = base64.b64decode(data["content"]).decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(content)))
    numeric_float_fields = ["run_km", "walk_km", "best_streak_km", "max_speed_kmh"]
    for row in rows:
        for field in numeric_float_fields:
            val = row.get(field)
            if val not in (None, ""):
                row[field] = float(val)
        hr_val = row.get("avg_hr")
        if hr_val not in (None, ""):
            row["avg_hr"] = int(hr_val)

    rows.sort(key=lambda r: r.get("date", ""), reverse=True)
    return rows, data["sha"]


def save_to_history(new_row):
    headers = github_headers()
    if not headers:
        return False, "חסר GITHUB_TOKEN ב-Streamlit Secrets."

    rows, sha = load_history()
    if any(r.get("filename") == new_row["filename"] for r in rows):
        return False, "הקובץ הזה כבר שמור בהיסטוריה."

    rows.append(new_row)
    rows.sort(key=lambda r: r.get("date", ""))

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDNAMES)
    writer.writeheader()
    writer.writerows(rows)

    encoded = base64.b64encode(buf.getvalue().encode("utf-8")).decode("utf-8")
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{HISTORY_PATH}"
    payload = {
        "message": f"Add workout {new_row['date']} ({new_row['filename']})",
        "content": encoded,
    }
    if sha:
        payload["sha"] = sha

    r = requests.put(url, headers=headers, json=payload, timeout=10)
    if r.status_code in (200, 201):
        return True, "נשמר בהיסטוריה ב-GitHub!"
    return False, f"שגיאת שמירה ({r.status_code})."


st.set_page_config(page_title="Garmin Run Parser", page_icon="🏃", layout="wide")
st.title("🏃 ניתוח אימוני Garmin (FIT)")
st.write("העלה קובץ `.fit` כדי לבודד את מקטעי הריצה (< 8:00 דק'/ק\"מ) מתוך ההליכה.")

uploaded = st.file_uploader("בחר או גרור קובץ FIT", type=["fit"])

if uploaded is not None:
    result = analyze_fit(uploaded)
    if result is None:
        st.warning("אין מספיק נקודות בקובץ.")
    else:
        col1, col2 = st.columns(2)
        col1.metric("ריצה נטו (<8:00)", f"{result['run_km']:.2f} ק\"מ")
        col2.metric("הליכה / חימום", f"{result['walk_km']:.2f} ק\"מ")

        col3, col4 = st.columns(2)
        col3.metric("רצף ריצה מקסימלי", f"{result['best_streak_km']:.2f} ק\"מ")
        if result["avg_hr"] is not None:
            col4.metric("דופק ממוצע בריצה", f"{result['avg_hr']} bpm")

        col5, col6 = st.columns(2)
        col5.metric("מהירות מקסימלית", f"{result['max_speed_kmh']:.2f} קמ\"ש")
        col6.metric("קצב שיא", f"{result['best_pace_str']} דק'/ק\"מ")

        if st.button("💾 שמור אימון בהיסטוריה"):
            new_row = {
                "date": result["date"],
                "filename": uploaded.name,
                "run_km": f"{result['run_km']:.2f}",
                "walk_km": f"{result['walk_km']:.2f}",
                "best_streak_km": f"{result['best_streak_km']:.2f}",
                "avg_hr": result["avg_hr"] if result["avg_hr"] is not None else "",
                "max_speed_kmh": f"{result['max_speed_kmh']:.2f}",
                "best_pace": result["best_pace_str"],
            }
            ok, msg = save_to_history(new_row)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.info(msg)

st.divider()
st.subheader("📈 היסטוריית אימונים")
history_rows, _ = load_history()
if history_rows:
    st.dataframe(
        history_rows,
        width="stretch",
        hide_index=True,
        height=400,
        column_order=[
            "date",
            "run_km",
            "walk_km",
            "best_streak_km",
            "avg_hr",
            "max_speed_kmh",
            "best_pace",
        ],
        column_config={
            "date": st.column_config.TextColumn("תאריך"),
            "run_km": st.column_config.NumberColumn("ריצה (ק\"מ)", format="%.2f"),
            "walk_km": st.column_config.NumberColumn("הליכה (ק\"מ)", format="%.2f"),
            "best_streak_km": st.column_config.NumberColumn("רצף ריצה מקסימלי (ק\"מ)", format="%.2f"),
            "avg_hr": st.column_config.NumberColumn("דופק ממוצע", format="%d"),
            "max_speed_kmh": st.column_config.NumberColumn("מהירות שיא (קמ\"ש)", format="%.2f"),
            "best_pace": st.column_config.TextColumn("קצב שיא"),
        },
    )
else:
    st.caption("עדיין לא נשמרו אימונים. העלה קובץ FIT ולחץ על 'שמור אימון בהיסטוריה'.")
