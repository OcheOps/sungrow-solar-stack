#!/usr/bin/env python3
"""
Sungrow iSolarCloud exporter — mobile/web-app path via py-sungrow-isolarcloud.
Exposes :8099/metrics (Prometheus) and :8099/live (JSON for UI).
"""
import asyncio, json, os, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import aiohttp
from py_sungrow_isolarcloud import ISolarCloudClient, GATEWAY_AUTO
from prometheus_client import Gauge, generate_latest, CONTENT_TYPE_LATEST

import insights

USER     = os.environ["ISC_USER"]
PASSWORD = os.environ["ISC_PASSWORD"]
GATEWAY  = os.environ.get("ISC_GATEWAY", GATEWAY_AUTO)   # eu|com|au|hk|cn|in|auto
INTERVAL = int(os.environ.get("SCRAPE_INTERVAL", "60"))
LANG     = os.environ.get("ISC_LANG", "_en_US")


PROM_URL    = os.environ.get("PROM_URL", "").rstrip("/")
BATTERY_KWH = float(os.environ.get("BATTERY_KWH", "0") or 0)


def _prom_range(expr, start, end, step):
    q = urllib.parse.urlencode({"query": expr, "start": start, "end": end, "step": step})
    with urllib.request.urlopen(f"{PROM_URL}/api/v1/query_range?{q}", timeout=10) as r:
        res = json.loads(r.read()).get("data", {}).get("result", [])
    if not res:
        return {}
    return {int(float(t)): float(v) for t, v in res[0]["values"]}


def build_history(hours=26):
    if not PROM_URL:
        return {"enabled": False}
    end = int(time.time())
    start = end - hours * 3600
    step = 300
    exprs = {
        "pv":   "sungrow_pv_power_watts",
        "load": "sungrow_load_power_watts",
        "soc":  "sungrow_battery_soc_percent",
        "grid": "sungrow_grid_frequency_hz",
    }
    data = {k: _prom_range(v, start, end, step) for k, v in exprs.items()}
    ts = sorted(set().union(*[d.keys() for d in data.values()]))
    out = {"enabled": True, "step": step, "t": ts}
    for k, d in data.items():
        out[k] = [d.get(t) for t in ts]
    # grid on/off "since" at 1-minute resolution
    g = _prom_range("sungrow_grid_frequency_hz", start, end, 60)
    out["grid_since"] = None
    out["grid_since_exact"] = False
    if g:
        gts = sorted(g)
        cur = g[gts[-1]] >= 10
        since = gts[0]
        for t in reversed(gts):
            if (g[t] >= 10) != cur:
                out["grid_since_exact"] = True
                break
            since = t
        out["grid_on"] = cur
        out["grid_since"] = since
    return out

STATE = {"last_update": 0, "live": [], "error": None, "gateway": GATEWAY}
LOCK = threading.Lock()

METRICS = {
    "pv_power_w":        Gauge("sungrow_pv_power_watts", "PV array instantaneous power", ["plant"]),
    "load_power_w":      Gauge("sungrow_load_power_watts", "House load instantaneous power", ["plant"]),
    "grid_power_w":      Gauge("sungrow_grid_power_watts", "Grid power (+export / -import)", ["plant"]),
    "battery_power_w":   Gauge("sungrow_battery_power_watts", "Battery power (+discharge / -charge)", ["plant"]),
    "battery_soc_pct":   Gauge("sungrow_battery_soc_percent", "Battery state of charge", ["plant"]),
    "today_energy_kwh":  Gauge("sungrow_today_energy_kwh", "PV energy generated today", ["plant"]),
    "total_energy_kwh":  Gauge("sungrow_total_energy_kwh", "Lifetime PV energy", ["plant"]),
    "grid_import_kwh":   Gauge("sungrow_today_grid_import_kwh", "Grid import today", ["plant"]),
    "grid_export_kwh":   Gauge("sungrow_today_grid_export_kwh", "Grid export today", ["plant"]),
    "grid_frequency_hz": Gauge("sungrow_grid_frequency_hz", "Grid frequency", ["plant"]),
    "temperature_c":     Gauge("sungrow_inverter_temperature_c", "Inverter temperature", ["plant"]),
    "last_success_ts":   Gauge("sungrow_last_scrape_success_timestamp", "Unix ts of last successful cloud fetch"),
}

# Generic catch-all for ALL numeric device points. One series per (plant, device, point).
DEVICE_POINT = Gauge(
    "sungrow_device_point",
    "Raw numeric device point reported by iSolarCloud",
    ["plant", "device", "point", "unit"],
)
_LOGGED_POINT_NAMES = set()


def _v(vu):
    try:
        return float(vu.value) if vu is not None and vu.value is not None else None
    except (TypeError, ValueError):
        return None


def _slug(s):
    import re
    s = (s or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s or "unknown"


async def _device_extras(client, plant_label, ps_id):
    """Dump every numeric device point as sungrow_device_point, opportunistically
    extract grid frequency + inverter temperature, and return a flat {point: {value,unit,device}} dict."""
    freq = temp = None
    points = {}
    try:
        devs = await client.async_get_ps_all_device_list(ps_id)
    except Exception as e:
        print(f"[devices] list failed: {e}", flush=True)
        return None, None, points
    for d in devs or []:
        if getattr(d, "device_type", None) is None:
            continue
        dev_label = _slug(getattr(d, "device_name", None) or getattr(d, "ps_key", "device"))
        try:
            pts = await client.async_get_device_points(d.ps_key, d.device_type)
        except Exception as e:
            print(f"[devices] points failed for {dev_label}: {e}", flush=True)
            continue
        for pt in (pts or {}).values():
            name_raw = getattr(pt, "name", None) or f"pt_{getattr(pt, 'point_id', '?')}"
            unit = (getattr(pt, "unit", None) or "").strip()
            try:
                val = float(pt.value)
            except (TypeError, ValueError, AttributeError):
                continue
            pname = _slug(name_raw)
            DEVICE_POINT.labels(plant=plant_label, device=dev_label, point=pname, unit=unit).set(val)
            points[pname] = {"value": val, "unit": unit, "device": dev_label, "name": name_raw}
            if (plant_label, dev_label, pname) not in _LOGGED_POINT_NAMES:
                _LOGGED_POINT_NAMES.add((plant_label, dev_label, pname))
                print(f"[point] {dev_label}.{pname}={val}{unit}  (raw name: {name_raw!r})", flush=True)
            nl = name_raw.lower()
            if freq is None and "frequency" in nl and "grid" in nl:
                freq = val
            elif temp is None and "temperature" in nl and "inverter" in nl:
                temp = val
            elif temp is None and "internal" in nl and "temperature" in nl:
                temp = val
    return freq, temp, points


async def scrape_once(client):
    plants = await client.async_get_ps_list()
    snaps = []
    for p in plants:
        name = p.ps_name or f"ps_{p.ps_id}"
        flow = await client.async_get_ps_detail_with_ps_type(p.ps_id)

        pv_kw      = _v(flow.pv_power)
        load_kw    = _v(flow.load_power)
        grid_kw    = _v(flow.grid_power)              # +import -export in library
        batt_kw    = _v(flow.battery_power)
        soc        = getattr(flow, "battery_soc", None)
        try: soc = float(soc) if soc is not None else None
        except (TypeError, ValueError): soc = None
        today_kwh  = _v(getattr(flow, "daily_pv_energy", None))
        total_kwh  = _v(getattr(flow, "total_pv_energy", None))
        imp_kwh    = _v(getattr(flow, "daily_grid_import", None))
        exp_kwh    = _v(getattr(flow, "daily_grid_export", None))

        freq, temp, points = await _device_extras(client, name, p.ps_id)

        # UI convention: grid +export / -import. Library: +import / -export. Flip.
        grid_w = (-grid_kw * 1000) if grid_kw is not None else None

        def _set(key, v):
            if v is not None: METRICS[key].labels(plant=name).set(v)
        _set("pv_power_w",       pv_kw   * 1000 if pv_kw   is not None else None)
        _set("load_power_w",     load_kw * 1000 if load_kw is not None else None)
        _set("grid_power_w",     grid_w)
        _set("battery_power_w",  batt_kw * 1000 if batt_kw is not None else None)
        _set("battery_soc_pct",  soc)
        _set("today_energy_kwh", today_kwh)
        _set("total_energy_kwh", total_kwh)
        _set("grid_import_kwh",  imp_kwh)
        _set("grid_export_kwh",  exp_kwh)
        _set("grid_frequency_hz", freq)
        _set("temperature_c",     temp)

        snaps.append({
            "plant": name, "ps_id": p.ps_id,
            "pv_power_w":       (pv_kw   * 1000) if pv_kw   is not None else None,
            "load_power_w":     (load_kw * 1000) if load_kw is not None else None,
            "grid_power_w":     grid_w,
            "battery_power_w":  (batt_kw * 1000) if batt_kw is not None else None,
            "battery_soc_pct":  soc,
            "today_energy_kwh": today_kwh,
            "total_energy_kwh": total_kwh,
            "grid_frequency_hz": freq,
            "temperature_c":     temp,
            "points":            points,
        })
    METRICS["last_success_ts"].set(time.time())
    return snaps


async def scraper_loop():
    while True:
        try:
            async with aiohttp.ClientSession() as session:
                client = ISolarCloudClient(
                    session=session, username=USER, password=PASSWORD,
                    gateway=GATEWAY, lang=LANG,
                )
                await client.async_login()
                with LOCK: STATE["gateway"] = getattr(client, "gateway", GATEWAY)
                print(f"[scraper] login ok, gateway={STATE['gateway']}", flush=True)
                # One session, repeated scrapes until an error forces re-login
                while True:
                    try:
                        snaps = await scrape_once(client)
                        with LOCK:
                            STATE["live"] = snaps
                            STATE["last_update"] = time.time()
                            STATE["error"] = None
                        print(f"[scraper] ok, {len(snaps)} plant(s)", flush=True)
                        if snaps:
                            try:
                                await asyncio.to_thread(insights.NOTIFIER.observe, snaps[0],
                                                        insights.effective_battery_kwh(BATTERY_KWH))
                            except Exception as e:
                                print(f"[notify] observe failed: {e}", flush=True)
                    except Exception as e:
                        print(f"[scraper] scrape error, will re-login: {e}", flush=True)
                        with LOCK: STATE["error"] = f"scrape: {e}"
                        break
                    await asyncio.sleep(INTERVAL)
        except Exception as e:
            with LOCK: STATE["error"] = f"login: {e}"
            print(f"[scraper] login error: {e}", flush=True)
            await asyncio.sleep(30)


def _run_async():
    asyncio.run(scraper_loop())


class H(BaseHTTPRequestHandler):
    def log_message(self, *a, **kw): pass
    def _json(self, code, obj):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path.startswith("/metrics"):
            body = generate_latest()
            self.send_response(200)
            self.send_header("Content-Type", CONTENT_TYPE_LATEST)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)
        elif self.path.startswith("/stats"):
            try:
                payload = insights.cached("stats", 600, insights.build_stats)
            except Exception as e:
                payload = {"enabled": False, "error": str(e)}
            self._json(200, payload)
        elif self.path.startswith("/forecast"):
            try:
                payload = insights.forecast()
            except Exception as e:
                payload = {"enabled": False, "error": str(e)}
            self._json(200, payload)
        elif self.path.startswith("/history"):
            try:
                payload = build_history()
            except Exception as e:
                payload = {"enabled": False, "error": str(e)}
            self._json(200, payload)
        elif self.path.startswith("/live"):
            with LOCK:
                self._json(200, {
                    "last_update": STATE["last_update"],
                    "error": STATE["error"],
                    "gateway": STATE["gateway"],
                    "battery_kwh": insights.effective_battery_kwh(BATTERY_KWH),
                    "live": STATE["live"],
                })
        elif self.path == "/":
            body = b"sungrow-exporter: /metrics /live\n"
            self.send_response(200); self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()


if __name__ == "__main__":
    threading.Thread(target=_run_async, daemon=True).start()
    print(f"sungrow-exporter listening on :8099 gateway={GATEWAY} interval={INTERVAL}s", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8099), H).serve_forever()
