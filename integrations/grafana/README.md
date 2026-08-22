# Grafana + InfluxDB integration

History and alert rules for the fleet, fed by the collector in
[`../home-assistant/`](../home-assistant/) (it writes to InfluxDB whether or not
you use the Home Assistant side).

Optional. The firmware and the HA entities work without any of this - what you
get here is a year of "which switch was pressed when" and a dashboard that makes
a sick module obvious at a glance.

Written against **InfluxDB 1.x** (InfluxQL). For 2.x/3.x you'd need to rewrite
the queries in Flux, or use the v1-compatible write and query endpoints.

## Set up InfluxDB

```sql
CREATE DATABASE railduino
CREATE USER railduino WITH PASSWORD '<something>'
GRANT WRITE ON railduino TO railduino
GRANT READ ON railduino TO grafana
```

Put that user's credentials in the collector add-on's options.

## Schema

Every numeric field is written as a float - InfluxDB rejects a field that flips
int<->float.

| Measurement | Tags | Fields | Rate |
|---|---|---|---|
| `input` | device, channel | value (0/1) | on change + every 10 s |
| `event` | device, channel | value (0/1) | genuine presses only |
| `relay` | device, channel | value (0/1) | on change + every 10 s |
| `alive` | device | uptime | every 10 s |
| `stats` | device | up, tx, txf, ev, rx, rst, ram | every 60 s |
| `boot` | device, cause, net | value, version, ip | on boot |

`event` is worth explaining. The firmware sends real state changes **twice** and
refresh states **once**, so the collector treats a duplicate arriving within
200 ms as the marker of a genuine event. That gives a clean measurement of actual
switch usage, uncontaminated by the ten-second refresh - which is what makes the
"activity per input" panel meaningful.

## Dashboard and alerts

Both are **build output**. Edit the generator, not the JSON in Grafana.

```sh
# a Grafana datasource with uid "railduino-influx" must exist first
export GRAFANA_URL=http://homeassistant.local:3001
export GRAFANA_TOKEN=<service account token>

python3 build_railduino_dashboard.py            # writes railduino-monitoring.json
python3 build_railduino_dashboard.py --push     # and uploads it

python3 build_railduino_alerts.py               # dry run, prints the rules
python3 build_railduino_alerts.py --push        # creates folder + rules
```

Add a module by extending `DEVICES` at the top of the dashboard generator, then
re-push. Colour follows the *device*, so a module keeps its hue on every panel
and adding one never repaints the others.

> If Grafana runs as a Home Assistant add-on it sits behind HA ingress, and the
> bare port 302-redirects. Use the `/api/hassio_ingress/<id>/` base URL as
> `GRAFANA_URL` - you can read the id out of the redirect's `Location` header.

The dashboard shows uptime, free RAM, failure and reset deltas, switch-event
rate, a 24-channel input state timeline and a most-used-switches gauge. Reboots
appear as annotations labelled with their cause, so a watchdog reboot is visible
rather than hidden in a gap.

Alert rules: **device silent** (fires on No Data - a hung or unpowered module
sends nothing, which is exactly the condition), **watchdog reboot**, and **send
failures climbing**. Point them at a contact point of your own; Grafana's default
is a placeholder address that delivers nowhere.
