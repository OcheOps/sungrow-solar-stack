# Alerts

Ready-made rules in `prometheus/sungrow-alerts.yml`. Wire your Prometheus to scrape it and your Alertmanager to receive from it.

| Alert | When | Severity |
|---|---|---|
| `SungrowExporterDown` | No fresh data from iSolarCloud for 10+ min | critical |
| `SungrowBatteryLow` | SoC < 20% for 5 min | warning |
| `SungrowBatteryCritical` | SoC < 10% for 2 min | critical |
| `SungrowInverterHot` | Inverter temp > 70°C for 5 min | warning |
| `GridOutage` | Grid frequency < 10 Hz for 1 min (fires on outage AND resolves on restore) | info |
| `SungrowPVNotWokeUp` | PV < 20 W during the configured morning window (default 07:30 WAT = 06:30 UTC) | warning |

## Timezone caveat

Prometheus `hour()` / `minute()` functions return UTC. The `SungrowPVNotWokeUp` rule as shipped targets **06:30-06:59 UTC = 07:30-07:59 WAT** (Nigeria). Adjust the hour comparison in `sungrow-alerts.yml` for your timezone.

## Daily digest

`scripts/digest.py` sends a once-daily HTML email summary. Set up via cron:

```cron
# 22:00 local (set your crontab TZ or calculate UTC)
0 21 * * * set -a; . ~/sungrow-solar-stack/scripts/digest.env; set +a; /usr/bin/python3 ~/sungrow-solar-stack/scripts/digest.py >> /tmp/sungrow-digest.log 2>&1
```

Includes: PV generated today, battery charged/discharged, grid import/export, peak PV, peak/avg load, grid uptime % last 14h, outage count last 24h, current SoC.

## Grid-restoration notifications

`GridOutage` has `send_resolved: true` on its route, so you get two emails per grid cycle:
- One when grid drops (`[Solar] FIRING GridOutage`)
- One when grid returns (`[Solar] RESOLVED GridOutage`)

For Nigerian power ("NEPA on/off"), this means you get an email the moment light comes back. Useful.
