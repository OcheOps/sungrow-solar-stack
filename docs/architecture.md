# Architecture

```
    ┌──────────────────────┐          ┌──────────────────┐
    │ iSolarCloud (HK/etc) │ ◀──────▶ │ sungrow-exporter │
    │  (your Sungrow app)  │          │  :8099           │
    └──────────────────────┘          └────────┬─────────┘
                                               │ /metrics  /live
                                               │
                        ┌──────────────────────┼───────────────────────┐
                        ▼                      ▼                       ▼
                 ┌──────────────┐      ┌──────────────┐        ┌──────────────┐
                 │ Caddy UI :80 │      │ Prometheus   │        │ scripts/     │
                 │  (dashboard) │      │  :9090       │        │  digest.py   │
                 └──────────────┘      └──────┬───────┘        │  (cron)      │
                                              │                └──────┬───────┘
                                       ┌──────┴───────┐               │
                                       ▼              ▼               ▼
                                ┌──────────┐   ┌──────────────┐  ┌──────────┐
                                │ Grafana  │   │ Alertmanager │  │   SMTP   │
                                │ :3000    │   │  :9093       │─▶│  (SES)   │
                                └──────────┘   └──────────────┘  └──────────┘
```

## Pieces

| Component | What it does | Hard dep |
|---|---|---|
| **sungrow-exporter** (Python) | Logs into iSolarCloud mobile/web-app API, polls once per `SCRAPE_INTERVAL`, emits Prometheus metrics (`sungrow_*`) + a JSON snapshot at `/live` for the UI | iSolarCloud account |
| **solar-ui** (Caddy + vanilla HTML) | Reads `/live` every 10s, renders live energy-flow diagram with animated particles | sungrow-exporter |
| **Prometheus** | Scrapes exporter, stores timeseries for N days/years | optional but recommended |
| **Grafana** | Visualizes timeseries from Prometheus, imports `grafana/sungrow-solar.json` | Prometheus |
| **Alertmanager** | Fires email/webhook when prometheus rules match | Prometheus |
| **digest.py** | Cron-triggered Python script that queries Prom and emails a daily summary | Prometheus + SMTP |

## Metrics exposed

Top-level (always present):
- `sungrow_pv_power_watts{plant}` — current PV output
- `sungrow_load_power_watts{plant}`
- `sungrow_grid_power_watts{plant}` (+export / −import)
- `sungrow_battery_power_watts{plant}` (+discharge / −charge)
- `sungrow_battery_soc_percent{plant}`
- `sungrow_today_energy_kwh{plant}` — PV today
- `sungrow_total_energy_kwh{plant}` — PV lifetime
- `sungrow_today_grid_import_kwh{plant}`, `sungrow_today_grid_export_kwh{plant}`
- `sungrow_grid_frequency_hz{plant}` — 0 means grid disconnected (off-grid)
- `sungrow_inverter_temperature_c{plant}`
- `sungrow_last_scrape_success_timestamp` — ingest health

Device-level (every raw point reported by your inverter):
- `sungrow_device_point{plant,device,point,unit}` — e.g. `battery_voltage`, `mppt1_current`, `battery_charge_today`, `max_charging_current_bms`, etc. Typical install exposes 30–50 series.

## Data flow lag

- Default scrape = 60s to iSolarCloud (bump `SCRAPE_INTERVAL` higher if they rate-limit you; 300s is safe)
- UI → /live = 10s polling
- Grafana → Prometheus = per-panel

## Supported inverters

Any Sungrow residential/hybrid with the iSolarCloud dongle (WiNet-S, WiNet-S2, EMS-class, EyeSS). Verified on SH-RT series. Should work on SG-RS strings and SH-RS hybrids. The exporter doesn't care about the dongle — it talks to the cloud directly.

## HTTP endpoints (exporter)

| Path | What |
|---|---|
| `/metrics` | Prometheus metrics |
| `/live` | Current snapshot JSON (+ learned `battery_kwh`) |
| `/history` | Last ~26h at 5-min resolution + grid on/off "since" (needs `PROM_URL`) |
| `/stats` | Per-day totals (solar, load, grid hours, savings), outage log, battery capacity trend (cached 10 min) |
| `/forecast` | 3-day solar outlook calibrated to your own production (needs `LAT`/`LON`, cached 1h) |

All are proxied by the Caddy UI container, so the page only talks to its own origin.
