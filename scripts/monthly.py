#!/usr/bin/env python3
"""Monthly solar report — reads /stats from the exporter, emails family and posts to ntfy."""
import json, os, smtplib, ssl, sys, urllib.request
from datetime import date, datetime, timedelta
from email.mime.text import MIMEText

STATS_URL = os.environ.get("STATS_URL", "http://127.0.0.1:8099/stats")
TO = [x.strip() for x in os.environ["MONTHLY_TO"].split(",") if x.strip()]
FROM = os.environ.get("FROM", "no-reply@example.com")
NAME = os.environ.get("SITE_NAME", "Solar")
DASH = os.environ.get("DASHBOARD_URL", "")

st = json.loads(urllib.request.urlopen(STATS_URL, timeout=60).read())
if not st.get("enabled"):
    sys.exit("stats not available")
cur, G = st.get("currency") or "", st.get("grid_name") or "Grid"

month = sys.argv[1] if len(sys.argv) > 1 else (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
days = [d for d in st["days"] if d["date"].startswith(month)]
if not days:
    sys.exit(f"no data for {month}")
label = datetime.strptime(month + "-01", "%Y-%m-%d").strftime("%B %Y")


def fmt_day(k):
    return datetime.strptime(k, "%Y-%m-%d").strftime("%a %-d %b")


def dur(s):
    return f"{int(s // 3600)}h {int(s % 3600 // 60)}m" if s >= 3600 else f"{int(s // 60)} min"


pv = sum(d["pv_kwh"] for d in days)
used = sum(d["load_kwh"] for d in days)
grid_h = sum(d["grid_hours"] for d in days)
saved = sum(d["savings"] or 0 for d in days)
best = max(days, key=lambda d: d["pv_kwh"])
full_days = [d for d in days if d["coverage"] >= 0.9]
worst = min(full_days, key=lambda d: d["pv_kwh"]) if full_days else None
cuts = [o for o in st.get("outages", []) if datetime.fromtimestamp(o["start"]).strftime("%Y-%m") == month]
longest = max((o["seconds"] for o in cuts), default=0)
grid_txt = dur(grid_h * 3600) if grid_h else "no power"

rows = [
    ("Solar made", f"{pv:,.1f} kWh"),
    ("Average per day", f"{pv / len(days):,.1f} kWh"),
    ("Home used", f"{used:,.1f} kWh"),
    (f"{G} supplied", grid_txt),
    (f"{G} cuts", f"{len(cuts)}" + (f" (longest {dur(longest)})" if longest else "")),
    ("Best solar day", f"{fmt_day(best['date'])} — {best['pv_kwh']:.1f} kWh"),
]
if worst:
    rows.append(("Weakest solar day", f"{fmt_day(worst['date'])} — {worst['pv_kwh']:.1f} kWh"))
if saved:
    rows.append(("Saved on generator fuel", f"{cur}{saved:,.0f}"))

tr = "".join(
    f'<tr><td style="padding:8px 0;color:#5d7266">{a}</td>'
    f'<td style="padding:8px 0;text-align:right;font-weight:700">{b}</td></tr>' for a, b in rows
)
note = "" if len(days) >= 28 else (
    f'<p style="color:#8a9d91;font-size:12px">Monitoring started part-way through the month — {len(days)} days of data.</p>')
link = (f'<p style="margin-top:18px"><a href="{DASH}" style="color:#15803d;font-weight:700;'
        f'text-decoration:none">Open the dashboard →</a></p>') if DASH else ""
headline = f"The sun made <b>{pv:,.0f} kWh</b>" + (f" and saved about <b>{cur}{saved:,.0f}</b> on fuel" if saved else "") + "."

html = f"""<!doctype html><html><body style="margin:0;background:#f2f6f1;font-family:system-ui,sans-serif;color:#11261a;padding:20px">
<div style="max-width:560px;margin:0 auto;background:#fff;border-radius:18px;overflow:hidden;border:1px solid #e1eae2">
<div style="background:#15803d;color:#fff;padding:22px">
<div style="font-size:12px;letter-spacing:.12em;text-transform:uppercase;opacity:.85">{NAME} · monthly report</div>
<div style="font-size:26px;font-weight:800;margin-top:6px">{label}</div>
<div style="margin-top:8px;font-size:15px">{headline}</div></div>
<div style="padding:18px 22px"><table style="width:100%;border-collapse:collapse;font-size:15px">{tr}</table>{note}{link}</div>
</div></body></html>"""

msg = MIMEText(html, "html", "utf-8")
msg["Subject"], msg["From"], msg["To"] = f"{NAME}: {label} report", FROM, ", ".join(TO)
host = os.environ.get("SMTP_HOST", "email-smtp.us-east-1.amazonaws.com")
with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
    s.starttls(context=ssl.create_default_context())
    s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
    s.sendmail(FROM, TO, msg.as_string())
print(f"emailed {label} report to {TO}")

if os.environ.get("NTFY_URL") and os.environ.get("NTFY_TOPIC"):
    text = (f"Solar made {pv:,.0f} kWh" + (f", saving about {cur}{saved:,.0f} on fuel" if saved else "")
            + f". {G} supplied {grid_txt} with {len(cuts)} cuts. Full report sent by email.")
    body = {"topic": os.environ["NTFY_TOPIC"], "title": f"{label} solar report", "message": text, "tags": ["calendar"]}
    if DASH:
        body["click"] = DASH
    req = urllib.request.Request(os.environ["NTFY_URL"], data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10).read()
    print("posted to ntfy")
