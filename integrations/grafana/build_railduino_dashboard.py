#!/usr/bin/env python3
"""
Generate the Grafana dashboard for the Railduino fleet.

Follows the conventions of ~/home assistant/grafana/build_dashboards.py:
dashboards are build output - don't hand-edit the JSON. Palette hues are the
same validated set (worst adjacent CVD dE 8.4); colour follows the DEVICE,
so rail1 keeps its hue on every panel.

Data source: InfluxDB 1.8, database `railduino`, written by the
railduino_collector HA add-on. Schema:
    input,device=rail1,channel=13  value=0.0|1.0     state changes + 10s refresh
    event,device=rail1,channel=13  value=0.0|1.0     genuine switch events only
    stats,device=rail1             up,tx,txf,ev,rx,rst,ram   every 60s
    alive,device=rail1             uptime            every 10s
    boot,device=rail1,cause=W      value,version     on every (re)boot

Run:  python3 build_railduino_dashboard.py           # writes ./railduino-monitoring.json
      python3 build_railduino_dashboard.py --push    # also POSTs it to Grafana
        env: GRAFANA_URL, and GRAFANA_TOKEN (service account, Bearer)
             or GRAFANA_AUTH (user:pass, basic)
"""

import json
import os
import subprocess
import sys

DS = {"type": "influxdb", "uid": "railduino-influx"}

# Same validated palette as build_dashboards.py; device-stable assignment.
BLUE = "#3987e5"      # rail1
ORANGE = "#d95926"    # rail2
AQUA = "#199e70"      # rail3
RED = "#e66767"       # watchdog / failures
GREY = "#8e8e8e"

DEVICES = [("rail1", BLUE)]   # extend as the fleet is flashed: ("rail2", ORANGE), ("rail3", AQUA)

_uid = [0]


def nid():
    _uid[0] += 1
    return _uid[0]


# -- Query helpers -----------------------------------------------------------
def q(query, alias=None, ref=None):
    t = {
        "datasource": DS,
        "query": query,
        "rawQuery": True,
        "refId": ref or chr(65 + (nid() % 26)),
        "resultFormat": "time_series",
    }
    if alias:
        t["alias"] = alias
    return t


def q_stats(field, fn="last", diff=False):
    sel = f'{fn}("{field}")'
    if diff:
        sel = f"non_negative_difference({sel})"
    return q(
        f'SELECT {sel} FROM "stats" WHERE $timeFilter '
        f'GROUP BY time($__interval), "device" fill(null)',
        alias=f"$tag_device {field}" if diff else "$tag_device",
    )


# -- Panel builders ----------------------------------------------------------
def row(title, y):
    return {"type": "row", "title": title, "id": nid(),
            "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}, "collapsed": False, "panels": []}


def stat(title, target, unit, gp, colour=None, decimals=0, desc=None, steps=None):
    thresholds = steps or {"mode": "absolute",
                           "steps": [{"color": colour or GREY, "value": None}]}
    return {
        "type": "stat", "title": title, "description": desc, "id": nid(),
        "datasource": DS, "gridPos": gp, "targets": [target],
        "fieldConfig": {"defaults": {
            "unit": unit, "decimals": decimals,
            "color": {"mode": "thresholds"}, "thresholds": thresholds,
            "noValue": "no data",
        }, "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "values": False},
                    "orientation": "auto", "textMode": "auto",
                    "colorMode": "value", "graphMode": "area", "justifyMode": "auto"},
    }


def ts(title, targets, unit, gp, colours=None, fill=8, desc=None, minv=None):
    defaults = {
        "unit": unit,
        "custom": {"drawStyle": "line", "lineInterpolation": "linear", "lineWidth": 2,
                   "fillOpacity": fill, "showPoints": "never", "spanNulls": True,
                   "gradientMode": "opacity", "axisBorderShow": False},
        "color": {"mode": "palette-classic"},
    }
    if minv is not None:
        defaults["min"] = minv
    overrides = []
    if colours:
        overrides = [{"matcher": {"id": "byName", "options": name},
                      "properties": [{"id": "color",
                                      "value": {"mode": "fixed", "fixedColor": col}}]}
                     for name, col in colours]
    return {
        "type": "timeseries", "title": title, "description": desc, "id": nid(),
        "datasource": DS, "gridPos": gp, "targets": targets,
        "fieldConfig": {"defaults": defaults, "overrides": overrides},
        "options": {"legend": {"showLegend": True, "displayMode": "list",
                               "placement": "bottom"},
                    "tooltip": {"mode": "multi", "sort": "desc"}},
    }


def timeline(title, targets, gp, desc=None):
    # 0/1 input states: "aan" carries the hue, "uit" stays recessive.
    mappings = [{"type": "value", "options": {
        "0": {"text": "uit", "color": "#2c3235", "index": 0},
        "1": {"text": "aan", "color": BLUE, "index": 1},
    }}]
    return {
        "type": "state-timeline", "title": title, "description": desc, "id": nid(),
        "datasource": DS, "gridPos": gp, "targets": targets,
        "fieldConfig": {"defaults": {
            "custom": {"lineWidth": 0, "fillOpacity": 80, "insertNulls": False},
            "color": {"mode": "thresholds"}, "mappings": mappings,
            "thresholds": {"mode": "absolute", "steps": [{"color": "#2c3235", "value": None}]},
        }, "overrides": []},
        "options": {"mergeValues": True, "showValue": "never", "alignValue": "left",
                    "rowHeight": 0.8,
                    "legend": {"showLegend": False},
                    "tooltip": {"mode": "single", "sort": "none"}},
    }


def bargauge(title, target, gp, colour, desc=None):
    return {
        "type": "bargauge", "title": title, "description": desc, "id": nid(),
        "datasource": DS, "gridPos": gp, "targets": [target],
        "fieldConfig": {"defaults": {
            "unit": "short", "decimals": 0,
            "color": {"mode": "fixed", "fixedColor": colour},
            "thresholds": {"mode": "absolute", "steps": [{"color": colour, "value": None}]},
            "noValue": "0",
        }, "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "values": False},
                    "orientation": "horizontal", "displayMode": "basic",
                    "showUnfilled": True, "valueMode": "color"},
    }


def dashboard(uid, title, panels, tags, refresh="30s", time_from="now-24h"):
    return {
        "uid": uid, "title": title, "tags": tags, "timezone": "browser",
        "schemaVersion": 41, "version": 0, "refresh": refresh, "editable": True,
        "graphTooltip": 1,
        "time": {"from": time_from, "to": "now"}, "timepicker": {},
        "panels": panels,
        "annotations": {"list": [{
            "name": "Reboots",
            "datasource": DS,
            "enable": True,
            "iconColor": RED,
            "query": 'SELECT "value","cause","version" FROM "boot" WHERE $timeFilter',
            "textColumn": "cause",
            "tagsColumn": "version",
        }]},
        "templating": {"list": []},
    }


# -- The dashboard -----------------------------------------------------------
def d_railduino():
    p = []
    y = 0

    p.append(row("Now", y))
    y += 1
    w = 24 // (len(DEVICES) * 4)
    x = 0
    for dev, col in DEVICES:
        base = f'FROM "stats" WHERE ("device" = \'{dev}\') AND $timeFilter'
        p += [
            stat(f"{dev} uptime", q(f'SELECT last("up") {base}', alias=dev), "s",
                 {"h": 4, "w": w, "x": x, "y": y}, col,
                 desc="A reset to 0 means a reboot - the annotation gives the cause."),
            stat(f"{dev} free RAM", q(f'SELECT last("ram") {base}', alias=dev), "decbytes",
                 {"h": 4, "w": w, "x": x + w, "y": y}, col,
                 desc="Statically allocated - should stay flat."),
            stat(f"{dev} tx failures", q(f'SELECT last("txf") {base}', alias=dev), "short",
                 {"h": 4, "w": w, "x": x + 2 * w, "y": y},
                 steps={"mode": "absolute", "steps": [
                     {"color": GREY, "value": None}, {"color": RED, "value": 1}]},
                 desc="Cumulative since boot. Red as soon as anything fails."),
            stat(f"{dev} reboots", q(
                f'SELECT count("value") FROM "boot" WHERE ("device" = \'{dev}\') AND $timeFilter',
                alias=dev), "short",
                 {"h": 4, "w": w, "x": x + 3 * w, "y": y},
                 steps={"mode": "absolute", "steps": [
                     {"color": GREY, "value": None}, {"color": RED, "value": 1}]},
                 desc="Boots within the selected time range; cause=W is the watchdog."),
        ]
        x += 4 * w
    y += 4

    p.append(row("Health", y))
    y += 1
    dev_colours = [(d, c) for d, c in DEVICES]
    p += [
        ts("Uptime", [q_stats("up")], "s",
           {"h": 8, "w": 12, "x": 0, "y": y}, colours=dev_colours, minv=0,
           desc="A sawtooth means a reboot; the annotation gives the cause "
                "(P=power-on, W=watchdog, E=external)."),
        ts("Free RAM", [q_stats("ram")], "decbytes",
           {"h": 8, "w": 12, "x": 12, "y": y}, colours=dev_colours, minv=0,
           desc="Falling RAM would indicate a leak - this should be a flat line."),
    ]
    y += 8
    p += [
        ts("Send failures & Ethernet resets", [q_stats("txf", diff=True),
                                               q_stats("rst", diff=True)], "short",
           {"h": 8, "w": 12, "x": 0, "y": y}, fill=20, minv=0,
           desc="Increase per interval; should be 0 at all times."),
        ts("Switch events", [q(
            'SELECT count("value") FROM "event" WHERE $timeFilter '
            'GROUP BY time($__interval), "device" fill(0)', alias="$tag_device")],
           "short", {"h": 8, "w": 12, "x": 12, "y": y},
           colours=dev_colours, fill=20, minv=0,
           desc="Real presses and releases (refresh packets excluded)."),
    ]
    y += 8

    for dev, col in DEVICES:
        p.append(row(f"Inputs {dev}", y))
        y += 1
        p += [
            timeline(f"Digital inputs {dev}", [q(
                f'SELECT last("value") FROM "input" WHERE ("device" = \'{dev}\') '
                f'AND $timeFilter GROUP BY time($__interval), "channel" fill(previous)',
                alias="di $tag_channel")],
                {"h": 12, "w": 16, "x": 0, "y": y},
                desc="State per input."),
            bargauge(f"Activity per input ({dev})", q(
                f'SELECT count("value") FROM "event" WHERE ("device" = \'{dev}\') '
                f'AND $timeFilter GROUP BY "channel"', alias="di $tag_channel"),
                {"h": 12, "w": 8, "x": 16, "y": y}, col,
                desc="Events in the selected range - the most-used switches."),
        ]
        y += 12

    return dashboard("railduino-monitoring", "Railduino - monitoring", p,
                     ["railduino"])


BUILDERS = [d_railduino]
HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    out = []
    for b in BUILDERS:
        _uid[0] = 0
        d = b()
        path = os.path.join(HERE, f"{d['uid']}.json")
        with open(path, "w") as f:
            json.dump(d, f, indent=2, ensure_ascii=False)
        n = len([x for x in d["panels"] if x["type"] != "row"])
        print(f"{d['uid']:26} {n:3} panels  ->  {path}")
        out.append(d)

    if "--push" in sys.argv:
        base = os.environ.get("GRAFANA_URL")
        token = os.environ.get("GRAFANA_TOKEN")
        auth = os.environ.get("GRAFANA_AUTH")
        if not base or not (token or auth):
            print("set GRAFANA_URL and GRAFANA_TOKEN (or GRAFANA_AUTH user:pass) to push",
                  file=sys.stderr)
            return 1
        for d in out:
            body = json.dumps({"dashboard": d, "overwrite": True,
                               "message": "generated by build_railduino_dashboard.py"})
            cmd = ["curl", "-s", "-H", "Content-Type: application/json"]
            if token:
                cmd += ["-H", f"Authorization: Bearer {token}"]
            else:
                cmd += ["-u", auth]
            cmd += ["-X", "POST", "--data-binary", "@-", f"{base}/api/dashboards/db"]
            r = subprocess.run(cmd, input=body, capture_output=True, text=True)
            print(d["uid"], "->", r.stdout[:200])
    return 0


if __name__ == "__main__":
    sys.exit(main())
