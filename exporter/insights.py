"""History stats, solar forecast and family push notifications for the Sungrow exporter."""
import json, os, statistics, threading, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

PROM_URL      = os.environ.get("PROM_URL", "").rstrip("/")
OFFSET_H      = float(os.environ.get("UTC_OFFSET_HOURS", "0") or 0)
TZ            = timezone(timedelta(hours=OFFSET_H))
LAT           = os.environ.get("LAT", "")
LON           = os.environ.get("LON", "")
GEN_COST      = float(os.environ.get("GEN_COST_PER_KWH", "0") or 0)
CURRENCY      = os.environ.get("CURRENCY_SYMBOL", "")
NAMEPLATE_KWH = float(os.environ.get("BATTERY_NAMEPLATE_KWH", "0") or 0)
RESERVE_SOC   = float(os.environ.get("RESERVE_SOC", "10") or 10)
GRID_NAME     = os.environ.get("GRID_NAME", "Grid")
NTFY_URL      = os.environ.get("NTFY_URL", "").rstrip("/")
NTFY_TOPIC    = os.environ.get("NTFY_TOPIC", "")
DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "")
HISTORY_DAYS  = int(os.environ.get("HISTORY_DAYS", "45"))

_cache, _cache_lock = {}, threading.Lock()


def cached(key, ttl, fn):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (time.time(), val)
    return val


def prom_range(expr, start, end, step):
    """query_range split into chunks under Prometheus' 11k-points-per-series limit."""
    out, s = {}, int(start)
    while s < end:
        e = min(int(end), s + step * 10000)
        q = urllib.parse.urlencode({"query": expr, "start": s, "end": e, "step": step})
        with urllib.request.urlopen(f"{PROM_URL}/api/v1/query_range?{q}", timeout=30) as r:
            res = json.loads(r.read()).get("data", {}).get("result", [])
        if res:
            for t, v in res[0]["values"]:
                out[int(float(t))] = float(v)
        s = e + step
    return out


def day_key(t):
    return datetime.fromtimestamp(t, TZ).date().isoformat()


def secs_since_midnight(t):
    return (t + OFFSET_H * 3600) % 86400


def local_midnight(days_ago=0):
    d = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    return int(d.timestamp())


def fmt_dur(sec):
    sec = max(0, int(sec))
    h, m = sec // 3600, round((sec % 3600) / 60)
    if m == 60:
        h, m = h + 1, 0
    if h == 0:
        return f"{m} min"
    return f"{h}h {m}m" if m else f"{h}h"


def fmt_money(v):
    return f"{CURRENCY}{v:,.0f}"


# ─────────────────────────── daily stats + outage log ───────────────────────────

def build_stats():
    if not PROM_URL:
        return {"enabled": False}
    now = int(time.time())
    start = local_midnight(HISTORY_DAYS - 1)
    step = 300
    s = {
        "pv":   prom_range("sungrow_today_energy_kwh", start, now, step),
        "chg":  prom_range('sungrow_device_point{point="battery_charge_today"}', start, now, step),
        "dis":  prom_range('sungrow_device_point{point="battery_discharge_today"}', start, now, step),
        "load": prom_range("sungrow_load_power_watts", start, now, step),
        "grid": prom_range("sungrow_grid_frequency_hz", start, now, step),
    }
    days = {}

    def day(t):
        k = day_key(t)
        return days.setdefault(k, {"date": k, "samples": 0, "pv_kwh": 0.0, "load_kwh": 0.0,
                                   "grid_hours": 0.0, "chg_kwh": 0.0, "dis_kwh": 0.0})

    # inverter "today" counters: skip the first 30 min after midnight so a late cloud reset can't leak yesterday's total
    for key, field in (("pv", "pv_kwh"), ("chg", "chg_kwh"), ("dis", "dis_kwh")):
        for t, v in s[key].items():
            if secs_since_midnight(t) >= 1800:
                d = day(t)
                d[field] = max(d[field], v)
    for t, v in s["load"].items():
        d = day(t)
        d["load_kwh"] += v * step / 3600 / 1000
        d["samples"] += 1
    for t, v in s["grid"].items():
        if v >= 10:
            day(t)["grid_hours"] += step / 3600

    today = day_key(now)
    out_days = []
    for k in sorted(days):
        d = days[k]
        expected = 288 if k != today else max(1, secs_since_midnight(now) // step)
        d["coverage"] = round(min(1.0, d["samples"] / expected), 2)
        d["savings"] = round(d["pv_kwh"] * GEN_COST) if GEN_COST else None
        for f in ("pv_kwh", "load_kwh", "grid_hours", "chg_kwh", "dis_kwh"):
            d[f] = round(d[f], 2)
        del d["samples"]
        out_days.append(d)

    return {
        "enabled": True,
        "generated": now,
        "grid_name": GRID_NAME,
        "currency": CURRENCY,
        "gen_cost_per_kwh": GEN_COST or None,
        "days": out_days,
        "outages": build_outages(now),
        "battery": battery_capacity(),
        "ntfy": {"server": NTFY_URL, "topic": NTFY_TOPIC} if NTFY_URL and NTFY_TOPIC else None,
    }


def build_outages(now, days=30, min_secs=120):
    g = prom_range("sungrow_grid_frequency_hz", now - days * 86400, now, 60)
    outages, off_start, start_known, prev_on = [], None, False, None
    for t in sorted(g):
        on = g[t] >= 10
        if prev_on is None:
            if not on:
                off_start, start_known = t, False
        elif prev_on and not on:
            off_start, start_known = t, True
        elif not prev_on and on and off_start is not None:
            outages.append({"start": off_start, "end": t, "seconds": t - off_start, "start_known": start_known})
            off_start = None
        prev_on = on
    if off_start is not None:
        outages.append({"start": off_start, "end": None, "seconds": now - off_start, "start_known": start_known})
    outages = [o for o in outages if o["seconds"] >= min_secs or o["end"] is None]
    return sorted(outages, key=lambda o: o["start"], reverse=True)[:100]


# ─────────────────────────── battery usable capacity ───────────────────────────

def _battery_capacity():
    if not PROM_URL:
        return None
    now = int(time.time())
    start = now - 14 * 86400
    soc = prom_range("sungrow_battery_soc_percent", start, now, 60)
    chg = prom_range('sungrow_device_point{point="battery_charging_power"}', start, now, 60)
    dis = prom_range('sungrow_device_point{point="battery_discharging_power"}', start, now, 60)
    ts = sorted(t for t in soc if t in chg and t in dis)
    by_day = {}
    for a in range(0, len(ts), 15):
        e = 0.0
        for b in range(a + 1, len(ts)):
            if ts[b] - ts[b - 1] > 300 or not (dis[ts[b]] > 50 and chg[ts[b]] < 5):
                break
            e += dis[ts[b]] * (ts[b] - ts[b - 1]) / 3600
            dsoc = soc[ts[a]] - soc[ts[b]]
            if dsoc >= 10 and soc[ts[a]] < 99:
                by_day.setdefault(day_key(ts[a]), []).append(e / dsoc * 100 / 1000)
                break
    daily = [{"date": k, "kwh": round(statistics.median(v), 2), "n": len(v)} for k, v in sorted(by_day.items())]
    recent = [x for k, v in by_day.items() if k >= day_key(now - 7 * 86400) for x in v]
    return {
        "effective_kwh": round(statistics.median(recent), 2) if len(recent) >= 5 else None,
        "nameplate_kwh": NAMEPLATE_KWH or None,
        "daily": daily,
    }


def battery_capacity():
    return cached("battery", 3600, _battery_capacity)


def effective_battery_kwh(default):
    try:
        b = battery_capacity()
        if b and b.get("effective_kwh"):
            return b["effective_kwh"]
    except Exception as e:
        print(f"[insights] battery estimate failed: {e}", flush=True)
    return default or None


# ─────────────────────────── solar forecast (Open-Meteo) ───────────────────────────

def wmo(code):
    if code is None:
        return "Unknown", "cloudy"
    c = int(code)
    if c == 0:
        return "Clear and sunny", "sunny"
    if c == 1:
        return "Mostly sunny", "sunny"
    if c == 2:
        return "Partly cloudy", "partly"
    if c in (3, 45, 48):
        return "Cloudy", "cloudy"
    if 51 <= c <= 67 or 80 <= c <= 82:
        return "Rain", "rain"
    if c >= 95:
        return "Thunderstorms", "storm"
    return "Cloudy", "cloudy"


def _forecast():
    if not (LAT and LON):
        return {"enabled": False}
    q = urllib.parse.urlencode({
        "latitude": LAT, "longitude": LON, "timezone": "auto", "past_days": 14, "forecast_days": 3,
        "daily": "shortwave_radiation_sum,weather_code,precipitation_probability_max,sunrise,sunset",
    })
    with urllib.request.urlopen(f"https://api.open-meteo.com/v1/forecast?{q}", timeout=20) as r:
        daily = json.loads(r.read())["daily"]
    stats = cached("stats", 600, build_stats)
    by_day = {d["date"]: d for d in stats.get("days", [])} if stats.get("enabled") else {}
    today = day_key(time.time())

    ratios, typical = [], []
    for i, day in enumerate(daily["time"]):
        d, rad = by_day.get(day), daily["shortwave_radiation_sum"][i]
        if day < today and d and d["coverage"] >= 0.9 and d["pv_kwh"] > 0.2:
            typical.append(d["pv_kwh"])
            if rad:
                ratios.append(d["pv_kwh"] / rad)
    factor = statistics.median(ratios) if ratios else None
    typ = statistics.median(typical) if typical else None

    out = []
    for i, day in enumerate(daily["time"]):
        if day < today:
            continue
        rad = daily["shortwave_radiation_sum"][i]
        label, kind = wmo(daily["weather_code"][i])
        rain = daily["precipitation_probability_max"][i]
        if kind in ("rain", "storm") and rain is not None and rain < 50:
            label, kind = ("Sun with a chance of rain" if kind == "rain" else "Sun with a chance of storms"), "partly"
        exp = round(rad * factor, 1) if factor and rad is not None else None
        ratio = exp / typ if exp is not None and typ else None
        if ratio is not None:
            verdict = ("great" if ratio >= 1.1 else "normal" if ratio >= 0.8 else "weak")
        else:
            verdict = {"sunny": "great", "partly": "normal"}.get(kind, "weak")
        out.append({
            "date": day, "label": label, "kind": kind, "radiation_mj": rad,
            "rain_pct": rain,
            "sunrise": daily["sunrise"][i], "sunset": daily["sunset"][i],
            "expected_kwh": exp, "verdict": verdict,
        })
    return {"enabled": True, "calibration_days": len(ratios), "typical_kwh": round(typ, 1) if typ else None, "days": out}


def forecast():
    return cached("forecast", 3600, _forecast)


VERDICT_TEXT = {
    "great":  "Great solar day — good for laundry, ironing or pumping water in the afternoon.",
    "normal": "Normal solar day.",
    "weak":   "Weak sun expected — go easy on heavy appliances.",
}


# ─────────────────────────── family push notifications (ntfy) ───────────────────────────

class Notifier:
    def __init__(self):
        self.enabled = bool(NTFY_URL and NTFY_TOPIC)
        self.started = False
        self.grid_on, self.cand, self.cand_n = None, None, 0
        self.off_since = None
        self.armed = {}
        self.full_armed = True
        self.sent = set()

    def send(self, title, message, tags=(), priority=3):
        body = {"topic": NTFY_TOPIC, "title": title, "message": message, "tags": list(tags), "priority": priority}
        if DASHBOARD_URL:
            body["click"] = DASHBOARD_URL
        req = urllib.request.Request(NTFY_URL, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=10).read()
            print(f"[notify] {title}", flush=True)
        except Exception as e:
            print(f"[notify] failed: {e}", flush=True)

    def _time_left(self, soc, dis, kwh):
        if soc is None or dis <= 20 or not kwh:
            return ""
        return f", about {fmt_dur(max(0, soc - RESERVE_SOC) / 100 * kwh * 1000 / dis * 3600)} left at current use"

    def observe(self, snap, battery_kwh):
        if not self.enabled or not snap:
            return
        pts = snap.get("points") or {}
        soc = snap.get("battery_soc_pct")
        pv = snap.get("pv_power_w") or 0
        dis = (pts.get("battery_discharging_power") or {}).get("value") or 0
        f = snap.get("grid_frequency_hz")
        on = f is not None and f >= 10
        now = time.time()
        lt = datetime.now(TZ)

        if not self.started:
            self.started = True
            self.grid_on = on
            if soc is not None:
                self.armed = {40: soc > 40, 20: soc > 20}
                self.full_armed = soc < 99
            return

        # grid transitions, debounced over two scrapes
        if on != self.grid_on:
            self.cand_n = self.cand_n + 1 if self.cand == on else 1
            self.cand = on
            if self.cand_n >= 2:
                self.grid_on, self.cand = on, None
                if on:
                    msg = f"Power came back at {lt.strftime('%-I:%M %p')}."
                    if self.off_since:
                        msg += f" It was off for {fmt_dur(now - self.off_since)}."
                    self.send(f"{GRID_NAME} is back", msg, tags=["bulb"], priority=3)
                    self.off_since = None
                else:
                    soc_txt = f" ({soc:.0f}%" + self._time_left(soc, dis, battery_kwh) + ")" if soc is not None else ""
                    self.send(f"{GRID_NAME} has gone off", f"We're running on battery now{soc_txt}.",
                              tags=["electric_plug"], priority=3)
                    self.off_since = now
        else:
            self.cand, self.cand_n = None, 0

        # battery thresholds (only while discharging)
        if soc is not None:
            for th, title, msg, prio in (
                (40, "Battery at 40%", "Go easy on heavy appliances (iron, kettle, AC).", 3),
                (20, "Battery low (20%)", "Essentials only — lights, fans and phone charging.", 4),
            ):
                if self.armed.get(th) and soc <= th and dis > 20:
                    self.send(title, msg + self._time_left(soc, dis, battery_kwh).replace(", about", " About", 1) + ("." if dis > 20 and battery_kwh else ""),
                              tags=["battery"], priority=prio)
                    self.armed[th] = False
                elif soc >= th + 10:
                    self.armed[th] = True
            if self.full_armed and soc >= 99 and pv > 300:
                self.send("Battery is full", "The sun is still shining — good time for laundry, ironing or pumping water.",
                          tags=["sunny"], priority=2)
                self.full_armed = False
            elif soc < 90:
                self.full_armed = True

        # morning outlook at 07:00, evening summary at 21:00 (local)
        today = lt.date().isoformat()
        if lt.hour == 7 and ("morning", today) not in self.sent:
            self.sent.add(("morning", today))
            try:
                fc = forecast()
                d = next((x for x in fc.get("days", []) if x["date"] == today), None)
                if d:
                    exp = f" Expect about {d['expected_kwh']} kWh of solar." if d["expected_kwh"] is not None else ""
                    tag = {"sunny": "sunny", "partly": "partly_sunny", "cloudy": "cloud", "rain": "cloud_with_rain",
                           "storm": "cloud_with_lightning_and_rain"}[d["kind"]]
                    self.send("Today's solar outlook", f"{d['label']} today.{exp} {VERDICT_TEXT[d['verdict']]}",
                              tags=[tag], priority=2)
            except Exception as e:
                print(f"[notify] morning failed: {e}", flush=True)
        if lt.hour == 21 and ("evening", today) not in self.sent:
            self.sent.add(("evening", today))
            try:
                st = cached("stats", 0, build_stats)
                d = next((x for x in st.get("days", []) if x["date"] == today), None)
                if d:
                    save = f" (saved about {fmt_money(d['savings'])} on fuel)" if d.get("savings") else ""
                    grid = fmt_dur(d["grid_hours"] * 3600) if d["grid_hours"] else "no power"
                    bat = f" Battery is at {soc:.0f}%." if soc is not None else ""
                    self.send("Today's power summary",
                              f"Solar made {d['pv_kwh']:.1f} kWh{save}. {GRID_NAME} supplied {grid}.{bat}",
                              tags=["bar_chart"], priority=2)
            except Exception as e:
                print(f"[notify] evening failed: {e}", flush=True)


NOTIFIER = Notifier()
