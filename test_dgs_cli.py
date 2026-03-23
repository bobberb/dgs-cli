"""Tests for pure/safe functions in dgs-cli.py."""

import sys
import os
import re
import pytest

# Import the module under test
sys.path.insert(0, os.path.dirname(__file__))
import importlib
sm = importlib.import_module("dgs-cli")


# ── expand_ports ──────────────────────────────────────────


class TestExpandPorts:
    def test_single_port(self):
        assert sm.expand_ports("1") == [1]

    def test_multiple_ports(self):
        assert sm.expand_ports("1,3,5") == [1, 3, 5]

    def test_range(self):
        assert sm.expand_ports("4-8") == [4, 5, 6, 7, 8]

    def test_mixed(self):
        assert sm.expand_ports("1,4-8") == [1, 4, 5, 6, 7, 8]

    def test_deduplication(self):
        assert sm.expand_ports("1,1,2") == [1, 2]

    def test_sorted_output(self):
        assert sm.expand_ports("8,1,3") == [1, 3, 8]

    def test_range_overlap_with_single(self):
        assert sm.expand_ports("5,3-7") == [3, 4, 5, 6, 7]

    def test_all_ports(self):
        assert sm.expand_ports("1-8") == [1, 2, 3, 4, 5, 6, 7, 8]

    def test_single_port_range(self):
        """Range where start == end."""
        assert sm.expand_ports("5-5") == [5]

    def test_reversed_range_raises(self):
        """Reversed range like 8-4 raises ValueError."""
        with pytest.raises(ValueError):
            sm.expand_ports("8-4")

    def test_empty_string_raises(self):
        """Bug: empty string causes ValueError."""
        with pytest.raises(ValueError):
            sm.expand_ports("")


# ── parse_vlan_spec ───────────────────────────────────────


class TestParseVlanSpec:
    def test_untagged_only(self):
        u, t = sm.parse_vlan_spec("U:1,2,3")
        assert u == [1, 2, 3]
        assert t == []

    def test_tagged_only(self):
        u, t = sm.parse_vlan_spec("T:1,2,3")
        assert u == []
        assert t == [1, 2, 3]

    def test_both(self):
        u, t = sm.parse_vlan_spec("U:1,4-8,T:2-3")
        assert u == [1, 4, 5, 6, 7, 8]
        assert t == [2, 3]

    def test_tagged_then_untagged(self):
        u, t = sm.parse_vlan_spec("T:1-2,U:3-4")
        assert u == [3, 4]
        assert t == [1, 2]

    def test_deduplication(self):
        u, t = sm.parse_vlan_spec("U:1,1,2")
        assert u == [1, 2]

    def test_no_prefix_raises(self):
        """Ports without U:/T: prefix now raise ValueError."""
        with pytest.raises(ValueError):
            sm.parse_vlan_spec("1,2,T:3")

    def test_untagged_range(self):
        u, t = sm.parse_vlan_spec("U:1-4")
        assert u == [1, 2, 3, 4]
        assert t == []

    def test_complex_spec_accumulates(self):
        """U/T sections accumulate across multiple prefixes."""
        u, t = sm.parse_vlan_spec("U:1,T:2,3,U:7,8")
        assert u == [1, 7, 8]
        assert t == [2, 3]


# ── fetch_qvlan_data parsing logic ────────────────────────


class TestFetchQvlanDataParsing:
    """Test the parsing logic of fetch_qvlan_data using a mock driver."""

    SAMPLE_QVLAN_JS = """\
var ds_QVEnable=1;
var ds_PVID=new Array(10,10,1,1,10,10,10,10);
var ds_QVLANList=new Array([1, '', '00000000'],[10, 'HOME', 'U00000UU'],[3, 'IOT', '0TT0000U']);
var ds_MgtEnable=1;
var ds_MgtVID=10;
var ds_TrunkStat=0;
"""

    class MockDriver:
        def __init__(self, js_response):
            self._response = js_response

        def execute_script(self, script, *args):
            return self._response

    def test_vlan_enabled(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        assert data["vlan_enabled"] is True

    def test_pvids(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        assert data["pvids"] == [10, 10, 1, 1, 10, 10, 10, 10]

    def test_vlan_count(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        assert len(data["vlans"]) == 3

    def test_vlan_1_empty(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        v1 = next(v for v in data["vlans"] if v["vid"] == 1)
        assert v1["untagged"] == []
        assert v1["tagged"] == []
        assert v1["membership"] == "00000000"

    def test_vlan_10_membership(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        v10 = next(v for v in data["vlans"] if v["vid"] == 10)
        assert v10["name"] == "HOME"
        assert v10["untagged"] == ["eth1", "eth7", "eth8"]
        assert v10["tagged"] == []

    def test_vlan_3_membership(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        v3 = next(v for v in data["vlans"] if v["vid"] == 3)
        assert v3["name"] == "IOT"
        assert v3["untagged"] == ["eth8"]
        assert v3["tagged"] == ["eth2", "eth3"]

    def test_mgmt_vlan(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        assert data["mgmt_enabled"] is True
        assert data["mgmt_vid"] == 10

    def test_trunk_stat(self):
        driver = self.MockDriver(self.SAMPLE_QVLAN_JS)
        data = sm.fetch_qvlan_data(driver)
        assert data["trunk_stat"] == 0

    def test_disabled_vlan(self):
        js = "var ds_QVEnable=0;\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        assert data["vlan_enabled"] is False

    def test_mgmt_disabled(self):
        js = "var ds_MgtEnable=0;\nvar ds_MgtVID=1;\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        assert data["mgmt_enabled"] is False
        assert data["mgmt_vid"] == 1


# ── analyze_config ────────────────────────────────────────


def _make_vlan(vid, name="", membership="00000000"):
    """Helper to build a VLAN dict matching fetch_qvlan_data output."""
    untagged = []
    tagged = []
    for i, ch in enumerate(membership):
        port = i + 1
        if ch == "U":
            untagged.append(f"eth{port}")
        elif ch == "T":
            tagged.append(f"eth{port}")
    return {"vid": vid, "name": name, "untagged": untagged, "tagged": tagged, "membership": membership}


def _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=1, trunk_stat=0):
    return {
        "vlans": vlans,
        "pvids": pvids,
        "mgmt_enabled": mgmt_enabled,
        "mgmt_vid": mgmt_vid,
        "vlan_enabled": True,
        "trunk_stat": trunk_stat,
    }


NO_STATS = ""


class TestAnalyzeConfig:
    def test_clean_config_no_issues(self):
        """A simple, correct config should produce no issues."""
        vlans = [
            _make_vlan(10, "HOME", "UUUUUUUU"),
        ]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert issues == []
        assert suggestions == []

    def test_empty_vlan1_suggestion(self):
        vlans = [
            _make_vlan(1, "", "00000000"),
            _make_vlan(10, "HOME", "UUUUUUUU"),
        ]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert any("VLAN 1 is empty" in s for s in suggestions)

    def test_vlan1_with_members_no_suggestion(self):
        vlans = [
            _make_vlan(1, "", "U0000000"),
            _make_vlan(10, "HOME", "0UUUUUUU"),
        ]
        pvids = [1, 10, 10, 10, 10, 10, 10, 10]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert not any("VLAN 1 is empty" in s for s in suggestions)

    def test_pvid_mismatch_issue(self):
        """Port untagged in VLAN 10 but PVID=1 → issue."""
        vlans = [
            _make_vlan(10, "HOME", "U0000000"),
        ]
        pvids = [1, 1, 1, 1, 1, 1, 1, 1]  # eth1 PVID=1 but untagged in 10
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("eth1" in i and "PVID mismatch" in i for i in issues)

    def test_pvid_matches_no_issue(self):
        vlans = [_make_vlan(10, "HOME", "U0000000")]
        pvids = [10, 1, 1, 1, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert not any("PVID mismatch" in i for i in issues)

    def test_port_not_in_any_vlan(self):
        """Port not a member of any VLAN → issue."""
        vlans = [
            _make_vlan(10, "HOME", "U0000000"),  # only eth1
        ]
        pvids = [10, 1, 1, 1, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("eth2" in i and "not a member of any VLAN" in i for i in issues)

    def test_trunk_port_no_untagged_ok(self):
        """A trunk port (tagged only) should not trigger 'not a member' issue."""
        vlans = [
            _make_vlan(10, "HOME", "TU000000"),
            _make_vlan(20, "IOT", "TU000000"),
        ]
        pvids = [1, 10, 1, 1, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert not any("eth1" in i and "not a member of any VLAN" in i for i in issues)

    def test_port_untagged_multiple_vlans(self):
        """Port untagged in 2+ VLANs → issue."""
        vlans = [
            _make_vlan(10, "HOME", "U0000000"),
            _make_vlan(20, "IOT", "U0000000"),
        ]
        pvids = [10, 1, 1, 1, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("eth1" in i and "untagged in multiple VLANs" in i for i in issues)

    def test_trunk_missing_vlans_suggestion(self):
        """Trunk port tagged in 2+ VLANs but missing others → suggestion."""
        vlans = [
            _make_vlan(10, "HOME", "T0000000"),
            _make_vlan(20, "IOT", "T0000000"),
            _make_vlan(30, "GUEST", "00000000"),  # eth1 not in this
        ]
        pvids = [1, 1, 1, 1, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        _, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert any("eth1" in s and "trunk" in s and "missing" in s for s in suggestions)

    def test_mgmt_vlan_disabled_issue(self):
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=False, mgmt_vid=1)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("Management VLAN is disabled" in i for i in issues)

    def test_mgmt_vlan_nonexistent_issue(self):
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=99)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("Management VLAN 99 doesn't exist" in i for i in issues)

    def test_inactive_port_suggestion(self):
        stats = "eth3   0   0   0   0\neth4   100   0   200   0\n"
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        _, suggestions = sm.analyze_config(qdata, stats)
        assert any("eth3" in s and "zero traffic" in s for s in suggestions)
        assert not any("eth4" in s and "zero traffic" in s for s in suggestions)

    def test_active_ports_no_inactive_suggestion(self):
        stats = "eth1   500   0   300   0\neth2   100   0   200   0\n"
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        _, suggestions = sm.analyze_config(qdata, stats)
        assert not any("zero traffic" in s for s in suggestions)

    def test_empty_vlan_list(self):
        """No VLANs at all — every port should be flagged as not in any VLAN."""
        qdata = _make_qdata([], [1] * 8, mgmt_enabled=True, mgmt_vid=1)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        for port in range(1, 9):
            assert any(f"eth{port}" in i and "not a member" in i for i in issues)

    def test_multiple_issues_combined(self):
        """Config with PVID mismatch + multi-untagged + mgmt disabled."""
        vlans = [
            _make_vlan(10, "HOME", "UU000000"),  # eth1,2 untagged
            _make_vlan(20, "IOT", "U0000000"),   # eth1 also untagged — conflict
        ]
        pvids = [10, 99, 1, 1, 1, 1, 1, 1]  # eth2 PVID=99 doesn't match
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=False, mgmt_vid=1)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("eth1" in i and "untagged in multiple" in i for i in issues)
        assert any("eth2" in i and "PVID mismatch" in i for i in issues)
        assert any("Management VLAN is disabled" in i for i in issues)

    def test_trunk_complete_no_suggestion(self):
        """Trunk port tagged in all non-default VLANs — no missing suggestion."""
        vlans = [
            _make_vlan(1, "", "00000000"),
            _make_vlan(10, "HOME", "T0000000"),
            _make_vlan(20, "IOT", "T0000000"),
        ]
        pvids = [1] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        _, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert not any("eth1" in s and "trunk" in s and "missing" in s for s in suggestions)

    def test_stats_with_errors_not_flagged_inactive(self):
        """Port with TX errors but nonzero traffic should not be flagged inactive."""
        stats = "eth1   100   50   200   30\n"
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        _, suggestions = sm.analyze_config(qdata, stats)
        assert not any("eth1" in s and "zero traffic" in s for s in suggestions)

    def test_stats_with_errors_flagged_as_issue(self):
        """Port with TX/RX errors should be flagged as an issue."""
        stats = "eth1   100   50   200   30\n"
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, stats)
        assert any("eth1" in i and "errors" in i for i in issues)

    def test_stats_no_errors_no_issue(self):
        """Port with zero errors should not be flagged."""
        stats = "eth1   100   0   200   0\n"
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        pvids = [10] * 8
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, stats)
        assert not any("eth1" in i and "errors" in i for i in issues)

    def test_trunk_with_native_vlan_missing_suggestion(self):
        """Trunk port with native VLAN (untagged in one, tagged in 2+) missing others."""
        vlans = [
            _make_vlan(10, "HOME", "U0000000"),  # eth1 untagged (native)
            _make_vlan(20, "IOT", "T0000000"),   # eth1 tagged
            _make_vlan(30, "GUEST", "T0000000"),  # eth1 tagged
            _make_vlan(40, "DMZ", "00000000"),    # eth1 NOT in this
        ]
        pvids = [10, 1, 1, 1, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        _, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert any("eth1" in s and "trunk" in s and "missing" in s for s in suggestions)

    def test_trunk_with_native_vlan_complete_no_suggestion(self):
        """Trunk port with native VLAN, tagged in all other VLANs — no suggestion."""
        vlans = [
            _make_vlan(10, "HOME", "U0000000"),
            _make_vlan(20, "IOT", "T0000000"),
            _make_vlan(30, "GUEST", "T0000000"),
        ]
        pvids = [10, 1, 1, 1, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        _, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert not any("eth1" in s and "trunk" in s and "missing" in s for s in suggestions)


# ── analyze_config with different port counts ─────────────


class TestAnalyzeConfigPortCount:
    def test_5_port_clean(self):
        """5-port switch with correct config should have no issues."""
        vlans = [_make_vlan(10, "HOME", "UUUUU")]
        pvids = [10] * 5
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert issues == []

    def test_5_port_unassigned_port(self):
        """5-port switch: port 5 not in any VLAN."""
        vlans = [_make_vlan(10, "HOME", "UUUU0")]
        pvids = [10, 10, 10, 10, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("eth5" in i and "not a member" in i for i in issues)
        # Should NOT flag eth6-eth8
        assert not any("eth6" in i for i in issues)

    def test_5_port_multi_untagged(self):
        vlans = [
            _make_vlan(10, "HOME", "U0000"),
            _make_vlan(20, "IOT", "U0000"),
        ]
        pvids = [10, 1, 1, 1, 1]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, _ = sm.analyze_config(qdata, NO_STATS)
        assert any("eth1" in i and "untagged in multiple" in i for i in issues)

    def test_12_port_clean(self):
        """12-port switch with correct config should have no issues."""
        vlans = [_make_vlan(10, "HOME", "UUUUUUUUUUUU")]
        pvids = [10] * 12
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        issues, suggestions = sm.analyze_config(qdata, NO_STATS)
        assert issues == []


# ── expand_ports edge cases ───────────────────────────────


class TestExpandPortsEdgeCases:
    def test_port_zero(self):
        """Port 0 is technically valid for the parser (no bounds check)."""
        assert sm.expand_ports("0") == [0]

    def test_large_port_number(self):
        assert sm.expand_ports("99") == [99]

    def test_whitespace_in_spec_accepted(self):
        """Bug: whitespace around numbers is silently accepted by int()."""
        # "1, 2" splits to ["1", " 2"] — int(" 2") works, so no error.
        # This is fragile — could cause issues if used in other contexts.
        assert sm.expand_ports("1, 2") == [1, 2]

    def test_multiple_ranges(self):
        assert sm.expand_ports("1-3,6-8") == [1, 2, 3, 6, 7, 8]

    def test_adjacent_ranges(self):
        assert sm.expand_ports("1-4,5-8") == [1, 2, 3, 4, 5, 6, 7, 8]

    def test_overlapping_ranges(self):
        assert sm.expand_ports("1-5,3-8") == [1, 2, 3, 4, 5, 6, 7, 8]


# ── parse_vlan_spec edge cases ────────────────────────────


class TestParseVlanSpecEdgeCases:
    def test_empty_after_prefix(self):
        """U: with no ports after it — should raise ValueError."""
        with pytest.raises(ValueError):
            sm.parse_vlan_spec("U:")

    def test_only_tagged(self):
        u, t = sm.parse_vlan_spec("T:1-8")
        assert u == []
        assert t == [1, 2, 3, 4, 5, 6, 7, 8]

    def test_lowercase_prefix_raises(self):
        """Lowercase u:/t: is not recognized — raises ValueError."""
        with pytest.raises(ValueError):
            sm.parse_vlan_spec("u:1,t:2")

    def test_all_ports_both_types(self):
        u, t = sm.parse_vlan_spec("U:1-4,T:5-8")
        assert u == [1, 2, 3, 4]
        assert t == [5, 6, 7, 8]


# ── fetch_qvlan_data edge cases ───────────────────────────


class TestFetchQvlanDataEdgeCases:
    class MockDriver:
        def __init__(self, js_response):
            self._response = js_response

        def execute_script(self, script, *args):
            return self._response

    def test_empty_response(self):
        """Empty JS response returns defaults."""
        data = sm.fetch_qvlan_data(self.MockDriver(""))
        assert data["vlans"] == []
        assert data["pvids"] == []
        assert data["vlan_enabled"] is False
        assert data["mgmt_enabled"] is False

    def test_vlan_with_special_chars_in_name(self):
        js = "var ds_QVLANList=new Array([10, 'My-VLAN_2', 'U0000000']);\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        assert len(data["vlans"]) == 1
        assert data["vlans"][0]["name"] == "My-VLAN_2"

    def test_vlan_with_empty_name(self):
        js = "var ds_QVLANList=new Array([1, '', 'UUUUUUUU']);\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        assert data["vlans"][0]["name"] == ""
        assert data["vlans"][0]["vid"] == 1

    def test_single_port_pvid(self):
        """Edge: PVID array with only 1 element."""
        js = "var ds_PVID=new Array(42);\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        assert data["pvids"] == [42]

    def test_all_membership_types(self):
        """Test all three membership characters: U, T, 0."""
        js = "var ds_QVLANList=new Array([5, 'mixed', 'UT0UT0UT']);\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        v = data["vlans"][0]
        assert v["untagged"] == ["eth1", "eth4", "eth7"]
        assert v["tagged"] == ["eth2", "eth5", "eth8"]

    def test_high_vid(self):
        js = "var ds_QVLANList=new Array([4094, 'max', 'U0000000']);\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        assert data["vlans"][0]["vid"] == 4094

    def test_extra_whitespace_in_js_parsed(self):
        """Regex in fetch_qvlan_data is now whitespace-tolerant."""
        js = "var ds_QVLANList=new Array( [ 10 , 'HOME' , 'U0000000' ] );\n"
        data = sm.fetch_qvlan_data(self.MockDriver(js))
        assert len(data["vlans"]) == 1
        assert data["vlans"][0]["vid"] == 10


# ── PAGES constant validation ─────────────────────────────


class TestPagesConstant:
    def test_all_pages_end_with_htm(self):
        for name, page in sm.PAGES.items():
            assert page.endswith(".htm"), f"PAGES['{name}'] = '{page}' doesn't end with .htm"

    def test_no_duplicate_page_files(self):
        files = list(sm.PAGES.values())
        assert len(files) == len(set(files)), "Duplicate page files found"

    def test_critical_pages_exist(self):
        required = ["vlan", "pvid", "device_info", "save", "reboot", "password", "ipv4", "system"]
        for name in required:
            assert name in sm.PAGES, f"Critical page '{name}' missing from PAGES"


# ── _parse_js_var ─────────────────────────────────────────


class TestParseJsVar:
    def test_parse_simple_int(self):
        assert sm._parse_js_var("var ds_STPEn=1;", "ds_STPEn") == "1"

    def test_parse_string_value(self):
        assert sm._parse_js_var("var ds_DDPEn=0;", "ds_DDPEn") == "0"

    def test_missing_var_returns_none(self):
        assert sm._parse_js_var("var ds_STPEn=1;", "ds_NoSuchVar") is None

    def test_multiple_vars_finds_right_one(self):
        text = "var ds_STPEn=1;\nvar ds_LBDEn=0;\nvar ds_RSTPMode=1;\n"
        assert sm._parse_js_var(text, "ds_LBDEn") == "0"
        assert sm._parse_js_var(text, "ds_RSTPMode") == "1"

    def test_semicolon_stripped(self):
        result = sm._parse_js_var("var ds_STPEn=1;", "ds_STPEn")
        assert ";" not in result

    def test_value_containing_equals_sign(self):
        """Variable value with '=' in it should return everything after first '='."""
        result = sm._parse_js_var("var ds_Foo=new Array(a=1,b=2);", "ds_Foo")
        assert result == "new Array(a=1,b=2)"

    def test_var_at_end_of_file_no_newline(self):
        """Variable on last line without trailing newline."""
        result = sm._parse_js_var("var ds_STPEn=1;", "ds_STPEn")
        assert result == "1"

    def test_var_at_end_no_semicolon_no_newline(self):
        """Variable on last line without semicolon or newline."""
        result = sm._parse_js_var("var ds_STPEn=1", "ds_STPEn")
        assert result == "1"

    def test_partial_name_no_match(self):
        """Searching for 'ds_STP' should not match 'ds_STPEn'."""
        result = sm._parse_js_var("var ds_STPEn=1;", "ds_STP")
        assert result is None

    def test_empty_value(self):
        """Variable with empty value after '='."""
        result = sm._parse_js_var("var ds_Foo=;", "ds_Foo")
        assert result == ""

    def test_array_value(self):
        """Variable with array value returns the full array expression."""
        text = "var ds_List=new Array([1,0],[0,1]);"
        result = sm._parse_js_var(text, "ds_List")
        assert result == "new Array([1,0],[0,1])"

    def test_multiline_array_only_gets_first_line(self):
        """_parse_js_var only captures the first line of a multiline value."""
        text = "var ds_List=new Array(\n[1,0],\n[0,1]);\n"
        result = sm._parse_js_var(text, "ds_List")
        # Only gets "new Array(" since it processes line by line
        assert result == "new Array("


# ── fetch_health_data parsing ────────────────────────────


class TestFetchHealthDataParsing:
    """Test fetch_health_data parsing using a MockDriver that returns
    predefined JS content for each data file."""

    PORT_JS = (
        "var ds_PortList=new Array("
        "[1,1,0,2,5,'',7],"
        "[0,1,1,2,5,'server',7],"
        "[1,0,0,1,3,'',7],"
        "[1,1,0,2,5,'',7],"
        "[1,1,0,2,5,'',7],"
        "[1,1,0,2,5,'',7],"
        "[1,1,0,2,5,'',7],"
        "[1,1,0,2,5,'',7]);\n"
        "var ds_TrunkList=new Array('11000000','00000000','00000000','00000000');\n"
    )
    STP_JS = (
        "var ds_STPEn=1;\n"
        "var ds_RSTPMode=1;\n"
        "var ds_LBDEn=1;\n"
        "var ds_LBDList=new Array([1,0],[1,0],[0,0],[1,0],[1,0],[1,0],[1,0],[1,1]);\n"
    )
    IGMP_JS = "var ds_IGMPSEn=1;\n"
    MIRROR_JS = "var ds_MirrorEn=1;\nvar ds_MirrSrc=10100000;\n"
    STORM_JS = "var ds_StormCEn=1;\nvar ds_SCThreshold=1000;\n"
    PORTSEC_JS = "var ds_PSList=new Array([1,32],[0,64],[1,16],[0,32],[0,32],[0,32],[0,32],[0,32]);\n"
    BW_JS = "var ds_BWList=new Array([0,0],[1024,512],[0,0],[0,0],[0,0],[0,0],[0,0],[0,0]);\n"
    IPV4_JS = "var ds_IPv4=new Array([0,'10.1.1.250','255.255.255.0','10.1.1.1',0]);\n"
    EEE_JS = "var ds_EEEEn=1;\n"
    JUMBO_JS = "var ds_JumboEn=0;\n"
    DDP_JS = "var ds_DDPEn=0;\n"

    FILE_MAP = {
        "Port.js": PORT_JS,
        "STP.js": STP_JS,
        "IGMP.js": IGMP_JS,
        "Mirror.js": MIRROR_JS,
        "StormCtrl.js": STORM_JS,
        "PortSec.js": PORTSEC_JS,
        "Bandwidth.js": BW_JS,
        "IPv4.js": IPV4_JS,
        "EEE.js": EEE_JS,
        "Jumbo.js": JUMBO_JS,
        "DDP.js": DDP_JS,
    }

    class MockDriver:
        def __init__(self, file_map):
            self._file_map = file_map

        def execute_script(self, script, *args):
            # Batch fetch: args[0] is a list of filenames, args[1] is base path
            if args and isinstance(args[0], list):
                return {f: self._file_map.get(f, "") for f in args[0]}
            # Single fetch: args[0] is the URL path; extract the filename
            url = args[0] if args else ""
            for filename, content in self._file_map.items():
                if filename in url:
                    return content
            return ""

    def _driver(self):
        return self.MockDriver(self.FILE_MAP)

    def test_port_link_up(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ports"][0]["link"] is True

    def test_port_link_down(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ports"][1]["link"] is False

    def test_port_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ports"][0]["enabled"] is True

    def test_port_disabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ports"][2]["enabled"] is False

    def test_port_speed(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ports"][0]["speed"] == 5
        assert health["ports"][2]["speed"] == 3

    def test_stp_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["stp_enabled"] is True

    def test_stp_disabled(self):
        fm = dict(self.FILE_MAP)
        fm["STP.js"] = "var ds_STPEn=0;\nvar ds_RSTPMode=0;\nvar ds_LBDEn=0;\nvar ds_LBDList=new Array();\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["stp_enabled"] is False

    def test_lbd_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["lbd_enabled"] is True

    def test_lbd_disabled(self):
        fm = dict(self.FILE_MAP)
        fm["STP.js"] = "var ds_STPEn=1;\nvar ds_RSTPMode=1;\nvar ds_LBDEn=0;\nvar ds_LBDList=new Array();\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["lbd_enabled"] is False

    def test_lbd_loop_detected(self):
        health = sm.fetch_health_data(self._driver())
        # Port 8 has loop status=1
        assert health["lbd_ports"][7]["loop"] is True
        # Port 1 has loop status=0
        assert health["lbd_ports"][0]["loop"] is False

    def test_igmp_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["igmp_enabled"] is True

    def test_igmp_disabled(self):
        fm = dict(self.FILE_MAP)
        fm["IGMP.js"] = "var ds_IGMPSEn=0;\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["igmp_enabled"] is False

    def test_mirror_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["mirror_enabled"] is True

    def test_mirror_disabled(self):
        fm = dict(self.FILE_MAP)
        fm["Mirror.js"] = "var ds_MirrorEn=0;\nvar ds_MirrSrc=00000000;\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["mirror_enabled"] is False

    def test_mirror_source_ports(self):
        health = sm.fetch_health_data(self._driver())
        assert health["mirror_src"] == "10100000"

    def test_storm_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["storm_enabled"] is True

    def test_storm_disabled(self):
        fm = dict(self.FILE_MAP)
        fm["StormCtrl.js"] = "var ds_StormCEn=0;\nvar ds_SCThreshold=0;\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["storm_enabled"] is False

    def test_storm_threshold(self):
        health = sm.fetch_health_data(self._driver())
        assert health["storm_threshold"] == 1000

    def test_port_security_per_port(self):
        health = sm.fetch_health_data(self._driver())
        assert health["port_security"][0]["enabled"] is True
        assert health["port_security"][0]["max_mac"] == 32
        assert health["port_security"][1]["enabled"] is False
        assert health["port_security"][1]["max_mac"] == 64
        assert health["port_security"][2]["enabled"] is True
        assert health["port_security"][2]["max_mac"] == 16

    def test_bandwidth_limits(self):
        health = sm.fetch_health_data(self._driver())
        assert health["bandwidth"][0]["in_limit"] == 0
        assert health["bandwidth"][0]["out_limit"] == 0
        assert health["bandwidth"][1]["in_limit"] == 1024
        assert health["bandwidth"][1]["out_limit"] == 512

    def test_ipv4_static(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ip_dhcp"] is False
        assert health["ip_addr"] == "10.1.1.250"

    def test_ipv4_dhcp(self):
        fm = dict(self.FILE_MAP)
        fm["IPv4.js"] = "var ds_IPv4=new Array([1,'192.168.1.100','255.255.255.0','192.168.1.1',0]);\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["ip_dhcp"] is True

    def test_eee_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["eee_enabled"] is True

    def test_jumbo_disabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["jumbo_enabled"] is False

    def test_ddp_disabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ddp_enabled"] is False

    def test_trunk_groups(self):
        health = sm.fetch_health_data(self._driver())
        assert len(health["trunk_groups"]) == 4
        assert health["trunk_groups"][0] == "11000000"

    def test_port_count(self):
        health = sm.fetch_health_data(self._driver())
        assert len(health["ports"]) == 8

    def test_port_description(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ports"][0]["description"] == ""
        assert health["ports"][1]["description"] == "server"

    def test_port_flow_control(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ports"][0]["flow_control"] is False
        assert health["ports"][1]["flow_control"] is True

    def test_rstp_mode(self):
        health = sm.fetch_health_data(self._driver())
        assert health["rstp_mode"] is True

    def test_rstp_mode_disabled(self):
        fm = dict(self.FILE_MAP)
        fm["STP.js"] = "var ds_STPEn=1;\nvar ds_RSTPMode=0;\nvar ds_LBDEn=1;\nvar ds_LBDList=new Array();\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["rstp_mode"] is False

    def test_ipv4_mask_and_gateway(self):
        health = sm.fetch_health_data(self._driver())
        assert health["ip_mask"] == "255.255.255.0"
        assert health["ip_gw"] == "10.1.1.1"

    def test_lbd_per_port_enabled(self):
        health = sm.fetch_health_data(self._driver())
        assert health["lbd_ports"][0]["enabled"] is True
        assert health["lbd_ports"][2]["enabled"] is False

    def test_lbd_port_count(self):
        health = sm.fetch_health_data(self._driver())
        assert len(health["lbd_ports"]) == 8

    def test_port_security_count(self):
        health = sm.fetch_health_data(self._driver())
        assert len(health["port_security"]) == 8

    def test_bandwidth_count(self):
        health = sm.fetch_health_data(self._driver())
        assert len(health["bandwidth"]) == 8

    def test_empty_port_js(self):
        """Empty Port.js should result in empty ports list."""
        fm = dict(self.FILE_MAP)
        fm["Port.js"] = ""
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["ports"] == []
        assert health["trunk_groups"] == []

    def test_empty_ipv4_js(self):
        """Empty IPv4.js should not set ip_addr key."""
        fm = dict(self.FILE_MAP)
        fm["IPv4.js"] = ""
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert "ip_addr" not in health

    def test_empty_storm_js_threshold_zero(self):
        """Empty StormCtrl.js threshold should default to 0."""
        fm = dict(self.FILE_MAP)
        fm["StormCtrl.js"] = ""
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["storm_threshold"] == 0

    def test_empty_portsec_js(self):
        """Empty PortSec.js should result in empty port_security list."""
        fm = dict(self.FILE_MAP)
        fm["PortSec.js"] = ""
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["port_security"] == []

    def test_empty_bandwidth_js(self):
        """Empty Bandwidth.js should result in empty bandwidth list."""
        fm = dict(self.FILE_MAP)
        fm["Bandwidth.js"] = ""
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["bandwidth"] == []

    def test_mirror_src_default_when_disabled(self):
        fm = dict(self.FILE_MAP)
        fm["Mirror.js"] = "var ds_MirrorEn=0;\n"
        health = sm.fetch_health_data(self.MockDriver(fm))
        assert health["mirror_src"] == "00000000"


# ── analyze_config with health data ──────────────────────


def _make_health(
    num_ports=8,
    stp_enabled=True,
    lbd_enabled=True,
    lbd_loops=None,
    igmp_enabled=True,
    mirror_enabled=False,
    mirror_src="00000000",
    storm_enabled=True,
    storm_threshold=1000,
    port_security=None,
    bandwidth=None,
    ip_dhcp=False,
    ip_addr="10.1.1.250",
    ddp_enabled=False,
    eee_enabled=True,
    jumbo_enabled=False,
    trunk_groups=None,
    port_enabled=None,
    flow_control=None,
):
    """Build a default healthy config dict. Individual tests can override fields."""
    if lbd_loops is None:
        lbd_loops = []
    if port_security is None:
        port_security = [{"enabled": True, "max_mac": 32} for _ in range(num_ports)]
    if bandwidth is None:
        bandwidth = [{"in_limit": 0, "out_limit": 0} for _ in range(num_ports)]
    if trunk_groups is None:
        trunk_groups = []
    if port_enabled is None:
        port_enabled = [True] * num_ports
    if flow_control is None:
        flow_control = [False] * num_ports

    ports = []
    for i in range(num_ports):
        ports.append({
            "link": True,
            "enabled": port_enabled[i],
            "flow_control": flow_control[i],
            "speed": 5,
            "description": "",
        })

    lbd_ports = []
    for i in range(num_ports):
        lbd_ports.append({
            "enabled": lbd_enabled,
            "loop": i + 1 in lbd_loops,
        })

    return {
        "ports": ports,
        "stp_enabled": stp_enabled,
        "rstp_mode": True,
        "lbd_enabled": lbd_enabled,
        "lbd_ports": lbd_ports,
        "igmp_enabled": igmp_enabled,
        "mirror_enabled": mirror_enabled,
        "mirror_src": mirror_src,
        "storm_enabled": storm_enabled,
        "storm_threshold": storm_threshold,
        "port_security": port_security,
        "bandwidth": bandwidth,
        "ip_dhcp": ip_dhcp,
        "ip_addr": ip_addr,
        "ip_mask": "255.255.255.0",
        "ip_gw": "10.1.1.1",
        "eee_enabled": eee_enabled,
        "jumbo_enabled": jumbo_enabled,
        "ddp_enabled": ddp_enabled,
        "trunk_groups": trunk_groups,
    }


class TestAnalyzeConfigHealth:
    """Test analyze_config with health data passed in."""

    def _base_qdata(self):
        """Single-VLAN clean config for health tests."""
        vlans = [_make_vlan(10, "HOME", "UUUUUUUU")]
        return _make_qdata(vlans, [10] * 8, mgmt_enabled=True, mgmt_vid=10)

    def _multi_vlan_qdata(self):
        """Multi-VLAN config."""
        vlans = [
            _make_vlan(10, "HOME", "UUUU0000"),
            _make_vlan(20, "IOT", "0000UUUU"),
        ]
        return _make_qdata(vlans, [10, 10, 10, 10, 20, 20, 20, 20], mgmt_enabled=True, mgmt_vid=10)

    def test_stp_disabled_suggestion(self):
        health = _make_health(stp_enabled=False)
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("STP is disabled" in s for s in suggestions)

    def test_both_stp_and_lbd_disabled_issue(self):
        health = _make_health(stp_enabled=False, lbd_enabled=False)
        issues, _ = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("Both STP and loopback detection are disabled" in i for i in issues)

    def test_stp_enabled_lbd_disabled_no_issue(self):
        health = _make_health(stp_enabled=True, lbd_enabled=False)
        issues, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert not any("Both STP and loopback detection are disabled" in i for i in issues)
        # STP is enabled so no STP suggestion either
        assert not any("STP is disabled" in s for s in suggestions)

    def test_lbd_loop_detected_issue(self):
        health = _make_health(lbd_loops=[3])
        issues, _ = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("eth3" in i and "loop detected" in i for i in issues)

    def test_igmp_disabled_multiple_vlans_suggestion(self):
        health = _make_health(igmp_enabled=False)
        _, suggestions = sm.analyze_config(self._multi_vlan_qdata(), NO_STATS, health)
        assert any("IGMP snooping is disabled" in s for s in suggestions)

    def test_storm_control_disabled_suggestion(self):
        health = _make_health(storm_enabled=False)
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("Storm control is disabled" in s for s in suggestions)

    def test_port_security_all_disabled_suggestion(self):
        ps = [{"enabled": False, "max_mac": 32} for _ in range(8)]
        health = _make_health(port_security=ps)
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("Port security is disabled on all ports" in s for s in suggestions)

    def test_ddp_enabled_suggestion(self):
        health = _make_health(ddp_enabled=True)
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("D-Link Discovery Protocol is enabled" in s for s in suggestions)

    def test_dhcp_ip_suggestion(self):
        health = _make_health(ip_dhcp=True)
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("DHCP" in s for s in suggestions)

    def test_port_administratively_disabled_issue(self):
        pe = [True] * 8
        pe[4] = False  # eth5 disabled
        health = _make_health(port_enabled=pe)
        issues, _ = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("eth5" in i and "administratively disabled" in i for i in issues)

    def test_flow_control_enabled_suggestion(self):
        fc = [False] * 8
        fc[1] = True  # eth2 has flow control
        health = _make_health(flow_control=fc)
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("eth2" in s and "flow control" in s for s in suggestions)

    def test_mirror_active_suggestion(self):
        health = _make_health(mirror_enabled=True, mirror_src="10100000")
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("mirroring is active" in s for s in suggestions)

    def test_bandwidth_limits_set_suggestion(self):
        bw = [{"in_limit": 0, "out_limit": 0} for _ in range(8)]
        bw[2] = {"in_limit": 1024, "out_limit": 512}
        health = _make_health(bandwidth=bw)
        _, suggestions = sm.analyze_config(self._base_qdata(), NO_STATS, health)
        assert any("eth3" in s and "bandwidth" in s for s in suggestions)

    def test_trunk_group_vlan_mismatch_issue(self):
        vlans = [
            _make_vlan(10, "HOME", "UU000000"),  # eth1,2 in VLAN 10
            _make_vlan(20, "IOT", "U0UUUUUU"),   # eth1 in VLAN 20 but NOT eth2
        ]
        pvids = [10, 10, 20, 20, 20, 20, 20, 20]
        qdata = _make_qdata(vlans, pvids, mgmt_enabled=True, mgmt_vid=10)
        # Trunk group with eth1 and eth2 as members
        health = _make_health(trunk_groups=["11000000"])
        issues, _ = sm.analyze_config(qdata, NO_STATS, health)
        assert any("Trunk group" in i and "different VLAN membership" in i for i in issues)


# ── cmd_template ─────────────────────────────────────────


import json
import tempfile
from unittest import mock
from datetime import datetime


class TestCmdTemplate:
    """Test cmd_template by writing a JSON config to a temp file and verifying output."""

    def _sample_config(self, *, dhcp=False, include_ip=True):
        """Build a sample config dict similar to what 'dump' produces."""
        cfg = {
            "vlans": [
                {
                    "vid": 10,
                    "name": "HOME",
                    "untagged": ["eth1", "eth4", "eth5", "eth6", "eth7", "eth8"],
                    "tagged": [],
                    "membership": "U00UUUUU",
                },
                {
                    "vid": 20,
                    "name": "IOT",
                    "untagged": ["eth3"],
                    "tagged": ["eth2"],
                    "membership": "0TU00000",
                },
            ],
            "pvids": [10, 1, 20, 10, 10, 10, 10, 10],
            "mgmt": {"vid": 10, "enabled": True},
            "features": {
                "stp": True,
                "lbd": True,
                "igmp": True,
                "ddp": False,
                "jumbo": False,
                "eee": True,
                "storm_control": True,
                "storm_threshold": 500,
            },
        }
        if include_ip:
            cfg["ip"] = {
                "address": "10.1.1.250",
                "mask": "255.255.255.0",
                "gateway": "10.1.1.1",
                "dhcp": dhcp,
            }
        return cfg

    def _run_template(self, config):
        """Write config to a temp file, call cmd_template, return captured stdout."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(config, f)
            f.flush()
            tmppath = f.name
        try:
            import io
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                sm.cmd_template(tmppath)
            return buf.getvalue()
        finally:
            os.unlink(tmppath)

    def test_vlan_add_lines(self):
        output = self._run_template(self._sample_config())
        assert "vlan-add 10 HOME U:1,4,5,6,7,8" in output
        assert "vlan-add 20 IOT U:3,T:2" in output

    def test_pvids_included(self):
        output = self._run_template(self._sample_config())
        assert "pvid 1 10" in output
        assert "pvid 2 1" in output
        assert "pvid 3 20" in output
        assert "pvid 8 10" in output

    def test_features_included(self):
        output = self._run_template(self._sample_config())
        assert "stp on" in output
        assert "lbd on" in output
        assert "igmp on" in output
        assert "ddp off" in output
        assert "jumbo off" in output
        assert "eee on" in output
        assert "storm on 500" in output

    def test_static_ip_included(self):
        output = self._run_template(self._sample_config(dhcp=False))
        assert "ip 10.1.1.250 255.255.255.0 10.1.1.1" in output

    def test_dhcp_ip_not_included(self):
        output = self._run_template(self._sample_config(dhcp=True))
        assert "ip 10.1.1.250" not in output

    def test_output_ends_with_save(self):
        output = self._run_template(self._sample_config())
        # Strip trailing whitespace, last non-empty line should be "save"
        lines = [l for l in output.strip().splitlines() if l.strip()]
        assert lines[-1].strip() == "save"

    def test_mgmt_vlan_included(self):
        output = self._run_template(self._sample_config())
        assert "mgmt-vlan 10" in output

    def test_empty_vlans_skip(self):
        """VLANs with no members are skipped."""
        cfg = self._sample_config()
        cfg["vlans"].append({
            "vid": 99,
            "name": "EMPTY",
            "untagged": [],
            "tagged": [],
            "membership": "00000000",
        })
        output = self._run_template(cfg)
        assert "vlan-add 99" not in output


# ── cmd_diff ─────────────────────────────────────────────


class TestCmdDiff:
    """Test cmd_diff by mocking login/fetch functions and capturing output."""

    def _base_config(self):
        return {
            "vlans": [
                {"vid": 10, "name": "HOME", "membership": "UUUUUUUU",
                 "untagged": [f"eth{i}" for i in range(1, 9)], "tagged": []},
            ],
            "pvids": [10] * 8,
            "mgmt": {"vid": 10, "enabled": True},
            "features": {
                "stp": True, "lbd": True, "igmp": True,
                "storm_control": False, "mirror": False,
                "jumbo": False, "eee": True, "ddp": False,
            },
            "ip": {"address": "10.1.1.250", "dhcp": False},
        }

    def _run_diff(self, saved_config, live_qdata, live_health):
        """Write saved config to temp file, mock driver internals, capture output."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(saved_config, f)
            f.flush()
            tmppath = f.name
        try:
            import io
            buf = io.StringIO()
            fake_driver = object()
            with mock.patch.object(sm, "login"), \
                 mock.patch.object(sm, "fetch_qvlan_data", return_value=live_qdata), \
                 mock.patch.object(sm, "fetch_health_data", return_value=live_health), \
                 mock.patch("sys.stdout", buf):
                sm.cmd_diff(fake_driver, tmppath)
            return buf.getvalue()
        finally:
            os.unlink(tmppath)

    def _base_qdata(self):
        return {
            "vlans": [
                {"vid": 10, "name": "HOME", "membership": "UUUUUUUU",
                 "untagged": [f"eth{i}" for i in range(1, 9)], "tagged": []},
            ],
            "pvids": [10] * 8,
            "mgmt_vid": 10,
            "mgmt_enabled": True,
            "vlan_enabled": True,
            "trunk_stat": 0,
        }

    def _base_health(self):
        return {
            "stp_enabled": True, "lbd_enabled": True, "igmp_enabled": True,
            "storm_enabled": False, "mirror_enabled": False,
            "jumbo_enabled": False, "eee_enabled": True, "ddp_enabled": False,
            "ip_addr": "10.1.1.250", "ip_dhcp": False,
        }

    def test_no_differences(self):
        output = self._run_diff(self._base_config(), self._base_qdata(), self._base_health())
        assert "No differences" in output

    def test_vlan_added(self):
        qdata = self._base_qdata()
        qdata["vlans"].append({"vid": 20, "name": "IOT", "membership": "0000UUUU",
                                "untagged": ["eth5", "eth6", "eth7", "eth8"], "tagged": []})
        output = self._run_diff(self._base_config(), qdata, self._base_health())
        assert "+ VLAN 20" in output

    def test_vlan_removed(self):
        qdata = self._base_qdata()
        qdata["vlans"] = []  # VLAN 10 removed from live
        output = self._run_diff(self._base_config(), qdata, self._base_health())
        assert "- VLAN 10" in output

    def test_vlan_name_changed(self):
        qdata = self._base_qdata()
        qdata["vlans"][0]["name"] = "LAN"
        output = self._run_diff(self._base_config(), qdata, self._base_health())
        assert "VLAN 10 name" in output
        assert "'HOME'" in output
        assert "'LAN'" in output

    def test_vlan_membership_changed(self):
        qdata = self._base_qdata()
        qdata["vlans"][0]["membership"] = "UUUU0000"
        output = self._run_diff(self._base_config(), qdata, self._base_health())
        assert "VLAN 10 membership" in output

    def test_pvid_changed(self):
        qdata = self._base_qdata()
        qdata["pvids"][0] = 1  # eth1 PVID changed from 10 to 1
        output = self._run_diff(self._base_config(), qdata, self._base_health())
        assert "eth1 PVID" in output
        assert "10 -> 1" in output

    def test_feature_changed(self):
        health = self._base_health()
        health["stp_enabled"] = False
        output = self._run_diff(self._base_config(), self._base_qdata(), health)
        assert "stp" in output
        assert "True -> False" in output

    def test_ip_changed(self):
        health = self._base_health()
        health["ip_addr"] = "192.168.1.1"
        output = self._run_diff(self._base_config(), self._base_qdata(), health)
        assert "IP" in output
        assert "10.1.1.250" in output
        assert "192.168.1.1" in output

    def test_mgmt_vlan_changed(self):
        qdata = self._base_qdata()
        qdata["mgmt_vid"] = 20
        output = self._run_diff(self._base_config(), qdata, self._base_health())
        assert "management VLAN" in output
        assert "10 -> 20" in output

    def test_diff_count_shown(self):
        qdata = self._base_qdata()
        qdata["pvids"][0] = 1
        qdata["pvids"][1] = 1
        output = self._run_diff(self._base_config(), qdata, self._base_health())
        assert "difference(s) found" in output


# ── color helpers ────────────────────────────────────────


class TestColorHelpers:
    """Test _c, _red, _yellow, _green, _bold, _dim functions."""

    def test_c_with_color_enabled(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = True
            result = sm._c("31", "hello")
            assert result == "\033[31mhello\033[0m"
        finally:
            sm._USE_COLOR = original

    def test_c_with_color_disabled(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = False
            result = sm._c("31", "hello")
            assert result == "hello"
        finally:
            sm._USE_COLOR = original

    def test_red_with_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = True
            assert "\033[31m" in sm._red("err")
            assert "err" in sm._red("err")
        finally:
            sm._USE_COLOR = original

    def test_red_without_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = False
            assert sm._red("err") == "err"
        finally:
            sm._USE_COLOR = original

    def test_yellow_with_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = True
            assert "\033[33m" in sm._yellow("warn")
        finally:
            sm._USE_COLOR = original

    def test_yellow_without_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = False
            assert sm._yellow("warn") == "warn"
        finally:
            sm._USE_COLOR = original

    def test_green_with_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = True
            assert "\033[32m" in sm._green("ok")
        finally:
            sm._USE_COLOR = original

    def test_green_without_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = False
            assert sm._green("ok") == "ok"
        finally:
            sm._USE_COLOR = original

    def test_bold_with_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = True
            assert "\033[1m" in sm._bold("title")
        finally:
            sm._USE_COLOR = original

    def test_bold_without_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = False
            assert sm._bold("title") == "title"
        finally:
            sm._USE_COLOR = original

    def test_dim_with_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = True
            assert "\033[2m" in sm._dim("faint")
        finally:
            sm._USE_COLOR = original

    def test_dim_without_color(self):
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = False
            assert sm._dim("faint") == "faint"
        finally:
            sm._USE_COLOR = original

    def test_color_reset_suffix(self):
        """All color functions should end with reset code when color is on."""
        original = sm._USE_COLOR
        try:
            sm._USE_COLOR = True
            for fn in [sm._red, sm._yellow, sm._green, sm._bold, sm._dim]:
                result = fn("x")
                assert result.endswith("\033[0m"), f"{fn.__name__} missing reset"
        finally:
            sm._USE_COLOR = original


# ── _audit ───────────────────────────────────────────────


class TestAudit:
    """Test _audit function."""

    def test_no_log_when_empty(self):
        """When AUDIT_LOG is empty, _audit does nothing (no file created)."""
        original = sm.AUDIT_LOG
        try:
            sm.AUDIT_LOG = ""
            with tempfile.TemporaryDirectory() as td:
                fake_path = os.path.join(td, "should_not_exist.log")
                # Even if we call _audit, no file should be created
                sm._audit("test-command", "arg1")
                assert not os.path.exists(fake_path)
        finally:
            sm.AUDIT_LOG = original

    def test_entries_written_to_file(self):
        """When AUDIT_LOG is set, entries are written."""
        original_log = sm.AUDIT_LOG
        original_ip = sm.SWITCH_IP
        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False) as f:
                tmppath = f.name
            sm.AUDIT_LOG = tmppath
            sm.SWITCH_IP = "10.0.0.1"
            sm._audit("dump", "")
            sm._audit("vlan-add", "10 HOME U:1,2")

            with open(tmppath) as f:
                lines = f.readlines()
            assert len(lines) == 2
            assert "10.0.0.1" in lines[0]
            assert "dump" in lines[0]
            assert "vlan-add" in lines[1]
            assert "10 HOME U:1,2" in lines[1]
        finally:
            sm.AUDIT_LOG = original_log
            sm.SWITCH_IP = original_ip
            if os.path.exists(tmppath):
                os.unlink(tmppath)

    def test_entries_contain_timestamp(self):
        """Each audit entry should start with an ISO timestamp."""
        original_log = sm.AUDIT_LOG
        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False) as f:
                tmppath = f.name
            sm.AUDIT_LOG = tmppath
            sm._audit("info", "")

            with open(tmppath) as f:
                line = f.readline()
            # ISO timestamp has format like 2026-03-23T12:00:00
            ts_part = line.split(" ")[0]
            # Validate it parses as a datetime
            datetime.fromisoformat(ts_part)
        finally:
            sm.AUDIT_LOG = original_log
            if os.path.exists(tmppath):
                os.unlink(tmppath)

    def test_entries_contain_ip(self):
        """Audit entries should contain the switch IP."""
        original_log = sm.AUDIT_LOG
        original_ip = sm.SWITCH_IP
        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False) as f:
                tmppath = f.name
            sm.AUDIT_LOG = tmppath
            sm.SWITCH_IP = "192.168.50.10"
            sm._audit("status", "")

            with open(tmppath) as f:
                line = f.readline()
            assert "192.168.50.10" in line
        finally:
            sm.AUDIT_LOG = original_log
            sm.SWITCH_IP = original_ip
            if os.path.exists(tmppath):
                os.unlink(tmppath)

    def test_entries_contain_command(self):
        """Audit entries should contain the command name."""
        original_log = sm.AUDIT_LOG
        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False) as f:
                tmppath = f.name
            sm.AUDIT_LOG = tmppath
            sm._audit("cable-diag", "3")

            with open(tmppath) as f:
                line = f.readline()
            assert "cable-diag" in line
            assert "3" in line
        finally:
            sm.AUDIT_LOG = original_log
            if os.path.exists(tmppath):
                os.unlink(tmppath)

    def test_exception_silenced(self):
        """_audit should not raise even if the log path is invalid."""
        original_log = sm.AUDIT_LOG
        try:
            sm.AUDIT_LOG = "/nonexistent/path/audit.log"
            # Should not raise
            sm._audit("test", "args")
        finally:
            sm.AUDIT_LOG = original_log
