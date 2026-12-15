#!/usr/bin/env python3
"""Daily solar digest — queries Prometheus and emails via SES SMTP."""
import os, smtplib, ssl, urllib.parse, urllib.request, json
from datetime import datetime
from email.mime.text import MIMEText

PROM = os.environ.get("PROM_URL", "http://localhost:9090")
TO   = os.environ["DIGEST_TO"].split(",")
SMTP_HOST = os.environ.get("SMTP_HOST", "email-smtp.us-east-1.amazonaws.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ["SMTP_USER"]
SMTP_PASS = os.environ["SMTP_PASS"]
FROM      = os.environ.get("FROM", "no-reply@example.com")

def q(expr):
    u = f"{PROM}/api/v1/query?query=" + urllib.parse.quote(expr)
    with urllib.request.urlopen(u, timeout=10) as r:
        j = json.loads(r.read())
    res = j.get("data", {}).get("result", [])
    if not res: return None
    try: return float(res[0]["value"][1])
    except (KeyError, IndexError, ValueError): return None

def fmt(v, d=1, suffix=""):
    return "—" if v is None else f"{v:,.{d}f}{suffix}"

# Current snapshot
pv       = q("sungrow_pv_power_watts") or 0
load     = q("sungrow_load_power_watts") or 0
soc      = q("sungrow_battery_soc_percent")
grid     = q("sungrow_grid_power_watts") or 0
freq     = q("sungrow_grid_frequency_hz")
temp     = q("sungrow_inverter_temperature_c")

# Daily totals (today, as reported by inverter)
pv_today    = q("sungrow_today_energy_kwh")
imp_today   = q("sungrow_today_grid_import_kwh")
exp_today   = q("sungrow_today_grid_export_kwh")
bchg_today  = q("sungrow_device_point{point=\"battery_charge_today\"}")
bdis_today  = q("sungrow_device_point{point=\"battery_discharge_today\"}")
total       = q("sungrow_total_energy_kwh")

# Today max/avg load from Prom range (over last 14h)
load_max_14h = q("max_over_time(sungrow_load_power_watts[14h])")
load_avg_14h = q("avg_over_time(sungrow_load_power_watts[14h])")
pv_max_14h   = q("max_over_time(sungrow_pv_power_watts[14h])")

# Grid uptime % last 14h (freq > 10 = on)
on_frac = q("avg_over_time((sungrow_grid_frequency_hz > bool 10)[14h:5m])")
grid_uptime_pct = (on_frac * 100) if on_frac is not None else None

# Count GridOutage transitions last 24h
outages = q("changes((sungrow_grid_frequency_hz < bool 10)[24h:1m])")

grid_state = "ON" if (freq is not None and freq >= 10) else "OFF"
soc_color  = "#22c55e" if soc is None or soc >= 30 else ("#f97316" if soc >= 15 else "#ef4444")

_dt1 = datetime.now().strftime("%A, %d %B %Y · %H:%M")
_dt2 = datetime.now().strftime("%d %b")
_dashboard = os.environ.get("DASHBOARD_URL", "")
_grafana = os.environ.get("GRAFANA_URL", "")
html = f"""<!doctype html>
<html><body style="font-family:system-ui,sans-serif;background:#f6f8fb;margin:0;padding:20px;color:#0b1220">
<div style="max-width:620px;margin:0 auto;background:#fff;border-radius:14px;padding:22px;border:1px solid #e1e8f0">
  <h1 style="margin:0 0 4px;font-size:20px">Oche Solar · Daily digest</h1>
  <div style="color:#5a6b83;font-size:13px;margin-bottom:18px">{datetime.now().strftime("%A, %d %B %Y · %H:%M")}</div>

  <h2 style="font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:#5a6b83;margin:18px 0 8px">Today</h2>
  <table style="width:100%;border-collapse:collapse;font-size:14px">
    <tr><td style="padding:6px 0">PV generated</td><td style="text-align:right;font-weight:600">{fmt(pv_today,2," kWh")}</td></tr>
    <tr><td style="padding:6px 0">Battery charged</td><td style="text-align:right;font-weight:600">{fmt(bchg_today,2," kWh")}</td></tr>
    <tr><td style="padding:6px 0">Battery discharged</td><td style="text-align:right;font-weight:600">{fmt(bdis_today,2," kWh")}</td></tr>
    <tr><td style="padding:6px 0">Grid import</td><td style="text-align:right;font-weight:600">{fmt(imp_today,2," kWh")}</td></tr>
    <tr><td style="padding:6px 0">Grid export</td><td style="text-align:right;font-weight:600">{fmt(exp_today,2," kWh")}</td></tr>
    <tr><td style="padding:6px 0;color:#5a6b83">Peak PV output</td><td style="text-align:right">{fmt(pv_max_14h,0," W")}</td></tr>
    <tr><td style="padding:6px 0;color:#5a6b83">Peak load</td><td style="text-align:right">{fmt(load_max_14h,0," W")}</td></tr>
    <tr><td style="padding:6px 0;color:#5a6b83">Average load</td><td style="text-align:right">{fmt(load_avg_14h,0," W")}</td></tr>
  </table>

  <h2 style="font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:#5a6b83;margin:18px 0 8px">Grid (last 24h)</h2>
  <table style="width:100%;border-collapse:collapse;font-size:14px">
    <tr><td style="padding:6px 0">Current state</td><td style="text-align:right;font-weight:600;color:{"#22c55e" if grid_state=="ON" else "#ef4444"}">{grid_state}</td></tr>
    <tr><td style="padding:6px 0">Uptime (last 14h)</td><td style="text-align:right;font-weight:600">{fmt(grid_uptime_pct,1," %")}</td></tr>
    <tr><td style="padding:6px 0">Outage transitions</td><td style="text-align:right;font-weight:600">{fmt(outages,0)}</td></tr>
  </table>

  <h2 style="font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:#5a6b83;margin:18px 0 8px">Right now</h2>
  <table style="width:100%;border-collapse:collapse;font-size:14px">
    <tr><td style="padding:6px 0">Battery SoC</td><td style="text-align:right;font-weight:700;color:{soc_color}">{fmt(soc,1," %")}</td></tr>
    <tr><td style="padding:6px 0">Inverter temp</td><td style="text-align:right">{fmt(temp,1," °C")}</td></tr>
  </table>

  <p style="margin-top:22px"><a href="{_dashboard}" style="color:#f5a524;text-decoration:none;font-weight:600">open dashboard →</a></p>
  <p style="color:#8c9bb0;font-size:11px;margin-top:20px">Lifetime PV: {fmt(total,1," kWh")} · digest from ochehomelab</p>
</div></body></html>"""

msg = MIMEText(html, "html", "utf-8")
msg["Subject"] = f"[Solar] Daily digest · {_dt2}"
msg["From"]    = FROM
msg["To"]      = ", ".join(TO)

ctx = ssl.create_default_context()
with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as s:
    s.ehlo(); s.starttls(context=ctx); s.ehlo()
    s.login(SMTP_USER, SMTP_PASS)
    s.sendmail(FROM, TO, msg.as_string())
print(f"sent digest to {TO}")
