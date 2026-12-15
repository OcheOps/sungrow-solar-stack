# Troubleshooting

## Exporter: `Login succeeded without token or user_id`

The `py-sungrow-isolarcloud` library tried a gateway region, got a response that looked valid but had no session token. **You're pointed at the wrong region.** Set `ISC_GATEWAY` explicitly instead of `auto`:

Known mapping (not exhaustive):
- International (Nigeria, most of EMEA/APAC non-EU) → `hk`
- Europe → `eu`
- North America / general → `com`
- Australia / NZ → `au`
- India → `in`
- China (mainland) → `cn`

Try them one at a time: `ISC_GATEWAY=hk`, recreate the container, check `docker logs sungrow-exporter | grep scraper`. Success looks like:

```
[scraper] login ok, gateway=hk
[scraper] ok, 1 plant(s)
```

## Exporter: `Request is not encrypted (E902)`

You've pointed the exporter at the SES `/openapi/*` endpoint. This stack uses the mobile/web-app API (`/v1/userService/login`) via `py-sungrow-isolarcloud`, not the OpenAPI. Make sure you're on the latest `exporter.py`.

## UI loads but shows "no plants discovered yet"

Login succeeded but your account has zero plants visible. Check the iSolarCloud app — is the plant under this login, or a shared account? The exporter uses `async_get_ps_list()` which returns what the authenticated user owns or has been granted.

## UI shows "error" and the exporter is complaining

Check `docker logs sungrow-exporter`. Common causes:
- iSolarCloud auth session expired — the exporter re-logs-in automatically on next scrape, usually self-heals within 30s
- Rate-limit — bump `SCRAPE_INTERVAL` to 120 or 300

## No `grid_frequency_hz` metric

Some inverter firmware doesn't expose grid frequency as a device point. In that case, the top-level metric reports `0` and the UI shows "off-grid" permanently. Not a bug — your inverter just isn't reporting it. The `sungrow_device_point` series will still carry everything your inverter sends.

## Battery SoC-threshold settings aren't in the metrics

Correct — iSolarCloud only exposes *measurements* through device points. The *configured* thresholds (start-charge SoC, backup reserved, discharge cutoff) live behind a separate device-parameter-set endpoint the library doesn't currently support. To see/change them you need the Sungrow installer app, or wire a USB-RS485 adapter to the inverter's COM port and use Modbus directly (`bohdan-s/SunGather` with `connection: modbus` is a good fit for that path).

## I don't want my iSolarCloud password in plain text

Valid concern. Options:
1. Put `.env` in `chmod 600`, root-owned if your container runtime permits
2. Use Docker secrets instead of env vars (requires compose rewrite — PR welcome)
3. Use a secrets manager (Vault, SOPS, etc.) to render `.env` at boot

iSolarCloud has no concept of API tokens for the mobile-app path, so the password is the only credential available. Rotating it periodically is good hygiene.
