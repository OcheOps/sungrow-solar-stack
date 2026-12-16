# sungrow-solar-stack

A self-hosted, cloud-free dashboard, metrics store, and alerting system for **Sungrow solar installations**. Uses your regular iSolarCloud login — no inverter-side changes, no RS485 adapter, no developer-account approval. Works with any Sungrow inverter that reports to iSolarCloud (including EMS-class dongles that expose zero local API).

| | |
|---|---|
| **Family dashboard** | Phone-first page in plain language: "Running on battery · about 9h left", a "Can we use heavy appliances?" traffic light, grid on/off with "since when", today's chart, animated power-flow diagram. Installable on the home screen. Tech readings tucked behind a fold. |
| **Forecast** | Today/tomorrow solar outlook from Open-Meteo (free, no key), auto-calibrated against what your panels actually produced. |
| **History** | Past 7/30 days of solar and grid hours, a log of every grid outage with duration, and fuel money saved vs a generator. |
| **Battery capacity** | Measures real usable kWh from discharge history and uses it for the "time left" estimate; trend shown vs nameplate. |
| **Push alerts** | Via [ntfy](https://ntfy.sh) (free, no phone number): grid off / back, battery 40% / 20%, battery full while sunny, 7am outlook, 9pm summary. |
| **Metrics** | 50+ Prometheus series per plant: power, SoC, voltages/currents, per-MPPT, BMS limits, lifetime energy, temps. |
| **Grafana** | Ready-made dashboard JSON with power-flow timeseries, battery deep-dive, daily charge/discharge, and a filterable all-points table. |
| **Alerts** | Prometheus rules + Alertmanager templates for: exporter down, battery low/critical, inverter hot, grid outage (and resolve), PV not woken up by morning. Email delivery via any SMTP provider. |
| **Daily digest** | Cron script emails a per-day summary: PV generated, charge/discharge, grid import/export, outage count, uptime. |
| **Monthly report** | Email + push on the 1st: solar total, best/worst day, grid hours, outages, money saved. |

## Screenshot

_Add your own screenshot to `docs/` and link it here._

## Why this exists

The Sungrow EMS-class WiFi dongle only talks upstream to iSolarCloud over a proprietary TLS tunnel — no Modbus, no local HTTP, no WebSocket. The official app is buggy and lacks alerting, history, and automation hooks. OpenAPI access needs an approved developer account that takes 2-7 days.

This stack goes around all that: `py-sungrow-isolarcloud` implements the same AES+RSA handshake the iSolarCloud *web app* uses, so we read your live data with just your app login.

## Quick start

```bash
git clone https://github.com/OcheOps/sungrow-solar-stack.git
cd sungrow-solar-stack
cp .env.example .env
$EDITOR .env            # set ISC_USER, ISC_PASSWORD, ISC_GATEWAY, UI_BIND
docker compose up -d

# verify
docker logs -f sungrow-exporter   # look for "[scraper] ok, 1 plant(s)"
curl http://localhost:8099/live   # JSON snapshot
open http://localhost:8099        # UI
```

**Which `ISC_GATEWAY`?** Start with `auto`; if you see `Login succeeded without token or user_id`, pin it. International/Nigeria/EMEA → usually `hk`. See [docs/troubleshooting.md](docs/troubleshooting.md).

## Personalising the dashboard

Edit the `CFG` line near the top of the `<script>` in `ui/index.html`:

```js
const CFG = { siteName: "Home Solar", gridName: "Grid", reserveSoc: 10, grafanaUrl: "" };
```

`gridName` is whatever your household calls mains power — it's used throughout the page ("Grid is back", "NEPA is off", "Eskom is on"…). Set the matching `GRID_NAME` in `.env` for push notifications.

## Prerequisites

- Docker + Docker Compose v2
- A Sungrow inverter that reports to iSolarCloud
- Your iSolarCloud **app** login (email + password; not a developer appkey)
- (Optional for alerts) An SMTP relay — AWS SES, Mailgun, Resend, Postmark, Gmail app-password, anything

## Prometheus + Grafana + Alertmanager integration

**Prometheus:** add to your `prometheus.yml`:

```yaml
scrape_configs:
  - job_name: sungrow
    scrape_interval: 60s
    static_configs:
      - targets: ['sungrow-exporter:8099']   # or host:port if not on same docker network
```

Add alerts: copy `prometheus/sungrow-alerts.yml` into your Prometheus `rule_files` dir and reload.

**Grafana:** Dashboards → Import → upload `grafana/sungrow-solar.json` → pick your Prometheus datasource → done.

**Alertmanager:** see `alertmanager/alertmanager.yml.example`. Keep SMTP password in `alertmanager/secrets.d/smtp.pass` (gitignored).

**Monthly report:** add `MONTHLY_TO` etc. to `scripts/digest.env` (see the example) and cron `scripts/monthly.py` for the 1st of the month.

**Daily digest:** `cp scripts/digest.env.example scripts/digest.env`, fill it in, then cron:

```cron
0 22 * * * set -a; . /path/to/sungrow-solar-stack/scripts/digest.env; set +a; /usr/bin/python3 /path/to/sungrow-solar-stack/scripts/digest.py
```

## Architecture

See [docs/architecture.md](docs/architecture.md) for the full diagram and metric reference.

## Alerting reference

See [docs/alerts.md](docs/alerts.md) for the complete list and the grid-outage transition trick.

## Troubleshooting

See [docs/troubleshooting.md](docs/troubleshooting.md). Most common issue: wrong `ISC_GATEWAY` region.

## Security notes

- Default `UI_BIND=127.0.0.1:8099` keeps the dashboard local-only. If you expose it beyond localhost, put it behind **auth** — [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/applications/configure-apps/self-hosted-public-app/) is the lowest-friction option (free, 50 users, email OTP, zero app changes).
- Never commit your `.env` — it's in `.gitignore`.
- The iSolarCloud mobile-API path has no API-token concept; the password is the only credential. Rotate it periodically.
- SES in sandbox mode blocks sending to unverified recipients. [Request production access](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html) before relying on alerts.

## What's NOT in this stack

- **Setting battery charge/discharge thresholds** — iSolarCloud cloud API only exposes measurements, not settings. Use the Sungrow installer app or wire USB-RS485 → inverter (see [bohdan-s/SunGather](https://github.com/bohdan-s/SunGather) for the Modbus path).
- **OpenAPI mode** — this stack uses the web-app auth path. A future contribution could add OpenAPI (developer-key) auth for users who prefer it.
- **Multiple inverters** — the exporter enumerates all plants on the authenticated account, but UI only shows the first. PR welcome for a plant picker.

## Credits

Built on top of:
- [`py-sungrow-isolarcloud`](https://github.com/skamoll/py-sungrow-isolarcloud) by @skamoll — the AES+RSA auth client
- [`prometheus_client`](https://github.com/prometheus/client_python)

## License

MIT — see [LICENSE](LICENSE).
