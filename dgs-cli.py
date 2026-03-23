#!/usr/bin/env python3
"""
D-Link DGS-1100 Switch Manager — 63 commands for full switch control via CLI.

Usage: dgs-cli [--1100|--1210] [--ip IP] [--pass PASS] [--json] [-q] COMMAND [ARGS]

Read:
  status                          Full config overview (VLANs, ports, features, stats)
  dump                            Export config as JSON
  diff FILE                       Compare live config against saved dump
  recommend                       Analyze config, flag issues and suggestions
  fdb [PORT]                      Show MAC address table
  info / pages / read PAGE        Device info, page list, raw page text
  cable-diag PORT                 Run cable diagnostics
  export-csv [FILE]               Export as CSV

VLANs:
  vlan-add VID NAME PORTS         Add/update VLAN (e.g., vlan-add 10 HOME U:1-4,T:5-6)
  vlan-delete VID                 Delete a VLAN
  vlan-rename VID NAME            Rename a VLAN
  pvid PORT VID                   Set port PVID
  pvid-all VID [EXCEPT]           Set PVID on all ports

Ports:
  port PORT enable|disable        Enable/disable a port
  port PORT speed auto|10h|10f|100h|100f|1000f
  port PORT flow on|off           Set flow control
  port PORT describe TEXT         Set port description
  mirror on DEST SRC [rx|tx|both] Enable port mirroring
  mirror off                      Disable port mirroring
  qos PORT high|medium|low|lowest Set QoS priority
  bandwidth PORT in|out RATE      Bandwidth limit (kbps, 0=no limit)

Security:
  stp on|off                      Spanning tree (RSTP mode)
  stp-port PORT edge|network|disable  Per-port STP mode
  lbd on|off                      Loopback detection
  igmp on|off                     IGMP snooping
  storm on|off [THRESHOLD]        Storm control (default 1000 kbps)
  port-security PORT on|off [MAX] Port security (default max 32 MACs)
  ddp on|off                      D-Link Discovery Protocol
  traffic-segm PORTS FWD_PORTS    Traffic segmentation
  static-mac MAC PORT [VID]       Add static MAC entry
  fdb-learning PORT on|off        MAC auto-learning

Network:
  ip IP MASK GW                   Set switch IP
  mgmt-vlan VID                   Set management VLAN
  snmp on|off                     SNMP global enable
  snmp-community read|write NAME  SNMP community string
  snmp-host IP COMMUNITY [v1|v2c] SNMP trap host
  voice-vlan on|off [VID]         Voice VLAN
  surv-vlan on|off [VID]          Surveillance VLAN
  jumbo on|off                    Jumbo frames (9216 bytes)
  eee on|off                      Energy Efficient Ethernet

Operations:
  harden                          Enable STP+LBD+IGMP+storm, disable DDP
  fix [--yes]                     Auto-fix issues from recommend
  restore [--dry-run] FILE        Apply saved dump to switch
  compare IP1 IP2                 Diff two live switches
  clone SRC_IP DST_IP             Clone config between switches
  template FILE [OUT]             Generate batch file from dump
  backup-all DIR                  Dump all --ip switches to dated files
  batch FILE                      Run commands from file
  watch [SECONDS]                 Live-updating status (Ctrl+C to stop)
  tui                             Interactive terminal UI (Textual)
  prometheus [PORT]               Prometheus metrics exporter
  webhook URL                     POST issues to webhook
  history [--ip IP] [--cmd CMD]   Audit log viewer

Admin:
  password NEW                    Change admin password
  sysname NAME                    Set system name
  save                            Save config to flash
  reboot                          Reboot switch
  reset                           Factory reset
  setup                           Interactive first-run wizard

Options:
  --1100              Target DGS-1100 series (default)
  --1210              Target DGS-1210 series
  --ip IP[,IP2,...]   Switch IP(s), comma-separated for multi-switch
  --pass PASS         Switch password
  --json              JSON output (status, recommend, fdb)
  -q, --quiet         Suppress non-essential output
  --no-verify         Skip read-back verification (faster batch ops)
  -V, --version       Show version

Environment:
  SWITCH_MODEL        Switch model: 1100 (default) or 1210
  SWITCH_IP           Default IP (10.1.1.250)
  SWITCH_PASS         Default password (admin)
  SWITCH_AUDIT_LOG    Audit log path (disabled if unset)

Run 'help COMMAND' for detailed help on any command.
"""

import os
import sys
import time
import re
import json
import ipaddress
from datetime import datetime
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC

VERSION = "1.0.0"
SWITCH_MODEL = os.environ.get("SWITCH_MODEL", "1100")
SWITCH_IP = os.environ.get("SWITCH_IP", "10.1.1.250")
SWITCH_PASS = os.environ.get("SWITCH_PASS", "admin")
BASE_PATH = None  # Auto-detected from switch on login
AUDIT_LOG = os.environ.get("SWITCH_AUDIT_LOG", "")

# ANSI colors (disabled if not a tty or NO_COLOR is set)
_USE_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def _c(code, text):
    return f"\033[{code}m{text}\033[0m" if _USE_COLOR else text


def _red(text): return _c("31", text)
def _yellow(text): return _c("33", text)
def _green(text): return _c("32", text)
def _bold(text): return _c("1", text)
def _dim(text): return _c("2", text)


def _audit(command, args_str=""):
    """Append to audit log if configured."""
    if not AUDIT_LOG:
        return
    try:
        with open(AUDIT_LOG, "a") as f:
            ts = datetime.now().isoformat(timespec="seconds")
            f.write(f"{ts} {SWITCH_IP} {command} {args_str}\n")
    except Exception:
        pass


def _qprint(*args, **kwargs):
    """Print unless --quiet is set."""
    if not QUIET:
        print(*args, **kwargs)


PAGES = {
    "device_info": "H_00_DeviceInfo.htm",
    "system": "H_11_Sys.htm",
    "ipv4": "H_12_IPv4.htm",
    "port_setting": "H_13_Port_Setting.htm",
    "password": "H_15_PWD.htm",
    "ddp": "H_16_DDP.htm",
    "snmp_global": "H_17_SNMP_Global.htm",
    "snmp_community": "H_18_SNMP_Community.htm",
    "snmp_host": "H_19_SNMP_Host.htm",
    "jumbo_frame": "H_20_Jumbo_Frame.htm",
    "vlan": "H_21_1Q_VLAN.htm",
    "vlan_set": "H_21_1Q_VLAN_Set.htm",
    "trunking": "H_22_Trunking.htm",
    "igmp": "H_23_IGMP.htm",
    "traffic_segm": "H_24_Traffic_Segm.htm",
    "mirroring": "H_25_Mirroring.htm",
    "igmp_group": "H_27_IGS_Group.htm",
    "qos": "H_31_802_1p_DSCP.htm",
    "stp": "H_35_STP.htm",
    "stp_port": "H_36_STP_Port.htm",
    "storm_control": "H_42_Storm_Control.htm",
    "port_security": "H_43_PortSec.htm",
    "static_multicast": "H_44_StaMult_MAC.htm",
    "static_mac": "H_45_Static_MAC.htm",
    "dynamic_fdb": "H_46_Dynamic_FDB.htm",
    "fdb_settings": "H_47_FDB_Set.htm",
    "bandwidth": "H_48_Bandwidth_Ctrl.htm",
    "statistics": "H_51_Statistics.htm",
    "cable_diag": "H_52_CableDiag.htm",
    "voice_vlan": "H_55_Voice_VLAN.htm",
    "surveillance_vlan": "H_56_Surveil_VLAN.htm",
    "eee": "H_14_EEE.htm",
    "pvid": "H_91_PB_VLAN.htm",
    "pvid_set": "H_91_PB_VLAN_Set.htm",
    "mgmt_vlan": "H_92_1Q_Mgt_VLAN.htm",
    "asymmetric_vlan": "H_93_Asy_VLAN.htm",
    "lbd": "H_90_LBD.htm",
    "save": "H_05_Save.htm",
    "reboot": "H_04_Reboot.htm",
    "reset": "H_01_Reset.htm",
}


def create_driver():
    opts = Options()
    opts.add_argument("--headless")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    return webdriver.Chrome(options=opts)


def _wait_for_frame_content(driver, frame_name, timeout=10):
    """Switch to a frame and wait for its body to have content."""
    driver.switch_to.frame(frame_name)
    WebDriverWait(driver, timeout).until(
        lambda d: len(d.find_element(By.TAG_NAME, "body").text.strip()) > 5
    )


_logged_in = False


def login(driver):
    global BASE_PATH, _logged_in
    if _logged_in:
        return
    driver.get(f"http://{SWITCH_IP}/")
    try:
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.TAG_NAME, "frame"))
        )
    except Exception:
        print(f"{_red('ERROR')}: Cannot reach switch at {SWITCH_IP}")
        sys.exit(1)

    # Auto-detect base path from the RT variable in page source
    rt = driver.execute_script("return typeof RT !== 'undefined' ? RT : null;")
    if rt:
        BASE_PATH = rt.rstrip("/")
    else:
        # Fallback: try to extract from page source
        m = re.search(r"RT='(/[^']+)'", driver.page_source)
        if m:
            BASE_PATH = m.group(1).rstrip("/")
        else:
            print("ERROR: Cannot detect switch firmware path")
            sys.exit(1)

    frames = driver.find_elements(By.TAG_NAME, "frame")
    driver.switch_to.frame(frames[0])
    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "input[type=password]"))
    )
    pw = driver.find_element(By.CSS_SELECTOR, "input[type=password]")
    pw.send_keys(SWITCH_PASS)
    driver.find_element(By.CSS_SELECTOR, "input[type=button][value=OK]").click()
    driver.switch_to.default_content()
    # Wait for post-login frameset with mf0
    WebDriverWait(driver, 10).until(
        lambda d: d.execute_script(
            "try { return window.frames['mf0'] !== undefined; } catch(e) { return false; }"
        )
    )
    title = driver.title
    if "Login" in title:
        print("ERROR: Login failed — wrong password?")
        sys.exit(1)
    _logged_in = True


def _reconnect(driver):
    """Force re-login on next operation."""
    global _logged_in
    _logged_in = False
    try:
        driver.switch_to.default_content()
    except Exception:
        pass
    login(driver)


def nav_page(driver, page_file):
    """Navigate main frame to a page and return text content."""
    try:
        driver.execute_script(
            "window.frames['mf0'].location.href = arguments[0];",
            f"{BASE_PATH}/iss/{page_file}",
        )
        _wait_for_frame_content(driver, "mf0")
        text = driver.find_element(By.TAG_NAME, "body").text
        driver.switch_to.default_content()
        return text
    except Exception:
        # Session may have expired — try reconnecting once
        _reconnect(driver)
        driver.execute_script(
            "window.frames['mf0'].location.href = arguments[0];",
            f"{BASE_PATH}/iss/{page_file}",
        )
        _wait_for_frame_content(driver, "mf0")
        text = driver.find_element(By.TAG_NAME, "body").text
        driver.switch_to.default_content()
        return text


def _verify_flag(driver, js_file, var_name, expected_val, label):
    """Quick verify: fetch one JS file and check one variable. Returns True if match."""
    if NO_VERIFY:
        state = "enabled" if expected_val else "disabled"
        _qprint(f"{label} {state}")
        return True
    js = _fetch_js(driver, js_file)
    actual = _parse_js_var(js, var_name)
    expected = "1" if expected_val else "0"
    if actual == expected:
        state = "enabled" if expected_val else "disabled"
        _qprint(f"{label} {state} {_green('[verified]')}")
        return True
    else:
        actual_state = "enabled" if actual == "1" else "disabled"
        expected_state = "enabled" if expected_val else "disabled"
        print(f"{_yellow('WARNING')}: {label} readback is {actual_state}, expected {expected_state}")
        return False


def nav_page_stay(driver, page_file):
    """Navigate main frame to a page and stay in the frame."""
    driver.execute_script(
        "window.frames['mf0'].location.href = arguments[0];",
        f"{BASE_PATH}/iss/{page_file}",
    )
    _wait_for_frame_content(driver, "mf0")


def leave_frame(driver):
    driver.switch_to.default_content()


def expand_ports(spec):
    """Expand port spec like '1,4-8' to [1,4,5,6,7,8]."""
    if not spec or not spec.strip():
        raise ValueError("empty port spec")
    ports = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            a, b = int(a), int(b)
            if b < a:
                raise ValueError(f"reversed port range: {a}-{b}")
            ports.extend(range(a, b + 1))
        else:
            ports.append(int(part))
    return sorted(set(ports))


def parse_vlan_spec(spec):
    """Parse VLAN port spec like 'U:1,4-8,T:2-3' into untagged/tagged lists."""
    untagged = []
    tagged = []
    current = None
    for part in spec.split(","):
        if part.startswith("U:"):
            current = "U"
            part = part[2:]
        elif part.startswith("T:"):
            current = "T"
            part = part[2:]
        if current is None:
            raise ValueError(f"port spec must start with U: or T: prefix, got: {part!r}")
        if current == "U":
            untagged.extend(expand_ports(part))
        elif current == "T":
            tagged.extend(expand_ports(part))
    return sorted(set(untagged)), sorted(set(tagged))


# ── READ COMMANDS ──────────────────────────────────────────


def _fetch_js(driver, filename):
    """Fetch a JS data file from the switch and return its text."""
    return driver.execute_script(
        "var xhr = new XMLHttpRequest();"
        "xhr.open('GET', arguments[0], false);"
        "xhr.send();"
        "return xhr.responseText;",
        f"{BASE_PATH}/DS/{filename}",
    )


def _fetch_js_batch(driver, filenames):
    """Fetch multiple JS data files in a single execute_script call."""
    js = (
        "var results = {};"
        "var files = arguments[0];"
        "for (var i = 0; i < files.length; i++) {"
        "  var xhr = new XMLHttpRequest();"
        "  xhr.open('GET', arguments[1] + '/DS/' + files[i], false);"
        "  xhr.send();"
        "  results[files[i]] = xhr.responseText;"
        "}"
        "return results;"
    )
    return driver.execute_script(js, filenames, BASE_PATH)


def _parse_js_var(text, varname):
    """Extract a JS variable value from text. Returns the raw string after '='."""
    for line in text.split("\n"):
        line = line.strip().rstrip(";")
        if line.startswith(f"var {varname}="):
            return line.split("=", 1)[1]
    return None


def fetch_qvlan_data(driver):
    """Fetch structured VLAN data from QVLAN.js data file."""
    result = _fetch_js(driver, "QVLAN.js")

    data = {
        "vlans": [],
        "pvids": [],
        "mgmt_enabled": False,
        "mgmt_vid": 1,
        "vlan_enabled": False,
        "trunk_stat": 0,
    }

    for line in result.split("\n"):
        line = line.strip().rstrip(";")
        if line.startswith("var ds_QVEnable="):
            data["vlan_enabled"] = line.split("=")[1] == "1"
        elif line.startswith("var ds_PVID="):
            m = re.findall(r"\d+", line.split("=", 1)[1])
            data["pvids"] = [int(x) for x in m]
        elif line.startswith("var ds_QVLANList="):
            # Parse [[1, '', '00000000'],[3, 'IOT', '0TT0000U'],...]
            entries = re.findall(r"\[\s*(\d+)\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*\]", line)
            for vid, name, membership in entries:
                untagged = []
                tagged = []
                for i, ch in enumerate(membership):
                    port = i + 1
                    if ch == "U":
                        untagged.append(f"eth{port}")
                    elif ch == "T":
                        tagged.append(f"eth{port}")
                data["vlans"].append({
                    "vid": int(vid),
                    "name": name,
                    "untagged": untagged,
                    "tagged": tagged,
                    "membership": membership,
                })
        elif line.startswith("var ds_MgtEnable="):
            data["mgmt_enabled"] = line.split("=")[1] == "1"
        elif line.startswith("var ds_MgtVID="):
            data["mgmt_vid"] = int(line.split("=")[1])
        elif line.startswith("var ds_TrunkStat="):
            data["trunk_stat"] = int(line.split("=")[1])

    return data


def fetch_health_data(driver):
    """Fetch data from all JS data files for comprehensive health check."""
    health = {}

    # Batch-fetch all JS data files in one call
    js_files = ["Port.js", "STP.js", "IGMP.js", "Mirror.js", "StormCtrl.js",
                "PortSec.js", "Bandwidth.js", "IPv4.js", "EEE.js", "Jumbo.js",
                "DDP.js", "QoS.js"]
    js_data = _fetch_js_batch(driver, js_files)
    port_js = js_data.get("Port.js", "")
    stp_js = js_data.get("STP.js", "")
    igmp_js = js_data.get("IGMP.js", "")
    mirror_js = js_data.get("Mirror.js", "")
    storm_js = js_data.get("StormCtrl.js", "")
    portsec_js = js_data.get("PortSec.js", "")
    bw_js = js_data.get("Bandwidth.js", "")
    ipv4_js = js_data.get("IPv4.js", "")
    eee_js = js_data.get("EEE.js", "")
    jumbo_js = js_data.get("Jumbo.js", "")
    ddp_js = js_data.get("DDP.js", "")
    qos_js = js_data.get("QoS.js", "")

    # Port settings: [[link,state,flow,duplex,speed,desc,caps], ...]
    ports = []
    entries = re.findall(r"\[(\d+),(\d+),(\d+),(\d+),(\d+),'([^']*)',(\d+)\]", port_js)
    for link, state, flow, duplex, speed, desc, caps in entries:
        ports.append({
            "link": int(link) != 0,
            "enabled": int(state) == 1,
            "flow_control": int(flow) != 0,
            "speed": int(speed),
            "description": desc,
        })
    health["ports"] = ports

    # STP
    health["stp_enabled"] = _parse_js_var(stp_js, "ds_STPEn") == "1"
    health["rstp_mode"] = _parse_js_var(stp_js, "ds_RSTPMode") == "1"
    health["lbd_enabled"] = _parse_js_var(stp_js, "ds_LBDEn") == "1"
    # LBD per-port: [[enabled, status], ...] — status 0=normal
    lbd_entries = re.findall(r"\[(\d+),\s*(\d+)\]", _parse_js_var(stp_js, "ds_LBDList") or "")
    health["lbd_ports"] = [{"enabled": int(e) == 1, "loop": int(s) != 0} for e, s in lbd_entries]

    # IGMP
    health["igmp_enabled"] = _parse_js_var(igmp_js, "ds_IGMPSEn") == "1"

    # Mirroring
    health["mirror_enabled"] = _parse_js_var(mirror_js, "ds_MirrorEn") == "1"
    health["mirror_src"] = _parse_js_var(mirror_js, "ds_MirrSrc") or "00000000"

    # Storm control
    health["storm_enabled"] = _parse_js_var(storm_js, "ds_StormCEn") == "1"
    threshold = _parse_js_var(storm_js, "ds_SCThreshold")
    health["storm_threshold"] = int(threshold) if threshold else 0

    # Port security
    ps_entries = re.findall(r"\[(\d+),(\d+)\]", _parse_js_var(portsec_js, "ds_PSList") or "")
    health["port_security"] = [{"enabled": int(e) == 1, "max_mac": int(m)} for e, m in ps_entries]

    # Bandwidth control: [[in_rate, out_rate], ...]
    bw_entries = re.findall(r"\[(\d+),(\d+)\]", _parse_js_var(bw_js, "ds_BWList") or "")
    health["bandwidth"] = [{"in_limit": int(i), "out_limit": int(o)} for i, o in bw_entries]

    # IPv4
    ip_match = re.search(r"\[(\d+),'([^']+)','([^']+)','([^']+)',(\d+)\]", ipv4_js)
    if ip_match:
        health["ip_dhcp"] = int(ip_match.group(1)) == 1
        health["ip_addr"] = ip_match.group(2)
        health["ip_mask"] = ip_match.group(3)
        health["ip_gw"] = ip_match.group(4)

    # Feature flags
    health["eee_enabled"] = _parse_js_var(eee_js, "ds_EEEEn") == "1"
    health["jumbo_enabled"] = _parse_js_var(jumbo_js, "ds_JumboEn") == "1"
    health["ddp_enabled"] = _parse_js_var(ddp_js, "ds_DDPEn") == "1"

    # Trunk groups
    trunk_list_raw = _parse_js_var(port_js, "ds_TrunkList")
    health["trunk_groups"] = re.findall(r"'([^']+)'", trunk_list_raw) if trunk_list_raw else []

    # QoS
    qos_mode_raw = _parse_js_var(qos_js, "ds_QoSMode")
    health["qos_mode"] = int(qos_mode_raw) if qos_mode_raw else 0
    prio_raw = _parse_js_var(qos_js, "ds_defPrio")
    if prio_raw:
        health["qos_priorities"] = [int(x) for x in re.findall(r"\d+", prio_raw)]
    else:
        health["qos_priorities"] = []

    return health


def cmd_status(driver):
    login(driver)

    # Device info
    info = nav_page(driver, PAGES["device_info"])
    print("╔══════════════════════════════════════════════════════════╗")
    print("║           D-Link DGS-1100-08V2 Switch Status           ║")
    print("╚══════════════════════════════════════════════════════════╝")

    mac = uptime = fw = ""
    for line in info.split("\n"):
        line = line.strip()
        if "MAC Address" in line:
            mac = line.split("MAC Address")[-1].strip()
        if "System Up Time" in line:
            uptime = line.split("System Up Time")[-1].strip()
        if "Firmware Version" in line:
            fw = line.split("Firmware Version")[-1].split("Serial")[0].strip()
    print(f"\n  IP: {SWITCH_IP}  MAC: {mac}")
    if uptime:
        print(f"  Uptime: {uptime}")
    if fw:
        print(f"  Firmware: {fw}")

    # Fetch all data from QVLAN.js in one shot
    qdata = fetch_qvlan_data(driver)

    # VLAN config
    print("\n┌──────────────────────────────────────────────────────────────┐")
    print("│ 802.1Q VLAN Configuration                                   │")
    print("├──────┬──────────┬───────────────────────┬───────────────────┤")
    print("│ VID  │ Name     │ Untagged              │ Tagged            │")
    print("├──────┼──────────┼───────────────────────┼───────────────────┤")
    for v in qdata["vlans"]:
        vid = str(v["vid"]).ljust(4)
        name = (v["name"] or "").ljust(8)
        utag = ",".join(v["untagged"]).ljust(21) if v["untagged"] else "".ljust(21)
        tag = ",".join(v["tagged"]).ljust(17) if v["tagged"] else "".ljust(17)
        print(f"│ {vid} │ {name} │ {utag} │ {tag} │")
    print("└──────┴──────────┴───────────────────────┴───────────────────┘")

    # PVID
    print("\n┌──────────────────────────────────────────┐")
    print("│ PVID Settings                            │")
    print("├──────┬───────────────────────────────────┤")
    for i, pvid in enumerate(qdata["pvids"]):
        vlan_name = ""
        for v in qdata["vlans"]:
            if v["vid"] == pvid:
                vlan_name = f" ({v['name']})" if v["name"] else ""
        label = f"PVID: {pvid}{vlan_name}"
        print(f"│ eth{i+1} │ {label:<33} │")
    print("└──────┴───────────────────────────────────┘")

    # Management VLAN
    mgmt_name = ""
    for v in qdata["vlans"]:
        if v["vid"] == qdata["mgmt_vid"]:
            mgmt_name = v["name"]
    mgmt_status = "Enabled" if qdata["mgmt_enabled"] else "DISABLED"
    print(f"\n  Management VLAN: {qdata['mgmt_vid']} ({mgmt_name}) [{mgmt_status}]")

    # Health data for port link state and feature summary
    health = fetch_health_data(driver)

    # Port link status
    has_descs = any(p.get("description") for p in health.get("ports", []))
    if has_descs:
        print("\n┌──────────────────────────────────────────────────────────────────────┐")
        print("│ Port Status                                                         │")
        print("├──────┬──────┬──────────┬────────────────┬────────────────────────────┤")
        print("│ Port │ Link │ Speed    │ Description    │ State                      │")
        print("├──────┼──────┼──────────┼────────────────┼────────────────────────────┤")
    else:
        print("\n┌──────────────────────────────────────────────────────────┐")
        print("│ Port Status                                             │")
        print("├──────┬──────┬──────────┬──────────────────────────────┤")
        print("│ Port │ Link │ Speed    │ State                        │")
        print("├──────┼──────┼──────────┼──────────────────────────────┤")
    speed_map = {0: "—", 1: "10M Half", 2: "10M Full", 3: "100M Half", 4: "100M Full", 5: "1000M Full"}
    for i, p in enumerate(health.get("ports", [])):
        port = f"eth{i+1}".ljust(4)
        link = (_green("Up  ") if _USE_COLOR else "Up  ") if p["link"] else (_dim("Down") if _USE_COLOR else "Down")
        speed = speed_map.get(p["speed"], "Auto").ljust(8)
        state = "Enabled" if p["enabled"] else _red("DISABLED")
        if p["flow_control"]:
            state += " [flow-ctrl]"
        if has_descs:
            desc = (p.get("description") or "").ljust(14)
            print(f"│ {port} │ {link} │ {speed} │ {desc} │ {state:<26} │")
        else:
            print(f"│ {port} │ {link} │ {speed} │ {state:<28} │")
    if has_descs:
        print("└──────┴──────┴──────────┴────────────────┴────────────────────────────┘")
    else:
        print("└──────┴──────┴──────────┴──────────────────────────────────────────┘")

    # Feature summary
    def _on_off(val):
        return "ON" if val else "off"
    print("\n┌──────────────────────────────────────────┐")
    print("│ Features                                 │")
    print("├──────────────────────┬───────────────────┤")
    features = [
        ("STP (RSTP)", health.get("stp_enabled")),
        ("Loopback Detection", health.get("lbd_enabled")),
        ("IGMP Snooping", health.get("igmp_enabled")),
        ("Storm Control", health.get("storm_enabled")),
        ("Port Mirroring", health.get("mirror_enabled")),
        ("Jumbo Frames", health.get("jumbo_enabled")),
        ("EEE (802.3az)", health.get("eee_enabled")),
        ("DDP", health.get("ddp_enabled")),
    ]
    for name, enabled in features:
        status = _on_off(enabled)
        print(f"│ {name:<20} │ {status:<17} │")
    print("└──────────────────────┴───────────────────┘")

    # Port statistics
    stats_text = nav_page(driver, PAGES["statistics"])
    print("\n┌──────────────────────────────────────────────────────────┐")
    print("│ Port Statistics                                         │")
    print("├──────┬────────────┬────────┬────────────┬───────────────┤")
    print("│ Port │ TX OK      │ TX Err │ RX OK      │ RX Err        │")
    print("├──────┼────────────┼────────┼────────────┼───────────────┤")
    for line in stats_text.split("\n"):
        m = re.match(r"(eth\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line.strip())
        if m:
            port = m.group(1).ljust(4)
            tx = m.group(2).rjust(10)
            txe = m.group(3).rjust(6)
            rx = m.group(4).rjust(10)
            rxe = m.group(5).rjust(6)
            print(f"│ {port} │ {tx} │ {txe} │ {rx} │ {rxe}         │")
    print("└──────┴────────────┴────────┴────────────┴───────────────┘")


# ── WRITE COMMANDS ─────────────────────────────────────────


def cmd_vlan_rename(driver, vid, name):
    """Rename a VLAN."""
    login(driver)
    nav_page_stay(driver, PAGES["vlan"])
    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.execute_script(
        "var fProc = document.forms['fProc'];"
        "fProc.tag_id.value = arguments[0];"
        "fProc.vname.value = arguments[1];"
        "submitForm(fProc, 'VLANRename.cgi');",
        str(vid),
        name,
    )
    _wait_for_submit(driver, old_text)
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)

    if "error" in text.lower():
        print(f"{_red('ERROR')}: {text}")
        return

    # Verify
    qdata = fetch_qvlan_data(driver)
    actual = next((v for v in qdata["vlans"] if v["vid"] == vid), None)
    if not actual:
        print(f"{_yellow('WARNING')}: VLAN {vid} not found after rename")
    elif actual["name"] != name:
        print(f"{_yellow('WARNING')}: VLAN {vid} name readback is '{actual['name']}', expected '{name}'")
    else:
        print(f"VLAN {vid} renamed to '{name}' {_green('[verified]')}")


def _wait_for_submit(driver, old_text=None, timeout=10):
    """Wait for page content to change after a form submission."""
    if old_text:
        WebDriverWait(driver, timeout).until(
            lambda d: d.find_element(By.TAG_NAME, "body").text != old_text
        )
    else:
        time.sleep(0.5)
        WebDriverWait(driver, timeout).until(
            lambda d: len(d.find_element(By.TAG_NAME, "body").text.strip()) > 5
        )


def _apply_vlan(driver, vid, name, untagged, tagged):
    """Add/update a VLAN on the switch. Caller must already be logged in.

    Navigates to the VLAN page, fills the form, applies, and leaves the frame.
    Returns the page body text after apply.
    """
    nav_page_stay(driver, PAGES["vlan"])

    driver.find_element(By.ID, "btnVLANAdd").click()
    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.ID, "VID"))
    )

    vid_input = driver.find_element(By.ID, "VID")
    vid_input.clear()
    vid_input.send_keys(str(vid))

    name_input = driver.find_element(By.CSS_SELECTOR, "form[name=formAddVLAN] input[name=VName]")
    name_input.clear()
    name_input.send_keys(name)

    # Discover port count from radio buttons present in the form
    port = 1
    while True:
        radios = driver.find_elements(By.CSS_SELECTOR, f"input[name=C{port}]")
        if not radios:
            break
        if port in untagged:
            val = "U"
        elif port in tagged:
            val = "T"
        else:
            val = "0"
        r = driver.find_elements(By.CSS_SELECTOR, f"input[name=C{port}][value={val}]")
        if r:
            driver.execute_script("arguments[0].click();", r[0])
        port += 1

    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.find_element(By.ID, "AddVIDApply").click()
    _wait_for_submit(driver, old_text)

    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)
    return text


def cmd_vlan_add(driver, vid, name, port_spec):
    """Add or modify a VLAN. port_spec: 'U:1,4-8,T:2-3'"""
    untagged, tagged = parse_vlan_spec(port_spec)
    login(driver)

    text = _apply_vlan(driver, vid, name, untagged, tagged)

    if "error" in text.lower():
        print(f"{_red('ERROR')}: {text}")
        return

    # Verify by reading back
    qdata = fetch_qvlan_data(driver)
    actual = next((v for v in qdata["vlans"] if v["vid"] == vid), None)
    if not actual:
        print(f"{_red('ERROR')}: VLAN {vid} not found after apply — switch may not have accepted the change")
        return

    expected_u = sorted(f"eth{p}" for p in untagged)
    expected_t = sorted(f"eth{p}" for p in tagged)
    if sorted(actual["untagged"]) != expected_u or sorted(actual["tagged"]) != expected_t:
        print(f"{_yellow('WARNING')}: VLAN {vid} readback mismatch!")
        print(f"  Expected untagged={expected_u} tagged={expected_t}")
        print(f"  Got      untagged={actual['untagged']} tagged={actual['tagged']}")
    else:
        print(f"VLAN {vid} ({name}) configured: untagged={untagged} tagged={tagged} {_green('[verified]')}")


def cmd_vlan_delete(driver, vid):
    """Delete a VLAN by VID."""
    login(driver)
    nav_page_stay(driver, PAGES["vlan"])

    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.execute_script(
        "var fProc = document.forms['fProc'];"
        "fProc.tag_id.value = arguments[0];"
        "submitForm(fProc, 'VLANDelete.cgi');",
        str(vid),
    )
    _wait_for_submit(driver, old_text)
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)

    if "error" in text.lower():
        print(f"{_red('ERROR')}: {text}")
        return

    # Verify deletion
    qdata = fetch_qvlan_data(driver)
    still_exists = any(v["vid"] == vid for v in qdata["vlans"])
    if still_exists:
        print(f"{_yellow('WARNING')}: VLAN {vid} still present after delete — switch may not have accepted the change")
    else:
        print(f"VLAN {vid} deleted {_green('[verified]')}")


def cmd_pvid(driver, port, vid):
    """Set PVID on a single port."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    login(driver)
    nav_page_stay(driver, PAGES["vlan"])

    # Click PVID settings button
    driver.find_element(By.ID, "btnAsyPvid").click()
    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]"))
    )

    # Set the PVID for the specified port (0-indexed in the form)
    pvid_inputs = driver.find_elements(By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]")
    if port < 1 or port > len(pvid_inputs):
        leave_frame(driver)
        print(f"{_red('ERROR')}: Invalid port {port}")
        return

    pvid_inputs[port - 1].clear()
    pvid_inputs[port - 1].send_keys(str(vid))

    # Click Apply
    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.find_element(By.ID, "PvidApply").click()
    _wait_for_submit(driver, old_text)
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)

    if "error" in text.lower():
        print(f"{_red('ERROR')}: {text}")
        return

    # Verify
    qdata = fetch_qvlan_data(driver)
    actual_pvid = qdata["pvids"][port - 1] if port <= len(qdata["pvids"]) else None
    if actual_pvid != vid:
        print(f"{_yellow('WARNING')}: eth{port} PVID readback is {actual_pvid}, expected {vid}")
    else:
        print(f"PVID on eth{port} set to {vid} {_green('[verified]')}")


def cmd_pvid_all(driver, vid, except_ports=None):
    """Set PVID on all ports except specified ones."""
    if except_ports is None:
        except_ports = []
    login(driver)
    nav_page_stay(driver, PAGES["vlan"])

    driver.find_element(By.ID, "btnAsyPvid").click()
    WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]"))
    )

    pvid_inputs = driver.find_elements(By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]")
    for i, inp in enumerate(pvid_inputs):
        port = i + 1
        if port not in except_ports:
            inp.clear()
            inp.send_keys(str(vid))

    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.find_element(By.ID, "PvidApply").click()
    _wait_for_submit(driver, old_text)
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)

    if "error" in text.lower():
        print(f"{_red('ERROR')}: {text}")
        return

    # Verify
    skipped = f" (except eth{','.join(str(p) for p in except_ports)})" if except_ports else ""
    qdata = fetch_qvlan_data(driver)
    mismatches = []
    for i, actual in enumerate(qdata["pvids"]):
        port = i + 1
        if port not in except_ports and actual != vid:
            mismatches.append(f"eth{port}={actual}")
    if mismatches:
        print(f"{_yellow('WARNING')}: PVID readback mismatch on: {', '.join(mismatches)}")
    else:
        print(f"PVID set to {vid} on all ports{skipped} {_green('[verified]')}")


def cmd_ip(driver, ip, mask, gw):
    """Set switch management IP."""
    for label, addr in [("IP", ip), ("mask", mask), ("gateway", gw)]:
        try:
            ipaddress.IPv4Address(addr)
        except ipaddress.AddressValueError:
            print(f"{_red('ERROR')}: Invalid {label} address: {addr}")
            return
    login(driver)
    nav_page_stay(driver, PAGES["ipv4"])

    # Select Static IP
    static_radio = driver.find_elements(By.CSS_SELECTOR, "input[name=DHCP][value='0']")
    if static_radio:
        driver.execute_script("arguments[0].click();", static_radio[0])

    # Set IP octets
    ip_parts = ip.split(".")
    ip_inputs = driver.find_elements(By.CSS_SELECTOR, "form[name=sys_ip] input[name=ip]")
    for i, inp in enumerate(ip_inputs):
        inp.clear()
        inp.send_keys(ip_parts[i])

    # Set mask octets
    mask_parts = mask.split(".")
    mk_inputs = driver.find_elements(By.CSS_SELECTOR, "form[name=sys_ip] input[name=mk]")
    for i, inp in enumerate(mk_inputs):
        inp.clear()
        inp.send_keys(mask_parts[i])

    # Set gateway octets
    gw_parts = gw.split(".")
    gw_inputs = driver.find_elements(By.CSS_SELECTOR, "form[name=sys_ip] input[name=gw]")
    for i, inp in enumerate(gw_inputs):
        inp.clear()
        inp.send_keys(gw_parts[i])

    # Apply
    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.execute_script("ip_apply();")
    _wait_for_submit(driver, old_text)
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)
    print(f"IP set to {ip}/{mask} gw {gw}")
    print("WARNING: If you changed the IP, update SWITCH_IP env var for future runs!")


def cmd_mgmt_vlan(driver, vid):
    """Set management VLAN."""
    login(driver)
    nav_page_stay(driver, PAGES["mgmt_vlan"])

    # Enable management VLAN
    en_radio = driver.find_elements(By.CSS_SELECTOR, "input[name=mgtEn][value='1']")
    if en_radio:
        driver.execute_script("arguments[0].click();", en_radio[0])

    # Select VID
    sel = Select(driver.find_element(By.ID, "mgtVid"))
    sel.select_by_value(str(vid))

    # Apply
    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.execute_script("apply();")
    _wait_for_submit(driver, old_text)
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)

    # Verify with targeted fetch
    mgmt_js = _fetch_js(driver, "MgtVLAN.js")
    actual_en = _parse_js_var(mgmt_js, "ds_MgtEnable")
    actual_vid = _parse_js_var(mgmt_js, "ds_MgtVID")
    if actual_en != "1":
        print(f"{_yellow('WARNING')}: Management VLAN not enabled after apply")
    elif actual_vid and int(actual_vid) != vid:
        print(f"{_yellow('WARNING')}: Management VLAN readback is {actual_vid}, expected {vid}")
    else:
        _qprint(f"Management VLAN set to {vid} {_green('[verified]')}")


def _apply_password(driver, new_pass):
    """Change admin password on the switch. Caller must already be logged in."""
    nav_page_stay(driver, PAGES["password"])
    driver.find_element(By.ID, "old_pass").send_keys(SWITCH_PASS)
    driver.find_element(By.ID, "new_pass").send_keys(new_pass)
    driver.find_element(By.ID, "renew_pass").send_keys(new_pass)
    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.execute_script("SetPass();")
    _wait_for_submit(driver, old_text)
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)
    return text


def cmd_password(driver, new_pass):
    """Change admin password."""
    login(driver)
    _apply_password(driver, new_pass)
    print(f"Password changed. Update SWITCH_PASS env var for future runs!")


def _apply_sysname(driver, name):
    """Set system name on the switch. Caller must already be logged in."""
    nav_page_stay(driver, PAGES["system"])
    sys_input = driver.find_element(By.CSS_SELECTOR, "form[name=sys_set] input[name=sys]")
    sys_input.clear()
    sys_input.send_keys(name)
    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.execute_script("sys_apply();")
    _wait_for_submit(driver, old_text)
    leave_frame(driver)


def cmd_sysname(driver, name):
    """Set system name."""
    login(driver)
    _apply_sysname(driver, name)
    print(f"System name set to '{name}'")


def cmd_save(driver):
    """Save configuration to flash."""
    login(driver)
    nav_page_stay(driver, PAGES["save"])
    old_text = driver.find_element(By.TAG_NAME, "body").text
    driver.execute_script("submitForm(document.forms[0], 'SaveCfg.cgi');")
    _wait_for_submit(driver, old_text)
    leave_frame(driver)
    print("Configuration saved to flash.")


def cmd_reboot(driver):
    """Reboot the switch."""
    confirm = input("Reboot the switch? This will cause a network outage. [y/N] ")
    if confirm.lower() != "y":
        print("Aborted.")
        return
    login(driver)
    nav_page_stay(driver, PAGES["reboot"])
    driver.execute_script("submitForm(document.forms[0], 'Restart.cgi');")
    # Don't wait — the switch is rebooting and won't respond
    leave_frame(driver)
    print("Switch is rebooting...")


def _submit_and_wait(driver, form_name, cgi, timeout=10):
    """Submit a named form to a CGI endpoint and wait for reload."""
    driver.execute_script(
        "submitForm(document.forms[arguments[0]], arguments[1]);",
        form_name, cgi,
    )
    # Wait for the page to reload by detecting a stale element
    try:
        WebDriverWait(driver, timeout).until(EC.staleness_of(
            driver.find_element(By.TAG_NAME, "body")
        ))
    except Exception:
        pass
    # Wait for new content to load
    time.sleep(0.5)
    WebDriverWait(driver, timeout).until(
        lambda d: len(d.find_element(By.TAG_NAME, "body").text.strip()) > 5
    )


def cmd_stp(driver, enable):
    """Enable or disable STP (RSTP mode)."""
    login(driver)
    nav_page_stay(driver, PAGES["stp"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=btEn][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "STPEn", "STPEn.cgi")
    leave_frame(driver)

    # If enabling, also set RSTP mode
    if enable:
        nav_page_stay(driver, PAGES["stp"])
        mode_radio = driver.find_elements(By.CSS_SELECTOR, "input[name=btMode][value='1']")
        if mode_radio:
            driver.execute_script("arguments[0].click();", mode_radio[0])
        _submit_and_wait(driver, "STPMode", "STPMode.cgi")
        leave_frame(driver)

    # Verify
    js = _fetch_js(driver, "STP.js")
    actual = _parse_js_var(js, "ds_STPEn")
    if (actual == "1") == enable:
        mode = "RSTP" if _parse_js_var(js, "ds_RSTPMode") == "1" else "STP"
        state = "enabled" if enable else "disabled"
        _qprint(f"STP {state} ({mode}) {_green('[verified]')}")
    else:
        actual_state = "enabled" if actual == "1" else "disabled"
        expected_state = "enabled" if enable else "disabled"
        print(f"{_yellow('WARNING')}: STP readback is {actual_state}, expected {expected_state}")


def cmd_lbd(driver, enable):
    """Enable or disable loopback detection."""
    login(driver)
    nav_page_stay(driver, PAGES["lbd"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=status][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "formCTP_Global", "lbdpersys.cgi")
    leave_frame(driver)
    _verify_flag(driver, "STP.js", "ds_LBDEn", enable, "Loopback detection")


def cmd_igmp(driver, enable):
    """Enable or disable IGMP snooping."""
    login(driver)
    nav_page_stay(driver, PAGES["igmp"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=IGS][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "IGMPSnooping", "IGMPSNState.cgi")
    leave_frame(driver)
    _verify_flag(driver, "IGMP.js", "ds_IGMPSEn", enable, "IGMP snooping")


def cmd_storm(driver, enable, threshold=1000):
    """Enable or disable storm control with threshold in kbps."""
    login(driver)
    nav_page_stay(driver, PAGES["storm_control"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=StormEn][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    if enable:
        # Set type to broadcast+multicast+unknown unicast (most protective)
        sel = driver.find_elements(By.CSS_SELECTOR, "select[name=StmType]")
        if sel:
            driver.execute_script("arguments[0].value = '0';", sel[0])
        # Set threshold
        rate = driver.find_elements(By.CSS_SELECTOR, "input[name=Rate]")
        if rate:
            driver.execute_script("arguments[0].disabled = false;", rate[0])
            rate[0].clear()
            rate[0].send_keys(str(threshold))

    _submit_and_wait(driver, "formBroadcast", "bc_storm_ctrl.cgi")
    leave_frame(driver)
    if _verify_flag(driver, "StormCtrl.js", "ds_StormCEn", enable, "Storm control"):
        if enable:
            js = _fetch_js(driver, "StormCtrl.js")
            t = _parse_js_var(js, "ds_SCThreshold")
            _qprint(f"  Threshold: {t} kbps")


def cmd_port_security(driver, port, enable, max_mac=32):
    """Enable or disable port security on a port."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    login(driver)
    nav_page_stay(driver, PAGES["port_security"])

    # Set from-port and to-port to same port
    from_sel = driver.find_elements(By.CSS_SELECTOR, "select[name=port_f]")
    to_sel = driver.find_elements(By.CSS_SELECTOR, "select[name=port_t]")
    if from_sel:
        driver.execute_script(f"arguments[0].value = '{port}';", from_sel[0])
    if to_sel:
        driver.execute_script(f"arguments[0].value = '{port}';", to_sel[0])

    # Set enable/disable
    en_sel = driver.find_elements(By.CSS_SELECTOR, "select[name=en]")
    if en_sel:
        driver.execute_script(f"arguments[0].value = '{1 if enable else 0}';", en_sel[0])

    # Set max MAC addresses
    if enable:
        max_input = driver.find_elements(By.CSS_SELECTOR, "input[name=MaxAdd]")
        if max_input:
            driver.execute_script("arguments[0].disabled = false;", max_input[0])
            max_input[0].clear()
            max_input[0].send_keys(str(max_mac))

    _submit_and_wait(driver, "portsec", "port_sec.cgi")
    leave_frame(driver)

    # Verify with targeted fetch
    ps_js = _fetch_js(driver, "PortSec.js")
    ps_entries = re.findall(r"\[(\d+),(\d+)\]", _parse_js_var(ps_js, "ds_PSList") or "")
    if port <= len(ps_entries):
        actual_en = int(ps_entries[port - 1][0]) == 1
        actual_max = int(ps_entries[port - 1][1])
        if actual_en != enable:
            print(f"{_yellow('WARNING')}: eth{port} port security readback is {'enabled' if actual_en else 'disabled'}, expected {'enabled' if enable else 'disabled'}")
        else:
            extra = f" (max MAC: {actual_max})" if enable else ""
            _qprint(f"eth{port} port security {'enabled' if enable else 'disabled'}{extra} {_green('[verified]')}")


def cmd_ddp(driver, enable):
    """Enable or disable D-Link Discovery Protocol."""
    login(driver)
    nav_page_stay(driver, PAGES["ddp"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=DDPEn][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "formDDP", "ddp.cgi")
    leave_frame(driver)
    _verify_flag(driver, "DDP.js", "ds_DDPEn", enable, "D-Link Discovery Protocol")


def cmd_port(driver, port, enable=None, speed=None, flow=None, desc=None):
    """Set port settings (state, speed, flow control, description)."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    login(driver)
    nav_page_stay(driver, PAGES["port_setting"])

    # Set from/to port to same port
    for sel_name in ["port_f", "port_t"]:
        sel = driver.find_elements(By.CSS_SELECTOR, f"select[name={sel_name}]")
        if sel:
            driver.execute_script(f"arguments[0].selectedIndex = {port - 1};", sel[0])

    # Set state
    if enable is not None:
        sel = driver.find_elements(By.CSS_SELECTOR, "select[name=stats]")
        if sel:
            driver.execute_script(f"arguments[0].value = '{1 if enable else 0}';", sel[0])

    # Set speed (0=Auto, 1=10M Half, 2=10M Full, 3=100M Half, 4=100M Full, 5=1000M Full)
    if speed is not None:
        sel = driver.find_elements(By.CSS_SELECTOR, "select[name=speed]")
        if sel:
            driver.execute_script(f"arguments[0].value = '{speed}';", sel[0])
            # If auto, enable all capabilities
            if speed == 0:
                for i in range(5):
                    cb = driver.find_elements(By.CSS_SELECTOR, f"input[name=C{i}]")
                    if cb:
                        driver.execute_script("arguments[0].checked = true; arguments[0].disabled = false;", cb[0])

    # Set flow control
    if flow is not None:
        sel = driver.find_elements(By.CSS_SELECTOR, "select[name=flow]")
        if sel:
            driver.execute_script(f"arguments[0].value = '{1 if flow else 0}';", sel[0])

    # Set description
    if desc is not None:
        inp = driver.find_elements(By.CSS_SELECTOR, "input[name=desc]")
        if inp:
            inp[0].clear()
            inp[0].send_keys(desc)

    _submit_and_wait(driver, "portset", "set_port.cgi")
    leave_frame(driver)

    # Verify with targeted fetch
    port_js = _fetch_js(driver, "Port.js")
    entries = re.findall(r"\[(\d+),(\d+),(\d+),(\d+),(\d+),'([^']*)',(\d+)\]", port_js)
    if port <= len(entries):
        e = entries[port - 1]
        parts = []
        if enable is not None:
            actual_en = int(e[1]) == 1
            if actual_en != enable:
                print(f"{_yellow('WARNING')}: eth{port} state readback is {'enabled' if actual_en else 'disabled'}, expected {'enabled' if enable else 'disabled'}")
                return
            parts.append("enabled" if enable else "disabled")
        if flow is not None:
            parts.append(f"flow={'on' if int(e[2]) != 0 else 'off'}")
        if desc is not None:
            parts.append(f"desc='{e[5]}'")
        _qprint(f"eth{port} configured: {', '.join(parts)} {_green('[verified]')}")


def cmd_mirror(driver, enable, dest=None, sources=None, mode="both"):
    """Enable or disable port mirroring."""
    login(driver)
    nav_page_stay(driver, PAGES["mirroring"])

    if enable:
        # Enable mirroring
        radio = driver.find_elements(By.CSS_SELECTOR, "input[name=cEn][value='1']")
        if radio:
            driver.execute_script("arguments[0].click();", radio[0])
        # Call chkEnable to un-disable the form fields
        driver.execute_script("chkEnable();")

        # Set destination port
        if dest is not None:
            sel = driver.find_elements(By.CSS_SELECTOR, "select[name=sTagP]")
            if sel:
                driver.execute_script(f"arguments[0].selectedIndex = {dest - 1};", sel[0])
                driver.execute_script("enableAllSniffer();")

        # Set mode (0=Rx, 1=Tx, 2=Both)
        mode_val = {"rx": "0", "tx": "1", "both": "2"}.get(mode, "2")
        sel = driver.find_elements(By.CSS_SELECTOR, "select[name=sMode]")
        if sel:
            driver.execute_script(f"arguments[0].value = '{mode_val}';", sel[0])

        # Set source ports
        if sources:
            for i in range(8):
                cb = driver.find_elements(By.CSS_SELECTOR, f"input[name=rSrcP][value='{i}']")
                if cb:
                    checked = (i + 1) in sources
                    driver.execute_script(f"arguments[0].checked = {str(checked).lower()};", cb[0])

        # Build source bitmap for hidden field
        src_bm = "".join("1" if (i + 1) in (sources or []) else "0" for i in range(8))
        hidden = driver.find_elements(By.CSS_SELECTOR, "input[name=SrcLst]")
        if hidden:
            driver.execute_script(f"arguments[0].value = '{src_bm}';", hidden[0])
    else:
        radio = driver.find_elements(By.CSS_SELECTOR, "input[name=cEn][value='0']")
        if radio:
            driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "formMirror", "PortMirroring.cgi")
    leave_frame(driver)

    if _verify_flag(driver, "Mirror.js", "ds_MirrorEn", enable, "Port mirroring"):
        if enable and sources:
            _qprint(f"  dest=eth{dest} sources={[f'eth{s}' for s in sources]} mode={mode}")


def cmd_jumbo(driver, enable):
    """Enable or disable jumbo frames (9216 bytes max)."""
    login(driver)
    nav_page_stay(driver, PAGES["jumbo_frame"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=JumboEn][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "Jumbo", "JumboState.cgi")
    leave_frame(driver)
    _verify_flag(driver, "Jumbo.js", "ds_JumboEn", enable, "Jumbo frames")


def cmd_eee(driver, enable):
    """Enable or disable Energy Efficient Ethernet (802.3az)."""
    login(driver)
    nav_page_stay(driver, PAGES["eee"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=EEEEn][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "EEE", "EEEState.cgi")
    leave_frame(driver)
    _verify_flag(driver, "EEE.js", "ds_EEEEn", enable, "Energy Efficient Ethernet")


def cmd_qos(driver, port, priority):
    """Set QoS priority on a port (0=High, 1=Medium, 2=Low, 3=Lowest)."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    login(driver)
    nav_page_stay(driver, PAGES["qos"])

    # Set from/to port to same port
    for sel_name in ["port_f", "port_t"]:
        sel = driver.find_elements(By.CSS_SELECTOR, f"select[name={sel_name}]")
        if sel:
            driver.execute_script(f"arguments[0].selectedIndex = {port - 1};", sel[0])

    # Set priority
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=qos]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{priority}';", sel[0])

    _submit_and_wait(driver, "qos_p", "qos_priority.cgi")
    leave_frame(driver)

    prio_names = {0: "High", 1: "Medium", 2: "Low", 3: "Lowest"}
    print(f"eth{port} QoS priority set to {prio_names.get(priority, priority)}")


def cmd_bandwidth(driver, port, direction, rate):
    """Set bandwidth limit on a port. direction: 'in' or 'out'. rate: kbps (0=no limit)."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    login(driver)
    nav_page_stay(driver, PAGES["bandwidth"])

    # Set from/to port to same port
    for sel_name in ["port_f", "port_t"]:
        sel = driver.find_elements(By.CSS_SELECTOR, f"select[name={sel_name}]")
        if sel:
            driver.execute_script(f"arguments[0].selectedIndex = {port - 1};", sel[0])

    # Set direction (0=input, 1=output)
    bw_type = "0" if direction == "in" else "1"
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=BWtype]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{bw_type}';", sel[0])

    # Set rate
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=rate]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{rate}';", sel[0])

    _submit_and_wait(driver, "portset", "bandwidth_ctrl.cgi")
    leave_frame(driver)

    # Verify with targeted fetch
    bw_js = _fetch_js(driver, "Bandwidth.js")
    bw_entries = re.findall(r"\[(\d+),(\d+)\]", _parse_js_var(bw_js, "ds_BWList") or "")
    if port <= len(bw_entries):
        idx = 0 if direction == "in" else 1
        actual = int(bw_entries[port - 1][idx])
        if actual != rate:
            print(f"{_yellow('WARNING')}: eth{port} {direction} bandwidth readback is {actual}, expected {rate}")
        else:
            rate_str = "No Limit" if rate == 0 else f"{rate} kbps"
            _qprint(f"eth{port} {direction}put bandwidth set to {rate_str} {_green('[verified]')}")


def cmd_stp_port(driver, port, mode):
    """Set STP per-port mode. mode: 'edge', 'network', or 'disable'."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    mode_map = {"disable": 0, "network": 1, "edge": 2}
    mode_val = mode_map.get(mode)
    if mode_val is None:
        print(f"Unknown STP port mode: {mode}. Options: edge, network, disable")
        return
    login(driver)
    nav_page_stay(driver, PAGES["stp_port"])

    # Set from/to port
    for sel_name in ["pt_f", "pt_t"]:
        sel = driver.find_elements(By.CSS_SELECTOR, f"select[name={sel_name}]")
        if sel:
            driver.execute_script(f"arguments[0].selectedIndex = {port - 1};", sel[0])

    # Set mode
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=state]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{mode_val}';", sel[0])

    _submit_and_wait(driver, "formSTP_Port", "STP_port.cgi")
    leave_frame(driver)
    print(f"eth{port} STP mode set to {mode}")


def cmd_snmp(driver, enable):
    """Enable or disable SNMP globally."""
    login(driver)
    nav_page_stay(driver, PAGES["snmp_global"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=Snmp][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    _submit_and_wait(driver, "snmp", "snmp_global.cgi")
    leave_frame(driver)
    print(f"SNMP {'enabled' if enable else 'disabled'}")


def cmd_snmp_community(driver, community_type, name):
    """Set SNMP community string. community_type: 'read' or 'write'."""
    login(driver)
    nav_page_stay(driver, PAGES["snmp_community"])

    # Select community type (0=read-write, 1=read-only... or vice versa)
    type_val = "0" if community_type == "read" else "1"
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=ComType]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{type_val}';", sel[0])

    # Set community name
    inp = driver.find_elements(By.CSS_SELECTOR, "input[name=strCom]")
    if inp:
        inp[0].clear()
        inp[0].send_keys(name)

    _submit_and_wait(driver, "snmpcom", "snmp_com.cgi")
    leave_frame(driver)
    print(f"SNMP {community_type} community set to '{name}'")


def cmd_traffic_segm(driver, ports, forwarding_ports):
    """Set traffic segmentation: ports can only forward to forwarding_ports."""
    login(driver)
    nav_page_stay(driver, PAGES["traffic_segm"])

    # Build port bitmaps
    num_ports = 8  # Will be adjusted by the form
    port_bm = "".join("1" if (i + 1) in ports else "0" for i in range(num_ports))
    fwd_bm = "".join("1" if (i + 1) in forwarding_ports else "0" for i in range(num_ports))

    # Set hidden fields
    for name, val in [("FPlst", port_bm), ("TPlst", fwd_bm)]:
        inp = driver.find_elements(By.CSS_SELECTOR, f"input[name={name}]")
        if inp:
            driver.execute_script(f"arguments[0].value = '{val}';", inp[0])

    # Set from/to port selects for source
    from_port = min(ports)
    to_port = max(ports)
    src_f = driver.find_elements(By.CSS_SELECTOR, "select[name=port_f]")
    src_t = driver.find_elements(By.CSS_SELECTOR, "select[name=port_t]")
    if src_f:
        driver.execute_script(f"arguments[0].selectedIndex = {from_port - 1};", src_f[0])
    if src_t:
        driver.execute_script(f"arguments[0].selectedIndex = {to_port - 1};", src_t[0])

    # Set forwarding port selects
    fwd_f = driver.find_elements(By.CSS_SELECTOR, "select[name=fwd_f]")
    fwd_t = driver.find_elements(By.CSS_SELECTOR, "select[name=fwd_t]")
    if fwd_f:
        driver.execute_script(f"arguments[0].selectedIndex = {min(forwarding_ports) - 1};", fwd_f[0])
    if fwd_t:
        driver.execute_script(f"arguments[0].selectedIndex = {max(forwarding_ports) - 1};", fwd_t[0])

    _submit_and_wait(driver, "Traffic", "trafAdd.cgi")
    leave_frame(driver)
    src = [f"eth{p}" for p in ports]
    fwd = [f"eth{p}" for p in forwarding_ports]
    print(f"Traffic segmentation: {src} can forward to {fwd}")


def cmd_static_mac(driver, mac, port, vid=None):
    """Add a static MAC entry."""
    login(driver)
    nav_page_stay(driver, PAGES["static_mac"])

    # Set MAC
    inp = driver.find_elements(By.CSS_SELECTOR, "input[name=macaddr]")
    if inp:
        inp[0].clear()
        inp[0].send_keys(mac.upper())

    # Set port
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=fwdport]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{port}';", sel[0])

    # Set VID if VLANs are enabled
    if vid is not None:
        vid_inp = driver.find_elements(By.CSS_SELECTOR, "input[name=vid]")
        if vid_inp:
            driver.execute_script("arguments[0].disabled = false;", vid_inp[0])
            vid_inp[0].clear()
            vid_inp[0].send_keys(str(vid))

    _submit_and_wait(driver, "fwd", "mac_entry_add.cgi")
    leave_frame(driver)
    vid_str = f" VLAN {vid}" if vid else ""
    print(f"Static MAC {mac.upper()} -> eth{port}{vid_str}")


def cmd_fdb_aging(driver, port, enable):
    """Enable or disable auto-learning on a port."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    login(driver)
    nav_page_stay(driver, PAGES["fdb_settings"])

    # Set from/to port
    for sel_name in ["D1", "D2"]:
        sel = driver.find_elements(By.CSS_SELECTOR, f"select[name={sel_name}]")
        if sel:
            driver.execute_script(f"arguments[0].selectedIndex = {port - 1};", sel[0])

    # Set state (0=disabled, 1=enabled for auto-learning)
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=state]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{1 if enable else 0}';", sel[0])

    _submit_and_wait(driver, "fwd_s", "autoLearning.cgi")
    leave_frame(driver)
    print(f"eth{port} auto-learning {'enabled' if enable else 'disabled'}")


def cmd_voice_vlan(driver, enable, vid=None, priority=None):
    """Enable or disable voice VLAN with optional VID and priority."""
    login(driver)
    nav_page_stay(driver, PAGES["voice_vlan"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=VVEn][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    if enable:
        # Set VID
        if vid is not None:
            sel = driver.find_elements(By.CSS_SELECTOR, "select[name=VVid]")
            if sel:
                # VVid options are VLAN VIDs from QVLANList
                for opt in sel[0].find_elements(By.TAG_NAME, "option"):
                    if opt.get_attribute("value") == str(vid) or opt.text.strip().startswith(str(vid)):
                        opt.click()
                        break

        # Set priority (0=High, 1=Medium, 2=Low, 3=Lowest)
        if priority is not None:
            sel = driver.find_elements(By.CSS_SELECTOR, "select[name=VPri]")
            if sel:
                driver.execute_script(f"arguments[0].selectedIndex = {priority};", sel[0])

    _submit_and_wait(driver, "formVVlan", "v_vlan_setting.cgi")
    leave_frame(driver)
    if enable:
        vid_str = f" VID={vid}" if vid else ""
        print(f"Voice VLAN enabled{vid_str}")
    else:
        print("Voice VLAN disabled")


def cmd_surveillance_vlan(driver, enable, vid=None, priority=None):
    """Enable or disable surveillance VLAN with optional VID and priority."""
    login(driver)
    nav_page_stay(driver, PAGES["surveillance_vlan"])

    val = "1" if enable else "0"
    radio = driver.find_elements(By.CSS_SELECTOR, f"input[name=SVEn][value='{val}']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    if enable:
        if vid is not None:
            sel = driver.find_elements(By.CSS_SELECTOR, "select[name=SVid]")
            if sel:
                for opt in sel[0].find_elements(By.TAG_NAME, "option"):
                    if opt.get_attribute("value") == str(vid) or opt.text.strip().startswith(str(vid)):
                        opt.click()
                        break

        if priority is not None:
            sel = driver.find_elements(By.CSS_SELECTOR, "select[name=SPri]")
            if sel:
                driver.execute_script(f"arguments[0].selectedIndex = {priority};", sel[0])

    _submit_and_wait(driver, "dfCV", "s_vlan_setting.cgi")
    leave_frame(driver)
    if enable:
        vid_str = f" VID={vid}" if vid else ""
        print(f"Surveillance VLAN enabled{vid_str}")
    else:
        print("Surveillance VLAN disabled")


def cmd_snmp_host(driver, ip, community, version=0):
    """Set SNMP trap host. version: 0=v1, 1=v2c."""
    login(driver)
    nav_page_stay(driver, PAGES["snmp_host"])

    # Set IP octets
    octets = ip.split(".")
    if len(octets) != 4:
        leave_frame(driver)
        print(f"{_red('ERROR')}: Invalid IP address: {ip}")
        return
    for i in range(4):
        inp = driver.find_elements(By.CSS_SELECTOR, f"input[name=DesIP][value]")
        inputs = driver.find_elements(By.CSS_SELECTOR, "input[name=DesIP]")
        if len(inputs) > i:
            inputs[i].clear()
            inputs[i].send_keys(octets[i])

    # Set hidden IP field
    hidden = driver.find_elements(By.CSS_SELECTOR, "input[name=ip]")
    if hidden:
        driver.execute_script(f"arguments[0].value = '{ip}';", hidden[0])

    # Set version
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=ver]")
    if sel:
        driver.execute_script(f"arguments[0].value = '{version}';", sel[0])

    # Set community
    inp = driver.find_elements(By.CSS_SELECTOR, "input[name=community]")
    if inp:
        inp[0].clear()
        inp[0].send_keys(community)

    _submit_and_wait(driver, "snmpHost", "snmp_host.cgi")
    leave_frame(driver)
    ver_str = "v1" if version == 0 else "v2c"
    print(f"SNMP trap host set to {ip} ({ver_str}, community: {community})")


def cmd_harden(driver):
    """Enable recommended security features in one shot."""
    login(driver)
    print("Hardening switch configuration...\n")

    health = fetch_health_data(driver)

    steps = [
        ("STP (RSTP)", "stp_enabled", lambda: cmd_stp(driver, True)),
        ("Loopback Detection", "lbd_enabled", lambda: cmd_lbd(driver, True)),
        ("IGMP Snooping", "igmp_enabled", lambda: cmd_igmp(driver, True)),
        ("Storm Control", "storm_enabled", lambda: cmd_storm(driver, True)),
        ("DDP (disable)", "ddp_enabled", lambda: cmd_ddp(driver, False)),
    ]

    changed = 0
    for name, key, action in steps:
        # For DDP, we want it disabled (inverted check)
        if key == "ddp_enabled":
            if health.get(key):
                action()
                changed += 1
            else:
                print(f"D-Link Discovery Protocol already disabled [skip]")
        else:
            if not health.get(key):
                action()
                changed += 1
            else:
                print(f"{name} already enabled [skip]")

    if changed > 0:
        print(f"\n{changed} feature(s) changed — run 'save' to persist across reboots")
    else:
        print("\nAll security features already configured — nothing to do")


def cmd_restore(driver, saved_file, dry_run=False):
    """Apply a saved JSON dump to the switch. Restores VLANs, PVIDs, and features."""
    with open(saved_file) as f:
        saved = json.load(f)

    login(driver)
    mode = "DRY RUN — " if dry_run else ""
    print(f"{mode}Restoring config from {saved_file}...\n")

    # Read current state to diff
    qdata = fetch_qvlan_data(driver)
    health = fetch_health_data(driver)
    changes = 0

    # Restore VLANs
    saved_vlans = {v["vid"]: v for v in saved.get("vlans", [])}
    live_vlans = {v["vid"]: v for v in qdata["vlans"]}

    for vid, sv in saved_vlans.items():
        if vid not in live_vlans or sv.get("membership") != live_vlans[vid].get("membership"):
            untagged = [int(p.replace("eth", "")) for p in sv.get("untagged", [])]
            tagged = [int(p.replace("eth", "")) for p in sv.get("tagged", [])]
            if untagged or tagged:
                print(f"  {'Would restore' if dry_run else 'Restoring'} VLAN {vid} ({sv.get('name', '')})")
                if not dry_run:
                    _apply_vlan(driver, vid, sv.get("name", ""), untagged, tagged)
                changes += 1

    # Restore PVIDs
    saved_pvids = saved.get("pvids", [])
    if saved_pvids and saved_pvids != qdata["pvids"]:
        changed_pvids = [(i+1, saved_pvids[i], qdata["pvids"][i]) for i in range(min(len(saved_pvids), len(qdata["pvids"]))) if saved_pvids[i] != qdata["pvids"][i]]
        if changed_pvids:
            print(f"  {'Would restore' if dry_run else 'Restoring'} PVIDs: {', '.join(f'eth{p}={v}' for p, v, _ in changed_pvids)}")
            if not dry_run:
                nav_page_stay(driver, PAGES["vlan"])
                driver.find_element(By.ID, "btnAsyPvid").click()
                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]"))
                )
                pvid_inputs = driver.find_elements(By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]")
                for i, pvid in enumerate(saved_pvids):
                    if i < len(pvid_inputs):
                        pvid_inputs[i].clear()
                        pvid_inputs[i].send_keys(str(pvid))
                old_text = driver.find_element(By.TAG_NAME, "body").text
                driver.find_element(By.ID, "PvidApply").click()
                _wait_for_submit(driver, old_text)
                leave_frame(driver)
            changes += 1

    # Restore features
    saved_feat = saved.get("features", {})
    feature_cmds = [
        ("stp", "stp_enabled", lambda e: cmd_stp(driver, e)),
        ("lbd", "lbd_enabled", lambda e: cmd_lbd(driver, e)),
        ("igmp", "igmp_enabled", lambda e: cmd_igmp(driver, e)),
        ("storm_control", "storm_enabled", lambda e: cmd_storm(driver, e, saved_feat.get("storm_threshold", 1000))),
        ("jumbo", "jumbo_enabled", lambda e: cmd_jumbo(driver, e)),
        ("eee", "eee_enabled", lambda e: cmd_eee(driver, e)),
        ("ddp", "ddp_enabled", lambda e: cmd_ddp(driver, e)),
    ]
    for feat_key, health_key, action in feature_cmds:
        saved_val = saved_feat.get(feat_key)
        live_val = health.get(health_key)
        if saved_val is not None and saved_val != live_val:
            print(f"  {'Would restore' if dry_run else 'Restoring'} {feat_key}: {live_val} -> {saved_val}")
            if not dry_run:
                action(saved_val)
            changes += 1

    # Restore management VLAN
    saved_mgmt = saved.get("mgmt", {})
    if saved_mgmt.get("vid") and saved_mgmt["vid"] != qdata["mgmt_vid"]:
        print(f"  {'Would restore' if dry_run else 'Restoring'} management VLAN: {saved_mgmt['vid']}")
        if not dry_run:
            cmd_mgmt_vlan(driver, saved_mgmt["vid"])
        changes += 1

    if changes > 0:
        if dry_run:
            print(f"\n{changes} change(s) would be applied (dry run — nothing changed)")
        else:
            print(f"\n{changes} change(s) applied — run 'save' to persist")
    else:
        print("No changes needed — live config matches saved dump")


def cmd_watch(driver, interval=10):
    """Live-updating status display."""
    login(driver)
    try:
        while True:
            # Clear screen
            print("\033[2J\033[H", end="")

            qdata = fetch_qvlan_data(driver)
            health = fetch_health_data(driver)
            stats_text = nav_page(driver, PAGES["statistics"])

            print(f"  IP: {SWITCH_IP}  (refreshing every {interval}s, Ctrl+C to stop)")
            print()

            # Port summary
            print("┌──────┬──────┬──────────┬────────────┬────────────┐")
            print("│ Port │ Link │ Speed    │ TX OK      │ RX OK      │")
            print("├──────┼──────┼──────────┼────────────┼────────────┤")
            for i, p in enumerate(health.get("ports", [])):
                port = f"eth{i+1}".ljust(4)
                link = "Up  " if p["link"] else "Down"
                speed_map = {0: "—", 1: "10M H", 2: "10M F", 3: "100M H", 4: "100M F", 5: "1000M F"}
                speed = speed_map.get(p["speed"], "Auto").ljust(8)
                # Find stats for this port
                tx = rx = "—"
                for line in stats_text.split("\n"):
                    m = re.match(rf"eth{i+1}\s+(\d+)\s+\d+\s+(\d+)\s+\d+", line.strip())
                    if m:
                        tx = m.group(1).rjust(10)
                        rx = m.group(2).rjust(10)
                print(f"│ {port} │ {link} │ {speed} │ {tx} │ {rx} │")
            print("└──────┴──────┴──────────┴────────────┴────────────┘")

            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped.")


def cmd_reset(driver):
    """Factory reset the switch."""
    confirm = input("FACTORY RESET? This erases ALL configuration. [type 'yes' to confirm] ")
    if confirm != "yes":
        print("Aborted.")
        return
    login(driver)
    nav_page_stay(driver, PAGES["reset"])

    # Select "reset all" (option 2)
    radio = driver.find_elements(By.CSS_SELECTOR, "input[name=reset][value='2']")
    if radio:
        driver.execute_script("arguments[0].click();", radio[0])

    driver.execute_script("submitForm(document.forms['formReset'], 'reset.cgi');")
    leave_frame(driver)
    print("Switch is resetting to factory defaults...")


def cmd_dump(driver):
    """Dump full switch config as JSON."""
    login(driver)

    # Device info
    info_text = nav_page(driver, PAGES["device_info"])
    device = {"ip": SWITCH_IP}
    for line in info_text.split("\n"):
        line = line.strip()
        if "MAC Address" in line:
            device["mac"] = line.split("MAC Address")[-1].strip()
        if "System Up Time" in line:
            device["uptime"] = line.split("System Up Time")[-1].strip()
        if "Firmware Version" in line:
            device["firmware"] = line.split("Firmware Version")[-1].split("Serial")[0].strip()

    # VLAN data
    qdata = fetch_qvlan_data(driver)

    # Health data
    health = fetch_health_data(driver)

    # Stats
    stats_text = nav_page(driver, PAGES["statistics"])
    stats = []
    for line in stats_text.split("\n"):
        m = re.match(r"(eth\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line.strip())
        if m:
            stats.append({
                "port": m.group(1),
                "tx_ok": int(m.group(2)),
                "tx_err": int(m.group(3)),
                "rx_ok": int(m.group(4)),
                "rx_err": int(m.group(5)),
            })

    config = {
        "device": device,
        "vlans": qdata["vlans"],
        "pvids": qdata["pvids"],
        "vlan_enabled": qdata["vlan_enabled"],
        "mgmt": {
            "enabled": qdata["mgmt_enabled"],
            "vid": qdata["mgmt_vid"],
        },
        "ports": health.get("ports", []),
        "features": {
            "stp": health.get("stp_enabled", False),
            "rstp": health.get("rstp_mode", False),
            "lbd": health.get("lbd_enabled", False),
            "igmp": health.get("igmp_enabled", False),
            "storm_control": health.get("storm_enabled", False),
            "storm_threshold": health.get("storm_threshold", 0),
            "mirror": health.get("mirror_enabled", False),
            "jumbo": health.get("jumbo_enabled", False),
            "eee": health.get("eee_enabled", False),
            "ddp": health.get("ddp_enabled", False),
        },
        "ip": {
            "dhcp": health.get("ip_dhcp", False),
            "address": health.get("ip_addr", ""),
            "mask": health.get("ip_mask", ""),
            "gateway": health.get("ip_gw", ""),
        },
        "port_security": health.get("port_security", []),
        "bandwidth": health.get("bandwidth", []),
        "qos_priorities": health.get("qos_priorities", []),
        "trunk_groups": health.get("trunk_groups", []),
        "statistics": stats,
    }

    print(json.dumps(config, indent=2))


def cmd_diff(driver, saved_file):
    """Compare live switch config against a saved JSON dump."""
    with open(saved_file) as f:
        saved = json.load(f)

    login(driver)
    qdata = fetch_qvlan_data(driver)
    health = fetch_health_data(driver)

    diffs = []

    # Compare VLANs
    saved_vlans = {v["vid"]: v for v in saved.get("vlans", [])}
    live_vlans = {v["vid"]: v for v in qdata["vlans"]}

    for vid in sorted(set(list(saved_vlans.keys()) + list(live_vlans.keys()))):
        if vid not in live_vlans:
            diffs.append(f"- VLAN {vid} ({saved_vlans[vid].get('name', '')}) removed")
        elif vid not in saved_vlans:
            diffs.append(f"+ VLAN {vid} ({live_vlans[vid].get('name', '')}) added")
        else:
            s, l = saved_vlans[vid], live_vlans[vid]
            if s.get("name") != l.get("name"):
                diffs.append(f"~ VLAN {vid} name: '{s.get('name')}' -> '{l.get('name')}'")
            if s.get("membership") != l.get("membership"):
                diffs.append(f"~ VLAN {vid} membership: {s.get('membership')} -> {l.get('membership')}")

    # Compare PVIDs
    saved_pvids = saved.get("pvids", [])
    live_pvids = qdata["pvids"]
    for i in range(max(len(saved_pvids), len(live_pvids))):
        sp = saved_pvids[i] if i < len(saved_pvids) else None
        lp = live_pvids[i] if i < len(live_pvids) else None
        if sp != lp:
            diffs.append(f"~ eth{i+1} PVID: {sp} -> {lp}")

    # Compare features
    saved_feat = saved.get("features", {})
    live_feat = {
        "stp": health.get("stp_enabled", False),
        "lbd": health.get("lbd_enabled", False),
        "igmp": health.get("igmp_enabled", False),
        "storm_control": health.get("storm_enabled", False),
        "mirror": health.get("mirror_enabled", False),
        "jumbo": health.get("jumbo_enabled", False),
        "eee": health.get("eee_enabled", False),
        "ddp": health.get("ddp_enabled", False),
    }
    for key in sorted(set(list(saved_feat.keys()) + list(live_feat.keys()))):
        sv = saved_feat.get(key)
        lv = live_feat.get(key)
        if sv is not None and lv is not None and sv != lv:
            diffs.append(f"~ {key}: {sv} -> {lv}")

    # Compare management VLAN
    saved_mgmt = saved.get("mgmt", {})
    if saved_mgmt.get("vid") != qdata["mgmt_vid"]:
        diffs.append(f"~ management VLAN: {saved_mgmt.get('vid')} -> {qdata['mgmt_vid']}")
    if saved_mgmt.get("enabled") != qdata["mgmt_enabled"]:
        diffs.append(f"~ management enabled: {saved_mgmt.get('enabled')} -> {qdata['mgmt_enabled']}")

    # Compare IP
    saved_ip = saved.get("ip", {})
    if saved_ip.get("address") != health.get("ip_addr"):
        diffs.append(f"~ IP: {saved_ip.get('address')} -> {health.get('ip_addr')}")
    if saved_ip.get("dhcp") != health.get("ip_dhcp"):
        diffs.append(f"~ DHCP: {saved_ip.get('dhcp')} -> {health.get('ip_dhcp')}")

    if diffs:
        print(f"Changes from {saved_file}:\n")
        for d in diffs:
            print(f"  {d}")
        print(f"\n{len(diffs)} difference(s) found")
    else:
        print("No differences — live config matches saved dump")


def cmd_compare(ip1, ip2):
    """Compare configs of two live switches."""
    global SWITCH_IP, _logged_in

    configs = {}
    for ip in [ip1, ip2]:
        SWITCH_IP = ip
        _logged_in = False
        driver = create_driver()
        try:
            login(driver)
            qdata = fetch_qvlan_data(driver)
            health = fetch_health_data(driver)
            configs[ip] = {"qdata": qdata, "health": health}
        finally:
            driver.quit()
            _logged_in = False

    q1, q2 = configs[ip1]["qdata"], configs[ip2]["qdata"]
    h1, h2 = configs[ip1]["health"], configs[ip2]["health"]

    diffs = []

    # Compare VLANs
    v1 = {v["vid"]: v for v in q1["vlans"]}
    v2 = {v["vid"]: v for v in q2["vlans"]}
    for vid in sorted(set(list(v1.keys()) + list(v2.keys()))):
        in1 = vid in v1
        in2 = vid in v2
        if in1 and not in2:
            diffs.append(f"VLAN {vid} ({v1[vid].get('name', '')}): only on {ip1}")
        elif in2 and not in1:
            diffs.append(f"VLAN {vid} ({v2[vid].get('name', '')}): only on {ip2}")
        elif v1[vid].get("membership") != v2[vid].get("membership"):
            diffs.append(f"VLAN {vid} membership: {ip1}={v1[vid]['membership']} {ip2}={v2[vid]['membership']}")

    # Compare features
    feat_keys = ["stp_enabled", "lbd_enabled", "igmp_enabled", "storm_enabled",
                 "mirror_enabled", "jumbo_enabled", "eee_enabled", "ddp_enabled"]
    for key in feat_keys:
        if h1.get(key) != h2.get(key):
            name = key.replace("_enabled", "").replace("_", " ")
            diffs.append(f"{name}: {ip1}={h1.get(key)} {ip2}={h2.get(key)}")

    # Compare management VLAN
    if q1["mgmt_vid"] != q2["mgmt_vid"]:
        diffs.append(f"mgmt VLAN: {ip1}={q1['mgmt_vid']} {ip2}={q2['mgmt_vid']}")

    print(f"Comparing {ip1} vs {ip2}:\n")
    if diffs:
        for d in diffs:
            print(f"  {d}")
        print(f"\n{len(diffs)} difference(s)")
    else:
        print("  Configs are identical")


def cmd_history(log_file, filter_ip=None, filter_cmd=None, limit=50):
    """Show change history from audit log."""
    if not os.path.exists(log_file):
        print(f"No audit log found at {log_file}")
        return
    lines = []
    with open(log_file) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 3)
            if len(parts) < 3:
                continue
            ts, ip, cmd = parts[0], parts[1], parts[2]
            args = parts[3] if len(parts) > 3 else ""
            if filter_ip and ip != filter_ip:
                continue
            if filter_cmd and cmd != filter_cmd:
                continue
            lines.append((ts, ip, cmd, args))

    if not lines:
        print("No matching entries")
        return

    for ts, ip, cmd, args in lines[-limit:]:
        print(f"  {_dim(ts)}  {ip}  {_bold(cmd)} {args}")
    print(f"\n{len(lines)} entries (showing last {min(limit, len(lines))})")


def cmd_backup_all(ips, password, output_dir):
    """Dump all switches to dated JSON files in a directory."""
    global SWITCH_IP, SWITCH_PASS, _logged_in
    os.makedirs(output_dir, exist_ok=True)
    date_str = datetime.now().strftime("%Y%m%d-%H%M%S")

    for ip in ips:
        SWITCH_IP = ip
        SWITCH_PASS = password
        _logged_in = False
        safe_ip = ip.replace(".", "-")
        filename = os.path.join(output_dir, f"{safe_ip}_{date_str}.json")
        print(f"Backing up {ip} -> {filename}")
        driver = create_driver()
        try:
            # Capture dump output
            import io
            old_stdout = sys.stdout
            sys.stdout = buf = io.StringIO()
            cmd_dump(driver)
            sys.stdout = old_stdout
            with open(filename, "w") as f:
                f.write(buf.getvalue())
            print(f"  {_green('OK')}")
        except Exception as e:
            sys.stdout = old_stdout
            print(f"  {_red('FAILED')}: {e}")
        finally:
            driver.quit()
            _logged_in = False

    print(f"\nBackups saved to {output_dir}/")


def cmd_template(saved_file, output=None):
    """Generate a batch command file from a JSON dump."""
    with open(saved_file) as f:
        config = json.load(f)

    lines = []
    lines.append(f"# Generated from {saved_file}")
    lines.append(f"# {datetime.now().isoformat(timespec='seconds')}")
    lines.append("")

    # VLANs
    for v in config.get("vlans", []):
        vid = v["vid"]
        name = v.get("name", "")
        untagged = [p.replace("eth", "") for p in v.get("untagged", [])]
        tagged = [p.replace("eth", "") for p in v.get("tagged", [])]
        if not untagged and not tagged:
            continue
        parts = []
        if untagged:
            parts.append(f"U:{','.join(untagged)}")
        if tagged:
            parts.append(f"T:{','.join(tagged)}")
        spec = ",".join(parts)
        lines.append(f"vlan-add {vid} {name or f'VLAN{vid}'} {spec}")

    # PVIDs
    pvids = config.get("pvids", [])
    if pvids:
        lines.append("")
        for i, pvid in enumerate(pvids):
            lines.append(f"pvid {i+1} {pvid}")

    # Management VLAN
    mgmt = config.get("mgmt", {})
    if mgmt.get("vid"):
        lines.append(f"\nmgmt-vlan {mgmt['vid']}")

    # Features
    feat = config.get("features", {})
    lines.append("")
    for name, key in [("stp", "stp"), ("lbd", "lbd"), ("igmp", "igmp"),
                      ("ddp", "ddp"), ("jumbo", "jumbo"), ("eee", "eee")]:
        val = feat.get(key)
        if val is not None:
            lines.append(f"{name} {'on' if val else 'off'}")
    if feat.get("storm_control"):
        threshold = feat.get("storm_threshold", 1000)
        lines.append(f"storm on {threshold}")
    else:
        lines.append("storm off")

    # IP
    ip_cfg = config.get("ip", {})
    if ip_cfg.get("address") and not ip_cfg.get("dhcp"):
        lines.append(f"\nip {ip_cfg['address']} {ip_cfg.get('mask', '255.255.255.0')} {ip_cfg.get('gateway', '')}")

    lines.append("\nsave")

    text = "\n".join(lines) + "\n"
    if output:
        with open(output, "w") as f:
            f.write(text)
        print(f"Template written to {output}")
    else:
        print(text)


def cmd_prometheus(driver, port=9100):
    """Start a Prometheus metrics exporter on the given port."""
    from http.server import HTTPServer, BaseHTTPRequestHandler

    login(driver)

    class MetricsHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/metrics":
                self.send_response(404)
                self.end_headers()
                return

            try:
                qdata = fetch_qvlan_data(driver)
                health = fetch_health_data(driver)
                stats_text = nav_page(driver, PAGES["statistics"])
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(f"Error: {e}\n".encode())
                return

            lines = []
            lines.append("# HELP switch_port_tx_ok Total transmitted packets")
            lines.append("# TYPE switch_port_tx_ok counter")
            lines.append("# HELP switch_port_rx_ok Total received packets")
            lines.append("# TYPE switch_port_rx_ok counter")
            lines.append("# HELP switch_port_tx_errors Total transmit errors")
            lines.append("# TYPE switch_port_tx_errors counter")
            lines.append("# HELP switch_port_rx_errors Total receive errors")
            lines.append("# TYPE switch_port_rx_errors counter")
            lines.append("# HELP switch_port_link Port link status (1=up, 0=down)")
            lines.append("# TYPE switch_port_link gauge")
            lines.append("# HELP switch_feature_enabled Feature enabled (1=on, 0=off)")
            lines.append("# TYPE switch_feature_enabled gauge")

            for line in stats_text.split("\n"):
                m = re.match(r"(eth\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line.strip())
                if m:
                    port_name = m.group(1)
                    lines.append(f'switch_port_tx_ok{{port="{port_name}"}} {m.group(2)}')
                    lines.append(f'switch_port_tx_errors{{port="{port_name}"}} {m.group(3)}')
                    lines.append(f'switch_port_rx_ok{{port="{port_name}"}} {m.group(4)}')
                    lines.append(f'switch_port_rx_errors{{port="{port_name}"}} {m.group(5)}')

            for i, p in enumerate(health.get("ports", [])):
                port_name = f"eth{i+1}"
                lines.append(f'switch_port_link{{port="{port_name}"}} {1 if p["link"] else 0}')

            for feat, key in [("stp", "stp_enabled"), ("lbd", "lbd_enabled"),
                              ("igmp", "igmp_enabled"), ("storm", "storm_enabled"),
                              ("ddp", "ddp_enabled")]:
                lines.append(f'switch_feature_enabled{{feature="{feat}"}} {1 if health.get(key) else 0}')

            body = "\n".join(lines) + "\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, format, *args):
            pass  # Suppress request logging

    server = HTTPServer(("0.0.0.0", port), MetricsHandler)
    print(f"Prometheus exporter running on http://0.0.0.0:{port}/metrics")
    print("Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.server_close()


def cmd_webhook(driver, url):
    """Check for issues and POST to webhook URL if any found."""
    import urllib.request

    login(driver)
    qdata = fetch_qvlan_data(driver)
    stats_text = nav_page(driver, PAGES["statistics"])
    health = fetch_health_data(driver)
    issues, suggestions = analyze_config(qdata, stats_text, health)

    if not issues and not suggestions:
        print("No issues — webhook not triggered")
        return

    payload = json.dumps({
        "switch_ip": SWITCH_IP,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "issues": issues,
        "suggestions": suggestions,
    }).encode()

    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            print(f"Webhook sent ({len(issues)} issues, {len(suggestions)} suggestions) -> {resp.status}")
    except Exception as e:
        print(f"{_red('ERROR')}: Webhook failed: {e}")


def cmd_cable_diag(driver, port):
    """Run cable diagnostics on a port."""
    if port < 1:
        print(f"{_red('ERROR')}: Invalid port {port}")
        return
    login(driver)
    nav_page_stay(driver, PAGES["cable_diag"])

    # Select port
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=port]")
    if not sel:
        sel = driver.find_elements(By.TAG_NAME, "select")
    if sel:
        driver.execute_script(f"arguments[0].selectedIndex = {port - 1};", sel[0])

    # Click Test button
    buttons = driver.find_elements(By.CSS_SELECTOR, "input[type=button]")
    for btn in buttons:
        val = btn.get_attribute("value") or ""
        if "test" in val.lower():
            btn.click()
            break

    # Wait for results
    WebDriverWait(driver, 15).until(
        lambda d: any(
            kw in d.find_element(By.TAG_NAME, "body").text.lower()
            for kw in ["ok", "open", "short", "no cable", "fail"]
        )
    )

    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)

    # Parse result
    for line in text.split("\n"):
        line = line.strip()
        if re.match(r"eth\d+", line) or "OK" in line or "Open" in line or "Short" in line or "No Cable" in line:
            print(line)


def cmd_fdb(driver, port_filter=None):
    """Show the MAC address table (forwarding database)."""
    login(driver)
    nav_page_stay(driver, PAGES["dynamic_fdb"])

    # Select port (0 = All)
    port_idx = 0 if port_filter is None else port_filter
    sel = driver.find_elements(By.CSS_SELECTOR, "select[name=searchport]")
    if sel:
        driver.execute_script(f"arguments[0].selectedIndex = {port_idx};", sel[0])

    # Click Find
    _submit_and_wait(driver, "find", "dft_sel_port.cgi")

    # Parse the results from the page text
    text = driver.find_element(By.TAG_NAME, "body").text
    leave_frame(driver)

    entries = []
    for line in text.split("\n"):
        # Match lines like: 1 eth1 3C-33-32-63-01-A0 10 Dynamic
        m = re.match(r"\s*(\d+)\s+(eth\d+)\s+([0-9A-Fa-f-]{17})\s+(\d+)\s+(\w+)", line.strip())
        if m:
            entries.append({
                "id": m.group(1),
                "port": m.group(2),
                "mac": m.group(3),
                "vid": m.group(4),
                "type": m.group(5),
            })

    if JSON_OUTPUT:
        print(json.dumps(entries, indent=2))
        return

    if not entries:
        print("No MAC addresses found")
        return

    print(f"\n{'Port':<6} {'MAC Address':<20} {'VLAN':<6} {'Type':<10}")
    print(f"{'─'*6} {'─'*20} {'─'*6} {'─'*10}")
    for e in entries:
        print(f"{e['port']:<6} {e['mac']:<20} {e['vid']:<6} {e['type']:<10}")
    print(f"\n{len(entries)} entries")


def cmd_export_csv(driver, output=None):
    """Export port stats, VLAN membership, and feature states as CSV."""
    import csv
    import io

    login(driver)
    qdata = fetch_qvlan_data(driver)
    health = fetch_health_data(driver)
    stats_text = nav_page(driver, PAGES["statistics"])

    buf = io.StringIO() if output is None else open(output, "w", newline="")
    writer = csv.writer(buf)

    # Port stats sheet
    writer.writerow(["# Port Status"])
    writer.writerow(["Port", "Link", "Speed", "Enabled", "Flow Control", "Description",
                     "PVID", "TX OK", "TX Err", "RX OK", "RX Err"])
    speed_map = {0: "Auto", 1: "10M Half", 2: "10M Full", 3: "100M Half", 4: "100M Full", 5: "1000M Full"}

    stats = {}
    for line in stats_text.split("\n"):
        m = re.match(r"(eth\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line.strip())
        if m:
            stats[m.group(1)] = (m.group(2), m.group(3), m.group(4), m.group(5))

    for i, p in enumerate(health.get("ports", [])):
        port = f"eth{i+1}"
        pvid = qdata["pvids"][i] if i < len(qdata["pvids"]) else ""
        st = stats.get(port, ("", "", "", ""))
        writer.writerow([
            port,
            "Up" if p["link"] else "Down",
            speed_map.get(p["speed"], ""),
            "Yes" if p["enabled"] else "No",
            "Yes" if p["flow_control"] else "No",
            p.get("description", ""),
            pvid,
            st[0], st[1], st[2], st[3],
        ])

    # VLAN sheet
    writer.writerow([])
    writer.writerow(["# VLANs"])
    writer.writerow(["VID", "Name", "Untagged", "Tagged", "Membership"])
    for v in qdata["vlans"]:
        writer.writerow([
            v["vid"], v["name"],
            ",".join(v["untagged"]), ",".join(v["tagged"]),
            v["membership"],
        ])

    # Features
    writer.writerow([])
    writer.writerow(["# Features"])
    writer.writerow(["Feature", "Enabled"])
    for name, key in [("STP", "stp_enabled"), ("LBD", "lbd_enabled"),
                      ("IGMP", "igmp_enabled"), ("Storm Control", "storm_enabled"),
                      ("Mirroring", "mirror_enabled"), ("Jumbo", "jumbo_enabled"),
                      ("EEE", "eee_enabled"), ("DDP", "ddp_enabled")]:
        writer.writerow([name, "Yes" if health.get(key) else "No"])

    if output:
        buf.close()
        print(f"Exported to {output}")
    else:
        print(buf.getvalue(), end="")


def cmd_clone(src_ip, dst_ip, password):
    """Clone config from one switch to another."""
    global SWITCH_IP, SWITCH_PASS, _logged_in
    import io

    # Dump source
    print(f"Reading config from {src_ip}...")
    SWITCH_IP = src_ip
    SWITCH_PASS = password
    _logged_in = False
    driver = create_driver()
    try:
        old_stdout = sys.stdout
        sys.stdout = buf = io.StringIO()
        cmd_dump(driver)
        sys.stdout = old_stdout
        dump_json = buf.getvalue()
    finally:
        driver.quit()
        _logged_in = False

    # Write temp file
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write(dump_json)
        tmp_path = f.name

    # Restore to destination
    print(f"Applying config to {dst_ip}...")
    SWITCH_IP = dst_ip
    _logged_in = False
    driver = create_driver()
    try:
        cmd_restore(driver, tmp_path)
        print(f"\nClone complete. Run 'save' on {dst_ip} to persist.")
    finally:
        driver.quit()
        _logged_in = False
        os.unlink(tmp_path)


def analyze_config(qdata, stats_text, health=None):
    """Analyze VLAN/port config and return (issues, suggestions) lists.

    Pure function — no driver or network access needed.
    health is optional data from fetch_health_data for deeper checks.
    """
    vlans = qdata["vlans"]
    pvids = {i + 1: v for i, v in enumerate(qdata["pvids"])}
    num_ports = len(qdata["pvids"])

    issues = []
    suggestions = []

    # Check for unused VLAN 1
    vlan1 = next((v for v in vlans if v["vid"] == 1), None)
    if vlan1 and not vlan1["untagged"] and not vlan1["tagged"]:
        suggestions.append("VLAN 1 is empty — consider deleting it to reduce clutter")

    # Check PVID matches untagged membership
    for port, pvid in pvids.items():
        untagged_vlans = [v["vid"] for v in vlans if f"eth{port}" in v.get("untagged", [])]
        if untagged_vlans and pvid not in untagged_vlans:
            issues.append(f"eth{port} PVID={pvid} but untagged in VLAN(s) {untagged_vlans} — PVID mismatch!")
        if not untagged_vlans:
            tagged_vlans = [v["vid"] for v in vlans if f"eth{port}" in v.get("tagged", [])]
            if tagged_vlans:
                pass  # Trunk port — no untagged is fine
            else:
                issues.append(f"eth{port} is not a member of any VLAN!")

    # Check for ports untagged in multiple VLANs
    for port in range(1, num_ports + 1):
        pname = f"eth{port}"
        untagged_in = [v["vid"] for v in vlans if pname in v.get("untagged", [])]
        if len(untagged_in) > 1:
            issues.append(f"eth{port} is untagged in multiple VLANs: {untagged_in} — only one allowed!")

    # Check trunk ports have all VLANs
    all_vids = [v["vid"] for v in vlans if v["vid"] != 1]
    for port in range(1, num_ports + 1):
        pname = f"eth{port}"
        tagged_in = [v["vid"] for v in vlans if pname in v.get("tagged", [])]
        untagged_in = [v["vid"] for v in vlans if pname in v.get("untagged", [])]
        if len(tagged_in) >= 2:
            missing = set(all_vids) - set(tagged_in) - set(untagged_in)
            if missing:
                suggestions.append(f"eth{port} looks like a trunk but missing VLANs: {sorted(missing)}")

    # Check management VLAN
    if not qdata["mgmt_enabled"]:
        issues.append("Management VLAN is disabled — switch is accessible on all VLANs!")
    else:
        mgmt_vid = qdata["mgmt_vid"]
        mgmt_vlan = next((v for v in vlans if v["vid"] == mgmt_vid), None)
        if not mgmt_vlan:
            issues.append(f"Management VLAN {mgmt_vid} doesn't exist!")

    # Check for inactive ports and error counters
    for line in stats_text.split("\n"):
        m = re.match(r"(eth\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line.strip())
        if m:
            port = m.group(1)
            tx = int(m.group(2))
            tx_err = int(m.group(3))
            rx = int(m.group(4))
            rx_err = int(m.group(5))
            if tx == 0 and rx == 0:
                suggestions.append(f"{port} has zero traffic — unused or disconnected")
            if tx_err > 0 or rx_err > 0:
                issues.append(f"{port} has errors — TX errors: {tx_err}, RX errors: {rx_err}")

    # ── Extended checks (require health data) ──
    if not health:
        return issues, suggestions

    # Port link/state checks
    for i, p in enumerate(health.get("ports", [])):
        port = i + 1
        if not p["enabled"]:
            issues.append(f"eth{port} is administratively disabled")
        if p["flow_control"]:
            suggestions.append(f"eth{port} has flow control enabled — can cause head-of-line blocking")

    # STP
    if not health.get("stp_enabled"):
        suggestions.append("STP is disabled — no loop protection at layer 2")

    # Loopback detection
    if not health.get("lbd_enabled") and not health.get("stp_enabled"):
        issues.append("Both STP and loopback detection are disabled — no loop protection!")
    for i, lbd in enumerate(health.get("lbd_ports", [])):
        if lbd.get("loop"):
            issues.append(f"eth{i+1} loop detected by loopback detection!")

    # IGMP snooping
    if not health.get("igmp_enabled") and len(vlans) > 1:
        suggestions.append("IGMP snooping is disabled — multicast will flood all ports in each VLAN")

    # Mirroring
    if health.get("mirror_enabled"):
        src = health.get("mirror_src", "00000000")
        mirrored = [f"eth{i+1}" for i, ch in enumerate(src) if ch == "1"]
        if mirrored:
            suggestions.append(f"Port mirroring is active (source: {','.join(mirrored)}) — performance impact")
        else:
            suggestions.append("Port mirroring is enabled but no source ports configured")

    # Storm control
    if not health.get("storm_enabled"):
        suggestions.append("Storm control is disabled — broadcast storms will not be throttled")

    # Port security
    any_portsec = any(ps["enabled"] for ps in health.get("port_security", []))
    if not any_portsec:
        suggestions.append("Port security is disabled on all ports — no MAC address limiting")

    # Bandwidth limits
    for i, bw in enumerate(health.get("bandwidth", [])):
        if bw["in_limit"] > 0 or bw["out_limit"] > 0:
            suggestions.append(f"eth{i+1} has bandwidth limits (in={bw['in_limit']}kbps out={bw['out_limit']}kbps)")

    # IP config
    if health.get("ip_dhcp"):
        suggestions.append("Switch IP is set via DHCP — consider static IP for management stability")

    # DDP (D-Link Discovery Protocol)
    if health.get("ddp_enabled"):
        suggestions.append("D-Link Discovery Protocol is enabled — exposes switch to discovery on the network")

    # Trunk groups
    for i, group in enumerate(health.get("trunk_groups", [])):
        members = [f"eth{j+1}" for j, ch in enumerate(group) if ch != "0"]
        if members:
            # Trunk members should have identical VLAN membership
            first_member = int(members[0].replace("eth", ""))
            first_vlans = set()
            for v in vlans:
                if f"eth{first_member}" in v["untagged"] or f"eth{first_member}" in v["tagged"]:
                    first_vlans.add(v["vid"])
            for m in members[1:]:
                mp = int(m.replace("eth", ""))
                m_vlans = set()
                for v in vlans:
                    if f"eth{mp}" in v["untagged"] or f"eth{mp}" in v["tagged"]:
                        m_vlans.add(v["vid"])
                if m_vlans != first_vlans:
                    issues.append(f"Trunk group {i+1} members {members[0]} and {m} have different VLAN membership!")

    return issues, suggestions


def cmd_recommend(driver):
    """Analyze current config and suggest improvements."""
    login(driver)
    print("Analyzing switch configuration...\n")

    qdata = fetch_qvlan_data(driver)
    stats_text = nav_page(driver, PAGES["statistics"])
    health = fetch_health_data(driver)

    issues, suggestions = analyze_config(qdata, stats_text, health)

    # Print results
    if issues:
        print(_red("⚠  ISSUES FOUND:"))
        for issue in issues:
            print(f"   {_red('•')} {issue}")
        print()

    if suggestions:
        print(_yellow("💡 SUGGESTIONS:"))
        for s in suggestions:
            print(f"   {_yellow('•')} {s}")
        print()

    if not issues and not suggestions:
        print("✓ Configuration looks good — no issues or suggestions.")


def cmd_fix(driver, auto=False):
    """Analyze config and apply available fixes."""
    login(driver)
    print("Analyzing switch configuration...\n")

    qdata = fetch_qvlan_data(driver)
    stats_text = nav_page(driver, PAGES["statistics"])
    health = fetch_health_data(driver)
    issues, suggestions = analyze_config(qdata, stats_text, health)

    if not issues and not suggestions:
        print("✓ Configuration looks good — nothing to fix.")
        return

    # Build list of auto-fixable items
    fixes = []

    if not health.get("stp_enabled"):
        fixes.append(("Enable STP (RSTP)", lambda: cmd_stp(driver, True)))
    if not health.get("lbd_enabled"):
        fixes.append(("Enable loopback detection", lambda: cmd_lbd(driver, True)))
    if not health.get("igmp_enabled") and len(qdata["vlans"]) > 1:
        fixes.append(("Enable IGMP snooping", lambda: cmd_igmp(driver, True)))
    if not health.get("storm_enabled"):
        fixes.append(("Enable storm control", lambda: cmd_storm(driver, True)))
    if health.get("ddp_enabled"):
        fixes.append(("Disable DDP", lambda: cmd_ddp(driver, False)))

    # Empty VLAN 1
    vlan1 = next((v for v in qdata["vlans"] if v["vid"] == 1), None)
    if vlan1 and not vlan1["untagged"] and not vlan1["tagged"]:
        fixes.append(("Delete empty VLAN 1", lambda: cmd_vlan_delete(driver, 1)))

    # PVID mismatches (auto-fix: set PVID to match untagged VLAN)
    for port_num, pvid in enumerate(qdata["pvids"], 1):
        untagged_vlans = [v["vid"] for v in qdata["vlans"] if f"eth{port_num}" in v.get("untagged", [])]
        if untagged_vlans and pvid not in untagged_vlans:
            correct_vid = untagged_vlans[0]
            fixes.append((
                f"Fix eth{port_num} PVID: {pvid} -> {correct_vid} (match untagged VLAN)",
                lambda p=port_num, v=correct_vid: cmd_pvid(driver, p, v),
            ))

    if not fixes:
        # There are issues but none are auto-fixable
        print("Issues found but none are auto-fixable:\n")
        for i in issues:
            print(f"   {_red('•')} {i}")
        for s in suggestions:
            print(f"   {_yellow('•')} {s}")
        return

    print(f"Found {len(fixes)} auto-fixable item(s):\n")
    for i, (desc, _) in enumerate(fixes, 1):
        print(f"  {i}. {desc}")
    print()

    if not auto:
        confirm = input(f"Apply all {len(fixes)} fixes? [y/N] ").strip().lower()
        if confirm != "y":
            print("Aborted.")
            return

    applied = 0
    for desc, action in fixes:
        print(f"\n>>> {desc}")
        try:
            action()
            applied += 1
        except Exception as e:
            print(f"  {_red('FAILED')}: {e}")

    print(f"\n{applied}/{len(fixes)} fixes applied — run 'save' to persist")

    # Show remaining issues
    qdata = fetch_qvlan_data(driver)
    health = fetch_health_data(driver)
    remaining_issues, remaining_sugg = analyze_config(qdata, stats_text, health)
    remaining = len(remaining_issues) + len(remaining_sugg)
    if remaining > 0:
        print(f"{remaining} issue(s) remaining (run 'recommend' to see)")


def cmd_setup(driver):
    """Interactive first-run setup wizard."""
    print("╔══════════════════════════════════════════════════════════╗")
    print("║     D-Link DGS-1100-08V2 First-Run Setup Wizard        ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print()

    # Step 1: Connect
    print("Step 1: Connecting to switch...")
    login(driver)
    info = nav_page(driver, PAGES["device_info"])
    print(f"  Connected to {SWITCH_IP}")
    for line in info.split("\n"):
        if "Firmware" in line:
            print(f"  {line.strip()}")
    print()

    # Step 2: System name
    sysname = input("Step 2: System name (e.g., 'basement-switch') [skip]: ").strip()
    if sysname:
        _apply_sysname(driver, sysname)
        print(f"  System name set to '{sysname}'")
    print()

    # Step 3: Password
    change_pw = input("Step 3: Change admin password? [y/N]: ").strip().lower()
    if change_pw == "y":
        new_pw = input("  New password: ").strip()
        if new_pw:
            _apply_password(driver, new_pw)
            print(f"  Password changed. Update SWITCH_PASS env var for future runs!")
    print()

    # Step 4: VLANs
    print("Step 4: VLAN Setup")
    print("  Define your VLANs. Format: VID NAME")
    print("  Example: 10 HOME")
    print("  Enter blank line when done.")
    new_vlans = []
    while True:
        v = input("  VLAN> ").strip()
        if not v:
            break
        parts = v.split(None, 1)
        if len(parts) == 2:
            new_vlans.append((int(parts[0]), parts[1]))
        else:
            print("  Format: VID NAME (e.g., 10 HOME)")
    print()

    # Step 5: Port assignment
    if new_vlans:
        print("Step 5: Port Assignment")
        print("  For each port, specify: U=untagged, T=tagged, -=not member")
        print(f"  VLANs: {', '.join(f'{vid} ({name})' for vid, name in new_vlans)}")
        print()

        # Discover port count from switch data
        qdata = fetch_qvlan_data(driver)
        num_ports = max(len(qdata["pvids"]), 1)

        port_config = {}  # port -> {vid: 'U'|'T'|'0'}
        for port in range(1, num_ports + 1):
            assignments = input(f"  eth{port}: ").strip()
            if not assignments:
                continue
            # Parse like "10U 3T 4T" or "10U" etc
            port_config[port] = {}
            for a in assignments.split():
                m = re.match(r"(\d+)([UTut-])", a)
                if m:
                    vid = int(m.group(1))
                    mode = m.group(2).upper()
                    if mode == "-":
                        mode = "0"
                    port_config[port][vid] = mode

        # Apply VLANs
        print("\n  Applying VLAN configuration...")
        for vid, name in new_vlans:
            untagged = [p for p in range(1, num_ports + 1) if port_config.get(p, {}).get(vid) == "U"]
            tagged = [p for p in range(1, num_ports + 1) if port_config.get(p, {}).get(vid) == "T"]
            if untagged or tagged:
                print(f"  Adding VLAN {vid} ({name}): untagged={untagged} tagged={tagged}")
                _apply_vlan(driver, vid, name, untagged, tagged)

        # Set PVIDs
        print("\n  Setting PVIDs...")
        nav_page_stay(driver, PAGES["vlan"])
        driver.find_element(By.ID, "btnAsyPvid").click()
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]"))
        )
        pvid_inputs = driver.find_elements(By.CSS_SELECTOR, "form[name=formSetPVID] input[name=Pvid]")
        for port in range(1, len(pvid_inputs) + 1):
            # PVID = first untagged VLAN for this port
            for vid, name in new_vlans:
                if port_config.get(port, {}).get(vid) == "U":
                    pvid_inputs[port - 1].clear()
                    pvid_inputs[port - 1].send_keys(str(vid))
                    print(f"  eth{port} PVID={vid}")
                    break
        old_text = driver.find_element(By.TAG_NAME, "body").text
        driver.find_element(By.ID, "PvidApply").click()
        _wait_for_submit(driver, old_text)
        leave_frame(driver)
    print()

    # Step 6: Management VLAN
    mgmt_vid = input("Step 6: Management VLAN VID [skip]: ").strip()
    if mgmt_vid:
        cmd_mgmt_vlan(driver, int(mgmt_vid))
    print()

    # Step 7: IP
    new_ip = input("Step 7: Switch IP (e.g., 10.1.1.250) [skip]: ").strip()
    if new_ip:
        mask = input("  Subnet mask [255.255.255.0]: ").strip() or "255.255.255.0"
        gw = input("  Gateway: ").strip()
        if gw:
            cmd_ip(driver, new_ip, mask, gw)
    print()

    # Step 8: Harden
    do_harden = input("Step 8: Enable security features (STP, LBD, IGMP, storm control)? [Y/n]: ").strip().lower()
    if do_harden != "n":
        health = fetch_health_data(driver)
        for name, key, action in [
            ("STP (RSTP)", "stp_enabled", lambda: cmd_stp(driver, True)),
            ("Loopback Detection", "lbd_enabled", lambda: cmd_lbd(driver, True)),
            ("IGMP Snooping", "igmp_enabled", lambda: cmd_igmp(driver, True)),
            ("Storm Control", "storm_enabled", lambda: cmd_storm(driver, True)),
            ("DDP (disable)", "ddp_enabled", lambda: cmd_ddp(driver, False)),
        ]:
            if key == "ddp_enabled":
                if health.get(key):
                    action()
            elif not health.get(key):
                action()
    print()

    # Step 9: Save
    do_save = input("Step 9: Save config to flash? [Y/n]: ").strip().lower()
    if do_save != "n":
        cmd_save(driver)

    print("\n✓ Setup complete!")


# ── MAIN ───────────────────────────────────────────────────


READ_ONLY_CMDS = {"status", "dump", "diff", "cable-diag", "info", "read", "recommend", "pages", "help", "watch", "history", "template", "compare", "backup-all", "prometheus"}


SUPPORTED_MODELS = {"1100"}


def _run_command(driver, argv):
    """Execute a single command with the given argument list."""
    if SWITCH_MODEL not in SUPPORTED_MODELS:
        print(f"Error: DGS-{SWITCH_MODEL} is not yet supported (supported: {', '.join(sorted(SUPPORTED_MODELS))})")
        sys.exit(1)

    cmd = argv[0] if argv else "status"

    # Audit log for write commands
    if cmd not in READ_ONLY_CMDS:
        _audit(cmd, " ".join(argv[1:]))

    if cmd == "status":
        if JSON_OUTPUT:
            cmd_status_json(driver)
        else:
            cmd_status(driver)
    elif cmd == "dump":
        cmd_dump(driver)
    elif cmd == "diff":
        if len(argv) < 2:
            print("Usage: diff SAVED_CONFIG.json")
            return
        cmd_diff(driver, argv[1])
    elif cmd == "cable-diag":
        if len(argv) < 2:
            print("Usage: cable-diag PORT")
            return
        cmd_cable_diag(driver, int(argv[1]))
    elif cmd == "info":
        login(driver)
        print(nav_page(driver, PAGES["device_info"]))
    elif cmd == "read":
        page = argv[1] if len(argv) > 1 else "device_info"
        if page in PAGES:
            page_file = PAGES[page]
        elif page.endswith(".htm"):
            page_file = page
        else:
            print(f"Unknown page: {page}. Run 'pages' to list.")
            return
        login(driver)
        print(nav_page(driver, page_file))
    elif cmd == "vlan-add":
        if len(argv) < 4:
            print("Usage: vlan-add VID NAME PORTS")
            print("  PORTS: U:1,4-8,T:2-3  (U=untagged, T=tagged)")
            return
        cmd_vlan_add(driver, int(argv[1]), argv[2], argv[3])
    elif cmd == "vlan-delete":
        if len(argv) < 2:
            print("Usage: vlan-delete VID")
            return
        cmd_vlan_delete(driver, int(argv[1]))
    elif cmd == "vlan-rename":
        if len(argv) < 3:
            print("Usage: vlan-rename VID NAME")
            return
        cmd_vlan_rename(driver, int(argv[1]), argv[2])
    elif cmd == "pvid":
        if len(argv) < 3:
            print("Usage: pvid PORT VID")
            return
        cmd_pvid(driver, int(argv[1]), int(argv[2]))
    elif cmd == "pvid-all":
        if len(argv) < 2:
            print("Usage: pvid-all VID [EXCEPT_PORTS]")
            return
        except_ports = expand_ports(argv[2]) if len(argv) > 2 else []
        cmd_pvid_all(driver, int(argv[1]), except_ports)
    elif cmd == "ip":
        if len(argv) < 4:
            print("Usage: ip IP MASK GATEWAY")
            return
        cmd_ip(driver, argv[1], argv[2], argv[3])
    elif cmd == "mgmt-vlan":
        if len(argv) < 2:
            print("Usage: mgmt-vlan VID")
            return
        cmd_mgmt_vlan(driver, int(argv[1]))
    elif cmd == "password":
        if len(argv) < 2:
            print("Usage: password NEW_PASSWORD")
            return
        cmd_password(driver, argv[1])
    elif cmd == "sysname":
        if len(argv) < 2:
            print("Usage: sysname NAME")
            return
        cmd_sysname(driver, " ".join(argv[1:]))
    elif cmd == "stp":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: stp on|off")
            return
        cmd_stp(driver, argv[1] == "on")
    elif cmd == "lbd":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: lbd on|off")
            return
        cmd_lbd(driver, argv[1] == "on")
    elif cmd == "igmp":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: igmp on|off")
            return
        cmd_igmp(driver, argv[1] == "on")
    elif cmd == "storm":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: storm on|off [THRESHOLD_KBPS]")
            return
        threshold = int(argv[2]) if len(argv) > 2 else 1000
        cmd_storm(driver, argv[1] == "on", threshold)
    elif cmd == "port-security":
        if len(argv) < 3 or argv[2] not in ("on", "off"):
            print("Usage: port-security PORT on|off [MAX_MAC]")
            return
        max_mac = int(argv[3]) if len(argv) > 3 else 32
        cmd_port_security(driver, int(argv[1]), argv[2] == "on", max_mac)
    elif cmd == "ddp":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: ddp on|off")
            return
        cmd_ddp(driver, argv[1] == "on")
    elif cmd == "port":
        if len(argv) < 3:
            print("Usage: port PORT enable|disable")
            print("       port PORT speed auto|10h|10f|100h|100f|1000f")
            print("       port PORT flow on|off")
            return
        port_num = int(argv[1])
        subcmd = argv[2]
        if subcmd in ("enable", "disable"):
            cmd_port(driver, port_num, enable=(subcmd == "enable"))
        elif subcmd == "speed":
            if len(argv) < 4:
                print("Usage: port PORT speed auto|10h|10f|100h|100f|1000f")
                return
            speed_map = {"auto": 0, "10h": 1, "10f": 2, "100h": 3, "100f": 4, "1000f": 5}
            spd = speed_map.get(argv[3])
            if spd is None:
                print(f"Unknown speed: {argv[3]}. Options: auto, 10h, 10f, 100h, 100f, 1000f")
                return
            cmd_port(driver, port_num, speed=spd)
        elif subcmd == "flow":
            if len(argv) < 4 or argv[3] not in ("on", "off"):
                print("Usage: port PORT flow on|off")
                return
            cmd_port(driver, port_num, flow=(argv[3] == "on"))
        elif subcmd == "describe":
            if len(argv) < 4:
                print("Usage: port PORT describe DESCRIPTION")
                return
            cmd_port(driver, port_num, desc=" ".join(argv[3:]))
        else:
            print(f"Unknown port subcommand: {subcmd}")
    elif cmd == "mirror":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: mirror on DEST_PORT SOURCE_PORTS [rx|tx|both]")
            print("       mirror off")
            return
        if argv[1] == "off":
            cmd_mirror(driver, False)
        else:
            if len(argv) < 4:
                print("Usage: mirror on DEST_PORT SOURCE_PORTS [rx|tx|both]")
                print("  e.g., mirror on 1 2,3,4 both")
                return
            dest = int(argv[2])
            sources = expand_ports(argv[3])
            mode = argv[4] if len(argv) > 4 else "both"
            cmd_mirror(driver, True, dest, sources, mode)
    elif cmd == "jumbo":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: jumbo on|off")
            return
        cmd_jumbo(driver, argv[1] == "on")
    elif cmd == "eee":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: eee on|off")
            return
        cmd_eee(driver, argv[1] == "on")
    elif cmd == "qos":
        if len(argv) < 3:
            print("Usage: qos PORT high|medium|low|lowest")
            return
        prio_map = {"high": 0, "medium": 1, "low": 2, "lowest": 3}
        prio = prio_map.get(argv[2].lower())
        if prio is None:
            print(f"Unknown priority: {argv[2]}. Options: high, medium, low, lowest")
            return
        cmd_qos(driver, int(argv[1]), prio)
    elif cmd == "bandwidth":
        if len(argv) < 4:
            print("Usage: bandwidth PORT in|out RATE_KBPS")
            print("  RATE: 0 (no limit), or kbps value")
            return
        direction = argv[2].lower()
        if direction not in ("in", "out"):
            print("Direction must be 'in' or 'out'")
            return
        cmd_bandwidth(driver, int(argv[1]), direction, int(argv[3]))
    elif cmd == "stp-port":
        if len(argv) < 3 or argv[2] not in ("edge", "network", "disable"):
            print("Usage: stp-port PORT edge|network|disable")
            return
        cmd_stp_port(driver, int(argv[1]), argv[2])
    elif cmd == "snmp":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: snmp on|off")
            return
        cmd_snmp(driver, argv[1] == "on")
    elif cmd == "snmp-community":
        if len(argv) < 3 or argv[1] not in ("read", "write"):
            print("Usage: snmp-community read|write COMMUNITY_NAME")
            return
        cmd_snmp_community(driver, argv[1], argv[2])
    elif cmd == "traffic-segm":
        if len(argv) < 3:
            print("Usage: traffic-segm PORTS FORWARDING_PORTS")
            print("  e.g., traffic-segm 3,4 1,2  (ports 3,4 can only forward to 1,2)")
            return
        cmd_traffic_segm(driver, expand_ports(argv[1]), expand_ports(argv[2]))
    elif cmd == "static-mac":
        if len(argv) < 3:
            print("Usage: static-mac MAC PORT [VID]")
            print("  e.g., static-mac AA:BB:CC:DD:EE:FF 3 10")
            return
        vid = int(argv[3]) if len(argv) > 3 else None
        cmd_static_mac(driver, argv[1], int(argv[2]), vid)
    elif cmd == "fdb-learning":
        if len(argv) < 3 or argv[2] not in ("on", "off"):
            print("Usage: fdb-learning PORT on|off")
            return
        cmd_fdb_aging(driver, int(argv[1]), argv[2] == "on")
    elif cmd == "voice-vlan":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: voice-vlan on|off [VID]")
            return
        vid = int(argv[2]) if len(argv) > 2 else None
        cmd_voice_vlan(driver, argv[1] == "on", vid)
    elif cmd == "surv-vlan":
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            print("Usage: surv-vlan on|off [VID]")
            return
        vid = int(argv[2]) if len(argv) > 2 else None
        cmd_surveillance_vlan(driver, argv[1] == "on", vid)
    elif cmd == "snmp-host":
        if len(argv) < 3:
            print("Usage: snmp-host IP COMMUNITY [v1|v2c]")
            return
        version = 1 if len(argv) > 3 and argv[3] == "v2c" else 0
        cmd_snmp_host(driver, argv[1], argv[2], version)
    elif cmd == "harden":
        cmd_harden(driver)
    elif cmd == "restore":
        dry_run = len(argv) > 1 and argv[1] == "--dry-run"
        file_idx = 2 if dry_run else 1
        if len(argv) <= file_idx:
            print("Usage: restore [--dry-run] SAVED_CONFIG.json")
            return
        cmd_restore(driver, argv[file_idx], dry_run=dry_run)
    elif cmd == "compare":
        if len(argv) < 3:
            print("Usage: compare IP1 IP2")
            return
        driver.quit()
        cmd_compare(argv[1], argv[2])
        return
    elif cmd == "history":
        log = AUDIT_LOG or os.environ.get("SWITCH_AUDIT_LOG", "")
        if not log:
            print("Set SWITCH_AUDIT_LOG env var to enable audit logging")
            return
        fip = fcmd = None
        i = 1
        while i < len(argv):
            if argv[i] == "--ip" and i + 1 < len(argv):
                fip = argv[i + 1]
                i += 2
            elif argv[i] == "--cmd" and i + 1 < len(argv):
                fcmd = argv[i + 1]
                i += 2
            else:
                i += 1
        driver.quit()
        cmd_history(log, fip, fcmd)
        return
    elif cmd == "backup-all":
        if len(argv) < 2:
            print("Usage: backup-all OUTPUT_DIR")
            print("  Requires --ip with comma-separated IPs")
            return
        ips = [ip.strip() for ip in SWITCH_IP.split(",")]
        driver.quit()
        cmd_backup_all(ips, SWITCH_PASS, argv[1])
        return
    elif cmd == "template":
        if len(argv) < 2:
            print("Usage: template DUMP.json [OUTPUT.txt]")
            return
        output = argv[2] if len(argv) > 2 else None
        driver.quit()
        cmd_template(argv[1], output)
        return
    elif cmd == "fdb":
        port_filter = int(argv[1]) if len(argv) > 1 else None
        cmd_fdb(driver, port_filter)
    elif cmd == "export-csv":
        output = argv[1] if len(argv) > 1 else None
        cmd_export_csv(driver, output)
    elif cmd == "clone":
        if len(argv) < 3:
            print("Usage: clone SOURCE_IP DEST_IP")
            return
        driver.quit()
        cmd_clone(argv[1], argv[2], SWITCH_PASS)
        return
    elif cmd == "tui":
        driver.quit()
        import subprocess
        tui_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tui.py")
        tui_args = [sys.executable, tui_path, "--ip", SWITCH_IP, "--pass", SWITCH_PASS]
        subprocess.run(tui_args)
        return
    elif cmd == "prometheus":
        pport = int(argv[1]) if len(argv) > 1 else 9100
        cmd_prometheus(driver, pport)
    elif cmd == "webhook":
        if len(argv) < 2:
            print("Usage: webhook URL")
            return
        cmd_webhook(driver, argv[1])
    elif cmd == "watch":
        interval = int(argv[1]) if len(argv) > 1 else 10
        cmd_watch(driver, interval)
    elif cmd == "save":
        cmd_save(driver)
    elif cmd == "reboot":
        cmd_reboot(driver)
    elif cmd == "reset":
        cmd_reset(driver)
    elif cmd == "recommend":
        if JSON_OUTPUT:
            cmd_recommend_json(driver)
        else:
            cmd_recommend(driver)
    elif cmd == "fix":
        auto = len(argv) > 1 and argv[1] == "--yes"
        cmd_fix(driver, auto=auto)
    elif cmd == "setup":
        cmd_setup(driver)
    elif cmd == "batch":
        if len(argv) < 2:
            print("Usage: batch FILE")
            return
        with open(argv[1]) as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                print(f">>> {line}")
                batch_argv = line.split()
                _run_command(driver, batch_argv)
                print()
    else:
        print(f"Unknown command: {cmd}")
        print("Run 'help' for usage.")


JSON_OUTPUT = False
QUIET = False
NO_VERIFY = False

COMMAND_HELP = {
    "status": "Show full switch config: VLANs, PVIDs, port status, features, statistics.\nUse --json for machine-readable output.",
    "dump": "Export full switch config as JSON to stdout.\nUsage: dump > config.json",
    "diff": "Compare live config against a saved JSON dump.\nUsage: diff SAVED.json",
    "recommend": "Crawl 13 data files and check 20 categories of issues.\nUse --json for machine-readable output.",
    "fix": "Auto-fix issues found by recommend. Prompts before applying.\nUsage: fix [--yes]\nFixes: STP, LBD, IGMP, storm, DDP, empty VLAN 1, PVID mismatches.",
    "harden": "One-shot security hardening: enables STP, LBD, IGMP, storm control, disables DDP.\nSkips features already configured.",
    "vlan-add": "Add or update a VLAN.\nUsage: vlan-add VID NAME PORTS\nExample: vlan-add 20 CAMERAS U:6-7,T:2-3\nPorts: U:=untagged, T:=tagged, ranges with -",
    "vlan-delete": "Delete a VLAN by VID.\nUsage: vlan-delete VID",
    "vlan-rename": "Rename an existing VLAN.\nUsage: vlan-rename VID NAME",
    "pvid": "Set PVID (native VLAN for untagged traffic) on a port.\nUsage: pvid PORT VID",
    "pvid-all": "Set PVID on all ports, optionally excluding some.\nUsage: pvid-all VID [EXCEPT]\nExample: pvid-all 10 2,3",
    "port": "Configure port settings.\nSubcommands:\n  port PORT enable|disable\n  port PORT speed auto|10h|10f|100h|100f|1000f\n  port PORT flow on|off\n  port PORT describe TEXT",
    "mirror": "Enable or disable port mirroring.\nUsage:\n  mirror on DEST_PORT SOURCE_PORTS [rx|tx|both]\n  mirror off\nExample: mirror on 1 2,3,4 both",
    "stp": "Enable or disable Spanning Tree Protocol (RSTP mode).\nUsage: stp on|off",
    "stp-port": "Set STP mode per port.\nUsage: stp-port PORT edge|network|disable\nedge = fast link-up (end devices), network = full STP (switch links)",
    "storm": "Enable or disable storm control.\nUsage: storm on|off [THRESHOLD_KBPS]\nDefault threshold: 1000 kbps. Covers broadcast+multicast+unknown unicast.",
    "batch": "Run commands from a file. One command per line, # for comments.\nUsage: batch FILE\nUses a single login session for all commands.",
    "restore": "Apply a saved JSON dump to the switch. Only changes what's different.\nUsage: restore [--dry-run] FILE\n--dry-run shows what would change without applying.",
    "compare": "Diff configs of two live switches.\nUsage: compare IP1 IP2",
    "clone": "Clone config from one switch to another (dump + restore).\nUsage: clone SOURCE_IP DEST_IP",
    "template": "Generate a batch command file from a JSON dump.\nUsage: template DUMP.json [OUTPUT.txt]\nProduces a reproducible script to recreate the config.",
    "fdb": "Show the MAC address table (forwarding database).\nUsage: fdb [PORT]\nWithout PORT, shows all. Use --json for machine-readable output.",
    "watch": "Live-updating port status display.\nUsage: watch [SECONDS]\nDefault: 10 seconds. Ctrl+C to stop.",
    "tui": "Launch interactive Textual terminal UI.\nShows ports, VLANs, features, and issues in a dashboard.\nKeys: r=refresh, h=harden, s=save, q=quit",
    "prometheus": "Start Prometheus metrics exporter.\nUsage: prometheus [PORT]\nDefault port: 9100. Serves /metrics endpoint.",
    "save": "Save running config to flash memory.\nWithout this, changes are lost on reboot.",
    "reboot": "Reboot the switch. Prompts for confirmation.",
    "reset": "Factory reset. Erases ALL configuration. Requires typing 'yes'.",
    "setup": "Interactive first-run wizard.\nWalks through: name, password, VLANs, ports, management, IP, hardening, save.",
    "info": "Show device info (MAC, firmware, uptime).",
    "pages": "List all available switch web pages.\nUse with 'read PAGE' to view raw page content.",
    "read": "Dump raw text content from a switch page.\nUsage: read PAGE\nRun 'pages' to see available page names.",
    "cable-diag": "Run cable diagnostics on a port.\nUsage: cable-diag PORT\nReports: OK, Open, Short, No Cable.",
    "export-csv": "Export port stats, VLANs, and features as CSV.\nUsage: export-csv [FILE]\nWithout FILE, prints to stdout.",
    "ip": "Set switch management IP address.\nUsage: ip IP MASK GATEWAY\nExample: ip 10.1.1.250 255.255.255.0 10.1.1.1\nWARNING: Changing IP may disconnect you.",
    "mgmt-vlan": "Set management VLAN (restricts switch access to one VLAN).\nUsage: mgmt-vlan VID",
    "password": "Change admin password.\nUsage: password NEW_PASSWORD\nUpdate SWITCH_PASS env var after changing.",
    "sysname": "Set system name.\nUsage: sysname NAME",
    "lbd": "Enable or disable loopback detection.\nUsage: lbd on|off\nDetects and blocks L2 loops per port.",
    "igmp": "Enable or disable IGMP snooping.\nUsage: igmp on|off\nPrevents multicast flooding to all ports.",
    "port-security": "Enable or disable port security on a port.\nUsage: port-security PORT on|off [MAX_MAC]\nDefault MAX_MAC: 32. Limits learned MAC addresses.",
    "ddp": "Enable or disable D-Link Discovery Protocol.\nUsage: ddp on|off\nDDP exposes switch info on the network.",
    "jumbo": "Enable or disable jumbo frames (9216 byte MTU).\nUsage: jumbo on|off\nWARNING: All devices must support jumbo frames.",
    "eee": "Enable or disable Energy Efficient Ethernet (802.3az).\nUsage: eee on|off\nReduces power on idle links.",
    "qos": "Set QoS priority on a port.\nUsage: qos PORT high|medium|low|lowest\nAffects 802.1p priority for untagged ingress.",
    "bandwidth": "Set bandwidth limit on a port.\nUsage: bandwidth PORT in|out RATE_KBPS\nRATE: 0 = no limit. Direction: in or out.",
    "snmp": "Enable or disable SNMP globally.\nUsage: snmp on|off",
    "snmp-community": "Set SNMP community string.\nUsage: snmp-community read|write NAME\nDefault: read=public, write=private.",
    "snmp-host": "Set SNMP trap destination.\nUsage: snmp-host IP COMMUNITY [v1|v2c]\nDefault version: v1.",
    "traffic-segm": "Set traffic segmentation (L2 port isolation).\nUsage: traffic-segm PORTS FWD_PORTS\nExample: traffic-segm 3,4 1,2 (ports 3,4 can only reach 1,2)",
    "static-mac": "Add a static MAC address entry.\nUsage: static-mac MAC PORT [VID]\nExample: static-mac AA:BB:CC:DD:EE:FF 3 10",
    "fdb-learning": "Enable or disable MAC auto-learning on a port.\nUsage: fdb-learning PORT on|off\nDisabling prevents new MACs from being learned.",
    "voice-vlan": "Enable or disable voice VLAN.\nUsage: voice-vlan on|off [VID]\nAuto-assigns VoIP phones by OUI (MAC prefix).",
    "surv-vlan": "Enable or disable surveillance VLAN.\nUsage: surv-vlan on|off [VID]\nAuto-assigns IP cameras by OUI.",
    "backup-all": "Dump all switches to dated JSON files.\nUsage: backup-all DIR\nRequires --ip with comma-separated IPs.\nExample: --ip 10.1.1.250,10.1.2.250 backup-all ./backups",
    "history": "Show audit log history.\nUsage: history [--ip IP] [--cmd CMD]\nRequires SWITCH_AUDIT_LOG env var.",
    "webhook": "POST issues/suggestions to a webhook URL.\nUsage: webhook URL\nSends JSON payload with switch_ip, timestamp, issues, suggestions.",
}


def cmd_status_json(driver):
    """Status as JSON (same data as dump but without stats)."""
    login(driver)
    qdata = fetch_qvlan_data(driver)
    health = fetch_health_data(driver)
    print(json.dumps({
        "ip": SWITCH_IP,
        "vlans": qdata["vlans"],
        "pvids": qdata["pvids"],
        "mgmt": {"enabled": qdata["mgmt_enabled"], "vid": qdata["mgmt_vid"]},
        "ports": health.get("ports", []),
        "features": {
            "stp": health.get("stp_enabled"), "lbd": health.get("lbd_enabled"),
            "igmp": health.get("igmp_enabled"), "storm_control": health.get("storm_enabled"),
            "mirror": health.get("mirror_enabled"), "jumbo": health.get("jumbo_enabled"),
            "eee": health.get("eee_enabled"), "ddp": health.get("ddp_enabled"),
        },
    }, indent=2))


def cmd_recommend_json(driver):
    """Recommend as JSON."""
    login(driver)
    qdata = fetch_qvlan_data(driver)
    stats_text = nav_page(driver, PAGES["statistics"])
    health = fetch_health_data(driver)
    issues, suggestions = analyze_config(qdata, stats_text, health)
    print(json.dumps({"issues": issues, "suggestions": suggestions}, indent=2))


def _show_command_help(cmd):
    """Show detailed help for a specific command."""
    if cmd in COMMAND_HELP:
        print(f"\n  {_bold(cmd)}\n")
        for line in COMMAND_HELP[cmd].split("\n"):
            print(f"  {line}")
        print()
    else:
        print(f"Unknown command: {cmd}")
        print("Run 'help' for full command list.")


def main():
    global SWITCH_MODEL, SWITCH_IP, SWITCH_PASS, JSON_OUTPUT, _logged_in

    # Parse flags before command
    args = sys.argv[1:]
    while args and args[0].startswith("--"):
        if args[0] == "--1100":
            SWITCH_MODEL = "1100"
            args = args[1:]
        elif args[0] == "--1210":
            SWITCH_MODEL = "1210"
            args = args[1:]
        elif args[0] == "--ip" and len(args) > 1:
            SWITCH_IP = args[1]
            args = args[2:]
        elif args[0] == "--pass" and len(args) > 1:
            SWITCH_PASS = args[1]
            args = args[2:]
        elif args[0] == "--json":
            JSON_OUTPUT = True
            args = args[1:]
        elif args[0] == "--quiet" or args[0] == "-q":
            QUIET = True
            args = args[1:]
        elif args[0] == "--version" or args[0] == "-V":
            print(f"dgs-cli {VERSION} (DGS-{SWITCH_MODEL})")
            return
        elif args[0] == "--no-verify":
            NO_VERIFY = True
            args = args[1:]
        else:
            break

    cmd = args[0] if args else "status"

    # Multi-switch: if --ip contains commas, run on each
    if "," in SWITCH_IP:
        ips = [ip.strip() for ip in SWITCH_IP.split(",")]
        for ip in ips:
            SWITCH_IP = ip
            _logged_in = False
            print(f"\n{'='*50}")
            print(f"  Switch: {ip}")
            print(f"{'='*50}\n")
            driver = create_driver()
            try:
                _run_command(driver, args or ["status"])
            finally:
                driver.quit()
                _logged_in = False
        return

    if cmd == "pages":
        print("Available pages:\n")
        for name, page in sorted(PAGES.items()):
            print(f"  {name:25s} {page}")
        print(f"\nUsage: {sys.argv[0]} read <page_name>")
        return

    if cmd == "help":
        if len(args) > 1:
            _show_command_help(args[1])
        else:
            print(__doc__)
        return

    if cmd == "--completions":
        cmds = [
            "status", "dump", "diff", "info", "pages", "read", "cable-diag", "fdb",
            "export-csv", "vlan-add", "vlan-delete", "vlan-rename", "pvid", "pvid-all",
            "ip", "mgmt-vlan", "password", "sysname",
            "stp", "lbd", "igmp", "storm", "port-security", "ddp",
            "port", "mirror", "jumbo", "eee", "qos", "bandwidth",
            "stp-port", "snmp", "snmp-community", "snmp-host",
            "traffic-segm", "static-mac", "fdb-learning",
            "voice-vlan", "surv-vlan",
            "harden", "fix", "restore", "compare", "clone",
            "template", "backup-all", "history",
            "batch", "watch", "tui",
            "prometheus", "webhook",
            "save", "reboot", "reset", "setup", "recommend",
        ]
        # Subcommand completions
        subcmds = {
            "stp": "on off", "lbd": "on off", "igmp": "on off", "ddp": "on off",
            "jumbo": "on off", "eee": "on off", "snmp": "on off",
            "storm": "on off", "mirror": "on off",
            "voice-vlan": "on off", "surv-vlan": "on off",
            "port": "enable disable speed flow describe",
            "snmp-community": "read write",
            "fix": "--yes", "restore": "--dry-run",
            "read": " ".join(sorted(PAGES.keys())),
        }
        shell = args[1] if len(args) > 1 else "bash"
        if shell == "fish":
            for c in cmds:
                print(f"complete -c dgs-cli -n '__fish_use_subcommand' -a '{c}'")
            for c, subs in subcmds.items():
                for s in subs.split():
                    print(f"complete -c dgs-cli -n '__fish_seen_subcommand_from {c}' -a '{s}'")
        elif shell == "zsh":
            print("_dgs_cli() {")
            print("  local -a commands=(")
            for c in cmds:
                print(f"    '{c}'")
            print("  )")
            print("  _arguments '1:command:compadd -a commands' '*::arg:->args'")
            print("}")
            print("compdef _dgs_cli dgs-cli")
        else:
            print(f"complete -W '{' '.join(cmds)}' dgs-cli")
        return

    try:
        driver = create_driver()
    except Exception as e:
        print(f"{_red('ERROR')}: Cannot start Chrome/ChromeDriver: {e}")
        print("Make sure chromedriver and chromium are installed.")
        sys.exit(1)

    try:
        _run_command(driver, args)
    except KeyboardInterrupt:
        print("\nAborted.")
    except Exception as e:
        print(f"\n{_red('ERROR')}: {e}")
        if os.environ.get("SWITCH_DEBUG"):
            import traceback
            traceback.print_exc()
        else:
            print("Set SWITCH_DEBUG=1 for full traceback.")
        sys.exit(1)
    finally:
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
