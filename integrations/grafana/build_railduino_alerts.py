#!/usr/bin/env python3
"""
Generate and push the Grafana alert rules for the Railduino fleet.

Like the dashboard, these are build output - edit this script, not Grafana.

Rules:
  1. Device silent      - no `alive` heartbeat for 2 minutes. This is the one that
                          matters: it catches a hung, unplugged, crashed or
                          unpowered device. It fires on No Data, which is exactly
                          what a dead device produces.
  2. Watchdog reboot    - a boot with cause=W means the firmware hung and the
                          watchdog recovered it. Recovered, but never expected.
  3. Send failures      - the UDP send path is failing, which usually means the
                          W5100 is unhappy (in the field: electrical noise).

Run:  python3 tools/build_railduino_alerts.py --push
      env GRAFANA_URL, GRAFANA_TOKEN (as tools/setup_grafana.sh sets them)
"""
import json
import os
import sys
import urllib.error
import urllib.request

DS_UID = "railduino-influx"
FOLDER_UID = "railduino"
FOLDER_TITLE = "Railduino"
GROUP = "railduino"


def influx_query(refid, query, from_s):
    return {
        "refId": refid,
        "relativeTimeRange": {"from": from_s, "to": 0},
        "datasourceUid": DS_UID,
        "model": {"refId": refid, "datasource": {"type": "influxdb", "uid": DS_UID},
                  "query": query, "rawQuery": True, "resultFormat": "time_series"},
    }


def reduce_expr(refid, on, fn="last"):
    return {
        "refId": refid, "datasourceUid": "__expr__",
        "model": {"refId": refid, "type": "reduce", "reducer": fn, "expression": on,
                  "datasource": {"type": "__expr__", "uid": "__expr__"}},
    }


def threshold_expr(refid, on, op, value):
    return {
        "refId": refid, "datasourceUid": "__expr__",
        "model": {"refId": refid, "type": "threshold", "expression": on,
                  "datasource": {"type": "__expr__", "uid": "__expr__"},
                  "conditions": [{"evaluator": {"type": op, "params": [value]}}]},
    }


def rule(title, data, for_dur, summary, no_data="Alerting", severity="warning"):
    return {
        "title": title, "ruleGroup": GROUP, "folderUID": FOLDER_UID,
        "condition": data[-1]["refId"], "data": data,
        "noDataState": no_data, "execErrState": "Alerting",
        "for": for_dur, "orgID": 1,
        "labels": {"severity": severity, "system": "railduino"},
        "annotations": {"summary": summary},
    }


def rules():
    return [
        # No data IS the alert condition here - a silent device sends nothing.
        rule("Railduino device silent",
             [influx_query("A", 'SELECT last("uptime") FROM "alive" WHERE $timeFilter '
                                'GROUP BY time(1m), "device" fill(none)', 600),
              reduce_expr("B", "A"),
              threshold_expr("C", "B", "lt", 0)],
             "2m",
             "A Railduino has not sent a heartbeat for 2 minutes - it is hung, "
             "unpowered or off the network. Switches on it are dead.",
             no_data="Alerting", severity="critical"),

        rule("Railduino watchdog reboot",
             [influx_query("A", 'SELECT count("value") FROM "boot" '
                                'WHERE ("cause" =~ /W/) AND $timeFilter '
                                'GROUP BY time(5m), "device" fill(0)', 900),
              reduce_expr("B", "A", "sum"),
              threshold_expr("C", "B", "gt", 0)],
             "0s",
             "A Railduino rebooted via the watchdog: the firmware hung and "
             "recovered itself. Check the telemetry around that time.",
             no_data="OK", severity="warning"),

        rule("Railduino send failures",
             [influx_query("A", 'SELECT max("txf") - min("txf") FROM "stats" '
                                'WHERE $timeFilter GROUP BY time(10m), "device" fill(0)', 1800),
              reduce_expr("B", "A", "max"),
              threshold_expr("C", "B", "gt", 0)],
             "10m",
             "A Railduino is failing to send UDP packets. Usually the W5100 "
             "reacting to electrical noise - check relay coil suppression.",
             no_data="OK", severity="warning"),
    ]


def api(base, token, path, payload=None, method="GET"):
    req = urllib.request.Request(f"{base}{path}",
                                 data=json.dumps(payload).encode() if payload else None,
                                 method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Disable-Provenance", "true")   # keeps rules editable in the UI
    with urllib.request.urlopen(req, timeout=15) as r:
        body = r.read().decode()
    return json.loads(body) if body.strip() else {}


def main():
    built = rules()
    for r in built:
        print(f"  {r['title']:32} for={r['for']:4} severity={r['labels']['severity']}")

    if "--push" not in sys.argv:
        print("\n(dry run - pass --push to send these to Grafana)")
        return 0

    base = os.environ.get("GRAFANA_URL")
    token = os.environ.get("GRAFANA_TOKEN")
    if not base or not token:
        print("set GRAFANA_URL and GRAFANA_TOKEN to push", file=sys.stderr)
        return 1

    try:
        api(base, token, "/api/folders",
            {"uid": FOLDER_UID, "title": FOLDER_TITLE}, "POST")
        print(f"folder {FOLDER_UID} created")
    except urllib.error.HTTPError as e:
        if e.code in (409, 412):
            print(f"folder {FOLDER_UID} already exists")
        else:
            raise

    existing = {r["title"]: r["uid"]
                for r in api(base, token, "/api/v1/provisioning/alert-rules")
                if r.get("ruleGroup") == GROUP}

    for r in built:
        try:
            if r["title"] in existing:
                api(base, token, f"/api/v1/provisioning/alert-rules/{existing[r['title']]}",
                    dict(r, uid=existing[r["title"]]), "PUT")
                print(f"updated: {r['title']}")
            else:
                api(base, token, "/api/v1/provisioning/alert-rules", r, "POST")
                print(f"created: {r['title']}")
        except urllib.error.HTTPError as e:
            print(f"FAILED {r['title']}: {e.code} {e.read().decode()[:300]}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
