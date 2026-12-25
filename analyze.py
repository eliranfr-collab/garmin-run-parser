import sys
from fitparse import FitFile

PACE_THRESHOLD_SEC_PER_KM = 480  # 8:00 דק'/ק"מ
MAX_GAP_SEC = 15                 # סובלנות לעצירה קצרה (רמזור/פנייה)

def main(fit_path: str):
    fitfile = FitFile(fit_path)
    records = []

    for msg in fitfile.get_messages("record"):
        data = {d.name: d.value for d in msg}
        ts = data.get("timestamp")
        dist = data.get("distance")  # מטרים
        hr = data.get("heart_rate")
        if ts is not None and dist is not None:
            records.append((ts, float(dist), hr))

    if len(records) < 2:
        print("אין מספיק נקודות בקובץ.")
        return

    run_dist_m = 0.0
    walk_dist_m = 0.0
    run_hr_values = []

    current_streak_m = 0.0
    best_streak_m = 0.0
    gap_sec = 0.0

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

    print(f"הליכה / חימום:      {walk_dist_m / 1000:.2f} ק\"מ")
    print(f"ריצה נטו (<8:00):    {run_dist_m / 1000:.2f} ק\"מ")
    print(f"רצף ריצה מקסימלי:   {best_streak_m / 1000:.2f} ק\"מ")
    if avg_hr:
        print(f"דופק ממוצע בריצה:   {avg_hr} bpm")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("שימוש: python analyze.py run.fit")
        sys.exit(1)
    main(sys.argv[1])
