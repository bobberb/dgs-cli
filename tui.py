"""Textual TUI for D-Link DGS-1100 Switch Manager."""

import sys
import os
import re
import io
import importlib

sys.path.insert(0, os.path.dirname(__file__))
sm = importlib.import_module("dgs-cli")

from textual.app import App, ComposeResult
from textual.containers import Vertical
from textual.widgets import Header, Footer, DataTable, Label, Log
from textual import work


SPEED_MAP = {0: "—", 1: "10M H", 2: "10M F", 3: "100M H", 4: "100M F", 5: "1000M"}


class SwitchTUI(App):
    CSS = """
    Screen {
        layout: grid;
        grid-size: 2 2;
        grid-rows: 1fr 1fr;
        grid-columns: 2fr 1fr;
    }
    #port-panel { border: solid $primary; }
    #vlan-panel { border: solid $primary; }
    #feature-panel { border: solid $accent; }
    #issue-panel { border: solid $warning; }
    DataTable { height: 100%; }
    Log { height: 100%; }
    """

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("a", "auto_refresh", "Auto"),
    ]

    def __init__(self, switch_ip=None, switch_pass=None):
        super().__init__()
        if switch_ip:
            sm.SWITCH_IP = switch_ip
        if switch_pass:
            sm.SWITCH_PASS = switch_pass
        self.driver = None
        self._auto_refresh_timer = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="port-panel"):
            yield Label("Ports — connecting...", id="port-label")
            yield DataTable(id="port-table")
        with Vertical(id="feature-panel"):
            yield Label("Features")
            yield DataTable(id="feature-table")
        with Vertical(id="vlan-panel"):
            yield Label("VLANs")
            yield DataTable(id="vlan-table")
        with Vertical(id="issue-panel"):
            yield Label("Issues & Suggestions")
            yield Log(id="issue-log")
        yield Footer()

    def on_mount(self):
        self.title = f"DGS-{sm.SWITCH_MODEL} Switch Manager"
        self.sub_title = sm.SWITCH_IP

        # Set up table columns
        pt = self.query_one("#port-table", DataTable)
        pt.add_columns("Port", "Link", "Speed", "PVID", "TX OK", "RX OK")

        vt = self.query_one("#vlan-table", DataTable)
        vt.add_columns("VID", "Name", "Untagged", "Tagged")

        ft = self.query_one("#feature-table", DataTable)
        ft.add_columns("Feature", "Status")

        self._connect_and_load()

    @work(thread=True)
    def _connect_and_load(self):
        try:
            if not self.driver:
                self.driver = sm.create_driver()
                # Suppress login prints
                old_stdout = sys.stdout
                sys.stdout = io.StringIO()
                try:
                    sm.login(self.driver)
                finally:
                    sys.stdout = old_stdout

            qdata = sm.fetch_qvlan_data(self.driver)
            health = sm.fetch_health_data(self.driver)
            stats_text = sm.nav_page(self.driver, sm.PAGES["statistics"])
            issues, suggestions = sm.analyze_config(qdata, stats_text, health)

            self.app.call_from_thread(
                self._apply_data, qdata, health, stats_text, issues, suggestions
            )
        except Exception as e:
            self.app.call_from_thread(self._log, f"Error: {e}")

    def _apply_data(self, qdata, health, stats_text, issues, suggestions):
        """Update all widgets — runs on main thread."""
        # Header
        self.query_one("#port-label", Label).update(f"Ports — {sm.SWITCH_IP}")
        self.sub_title = f"{sm.SWITCH_IP} | Connected"

        # Ports
        stats = {}
        for line in stats_text.split("\n"):
            m = re.match(r"(eth\d+)\s+(\d+)\s+\d+\s+(\d+)\s+\d+", line.strip())
            if m:
                stats[m.group(1)] = (m.group(2), m.group(3))

        pt = self.query_one("#port-table", DataTable)
        pt.clear()
        for i, p in enumerate(health.get("ports", [])):
            port = f"eth{i+1}"
            link = "UP" if p["link"] else "down"
            speed = SPEED_MAP.get(p["speed"], "Auto")
            pvid = str(qdata["pvids"][i]) if i < len(qdata["pvids"]) else "?"
            tx, rx = stats.get(port, ("—", "—"))
            pt.add_row(port, link, speed, pvid, tx, rx)

        # VLANs
        vt = self.query_one("#vlan-table", DataTable)
        vt.clear()
        for v in qdata["vlans"]:
            untagged = ",".join(v.get("untagged", []))
            tagged = ",".join(v.get("tagged", []))
            vt.add_row(str(v["vid"]), v.get("name", ""), untagged, tagged)

        # Features
        ft = self.query_one("#feature-table", DataTable)
        ft.clear()
        for name, key in [
            ("STP (RSTP)", "stp_enabled"), ("Loopback Detect", "lbd_enabled"),
            ("IGMP Snooping", "igmp_enabled"), ("Storm Control", "storm_enabled"),
            ("Port Mirroring", "mirror_enabled"), ("Jumbo Frames", "jumbo_enabled"),
            ("EEE", "eee_enabled"), ("DDP", "ddp_enabled"),
        ]:
            ft.add_row(name, "ON" if health.get(key) else "off")

        # Issues
        log = self.query_one("#issue-log", Log)
        log.clear()
        if issues:
            log.write_line("ISSUES:")
            for i in issues:
                log.write_line(f"  ! {i}")
        if suggestions:
            log.write_line("SUGGESTIONS:")
            for s in suggestions:
                log.write_line(f"  * {s}")
        if not issues and not suggestions:
            log.write_line("No issues found.")

    def _log(self, msg):
        self.query_one("#issue-log", Log).write_line(msg)

    def action_refresh(self):
        self._log("Refreshing...")
        self._connect_and_load()

    def action_auto_refresh(self):
        if self._auto_refresh_timer:
            self._auto_refresh_timer.stop()
            self._auto_refresh_timer = None
            self._log("Auto-refresh stopped.")
        else:
            self._auto_refresh_timer = self.set_interval(10, self._auto_refresh_tick)
            self._log("Auto-refresh every 10s (press 'a' to stop).")

    def _auto_refresh_tick(self):
        self._connect_and_load()

    def on_unmount(self):
        if self._auto_refresh_timer:
            self._auto_refresh_timer.stop()
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass


def main():
    import argparse
    parser = argparse.ArgumentParser(description="DGS-1100 Switch Manager TUI")
    parser.add_argument("--ip", default=os.environ.get("SWITCH_IP", "10.1.1.250"))
    parser.add_argument("--pass", dest="password", default=os.environ.get("SWITCH_PASS", "admin"))
    args = parser.parse_args()

    app = SwitchTUI(switch_ip=args.ip, switch_pass=args.password)
    app.run()


if __name__ == "__main__":
    main()
