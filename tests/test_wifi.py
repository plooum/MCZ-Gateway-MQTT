import asyncio
import json

from mcz_gateway import wifi as wifi_mod
from mcz_gateway.config import Config, WifiConfig
from mcz_gateway.discovery import discovery_messages, obsolete_topics
from mcz_gateway.gateway import Gateway
from mcz_gateway.wifi import WifiSupervisor, find_interface, parse_wireless

WIRELESS = """Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
 wlan0: 0000   53.  -57.  -256        0      0      0      0      0        0
"""

PERMISSIONS = (
    "org.freedesktop.NetworkManager.network-control:yes\n"
    "org.freedesktop.NetworkManager.enable-disable-wifi:yes\n"
)


def run(coro):
    return asyncio.run(coro)


class FakeNmcli:
    """Records nmcli calls; answers permissions and the connection list."""

    def __init__(self, permissions=PERMISSIONS):
        self.calls: list[tuple[str, ...]] = []
        self.permissions = permissions

    async def __call__(self, *args, timeout=None):
        args = args[1:]  # drop "nmcli"
        if args[-2:] == ("general", "permissions"):
            return 0, self.permissions
        if args[-2:] == ("connection", "show"):
            return 0, "Wired connection 1:802-3-ethernet\nMCZ-01FEF5C49D3B8D:802-11-wireless\n"
        if args[:2] == ("-g", "802-11-wireless.ssid"):
            return 0, "MCZ-01FEF5C49D3B8D"
        self.calls.append(args)
        return 0, ""


def make_sys(tmp_path, operstate="up"):
    net = tmp_path / "net"
    (net / "eth0").mkdir(parents=True, exist_ok=True)
    (net / "eth0" / "operstate").write_text("up\n")
    (net / "wlan0" / "wireless").mkdir(parents=True, exist_ok=True)
    (net / "wlan0" / "operstate").write_text(operstate + "\n")
    proc = tmp_path / "wireless"
    proc.write_text(WIRELESS)
    return net, proc


def make_supervisor(tmp_path, monkeypatch, operstate="up", stove=False, reachable=True, **config):
    monkeypatch.setattr(wifi_mod.shutil, "which", lambda name: "/usr/bin/nmcli")
    net, proc = make_sys(tmp_path, operstate)
    nmcli = FakeNmcli()

    async def is_reachable(host, port):
        return reachable

    released: list[bool] = []
    sup = WifiSupervisor(
        WifiConfig(**config),
        "192.168.120.1",
        81,
        stove_connected=lambda: stove,
        on_release=released.append,
        runner=nmcli,
        reachable=is_reachable,
        sys_net=net,
        proc_wireless=proc,
    )
    return sup, nmcli, released, net


def test_parse_wireless():
    assert parse_wireless(WIRELESS, "wlan0") == (76, -57)
    assert parse_wireless(WIRELESS, "wlan1") is None
    assert parse_wireless("wlan0: 0000 x y", "wlan0") is None


def test_find_interface(tmp_path):
    net, _ = make_sys(tmp_path)
    assert find_interface(net) == "wlan0"
    assert find_interface(tmp_path / "missing") is None


def test_setup_finds_the_stove_connection(tmp_path, monkeypatch):
    sup, _, _, _ = make_supervisor(tmp_path, monkeypatch)
    run(sup.setup())
    assert sup.interface == "wlan0"
    assert sup.connection == "MCZ-01FEF5C49D3B8D"
    assert sup.can_control


def test_setup_without_permission_is_monitoring_only(tmp_path, monkeypatch):
    sup, nmcli, _, _ = make_supervisor(tmp_path, monkeypatch)
    nmcli.permissions = "org.freedesktop.NetworkManager.network-control:auth\n"
    run(sup.setup())
    assert sup.available and not sup.can_control


def test_link_states(tmp_path, monkeypatch):
    async def state(**kwargs):
        sup, *_ = make_supervisor(tmp_path, monkeypatch, **kwargs)
        await sup.setup()
        await sup.check()
        return sup.link_state, sup.signal

    assert run(state(stove=True)) == ("ok", -57)
    assert run(state(operstate="dormant")) == ("wifi_down", None)
    assert run(state(reachable=False)) == ("stove_unreachable", -57)
    assert run(state()) == ("websocket_down", -57)


def test_repair_ladder_waits_then_escalates(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(wifi_mod.time, "monotonic", lambda: clock[0])

    async def no_sleep(_):
        return None

    monkeypatch.setattr(wifi_mod.asyncio, "sleep", no_sleep)

    async def scenario():
        sup, nmcli, _, _ = make_supervisor(tmp_path, monkeypatch, operstate="dormant", reconnect_after=60)
        await sup.setup()
        await sup.tick()  # down: starts the clock
        assert nmcli.calls == []
        clock[0] += 61
        await sup.tick()  # step 1: activate again
        first = list(nmcli.calls)
        nmcli.calls.clear()
        clock[0] += 30
        await sup.tick()  # too early for step 2
        assert nmcli.calls == []
        clock[0] += 31
        await sup.tick()  # step 2: disconnect first
        second = list(nmcli.calls)
        nmcli.calls.clear()
        clock[0] += 121
        await sup.tick()  # step 3: radio off and on
        return sup, first, second, list(nmcli.calls)

    sup, first, second, third = run(scenario())
    assert first[0] == ("connection", "up", "MCZ-01FEF5C49D3B8D", "ifname", "wlan0")
    assert second[0] == ("device", "disconnect", "wlan0")
    assert ("radio", "wifi", "off") in third and ("radio", "wifi", "on") in third
    assert sup.reconnections == 3


def test_no_repair_when_auto_reconnect_is_off_or_released(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(wifi_mod.time, "monotonic", lambda: clock[0])

    async def scenario(**restore):
        sup, nmcli, _, _ = make_supervisor(tmp_path, monkeypatch, operstate="dormant")
        await sup.setup()
        sup.restore(**restore)
        await sup.tick()
        clock[0] += 1000
        await sup.tick()
        return nmcli.calls

    assert run(scenario(released=False, auto_reconnect=False)) == []
    assert run(scenario(released=True, auto_reconnect=True)) == []


def test_release_and_reconnect_commands(tmp_path, monkeypatch):
    async def scenario():
        sup, nmcli, released, net = make_supervisor(tmp_path, monkeypatch)
        await sup.setup()
        sup.restore(None, None)
        await sup.handle("wifi_link", "OFF")
        (net / "wlan0" / "operstate").write_text("down\n")
        await sup.check()
        state = sup.link_state
        await sup.handle("wifi_auto_reconnect", "OFF")
        await sup.handle("wifi_reconnect", "PRESS")
        return sup, nmcli.calls, released, state

    sup, calls, released, state = run(scenario())
    assert calls[0] == ("device", "disconnect", "wlan0")
    assert state == "released"
    # Auto-reconnect off while released: nothing to apply until the link is back.
    assert calls[1] == ("connection", "up", "MCZ-01FEF5C49D3B8D", "ifname", "wlan0")
    assert calls[2] == ("device", "set", "wlan0", "autoconnect", "no")
    assert released == [True, False]
    assert not sup.released and not sup.auto_reconnect


def test_released_state_is_applied_at_start(tmp_path, monkeypatch):
    async def scenario():
        sup, nmcli, released, _ = make_supervisor(tmp_path, monkeypatch)
        await sup.setup()
        sup.restore(True, True)
        await sup._apply_choices()
        return nmcli.calls, released

    calls, released = run(scenario())
    assert calls == [("device", "disconnect", "wlan0")]
    assert released == [True]


def test_wifi_entities_depend_on_features():
    cfg = Config()
    none = dict(discovery_messages(cfg))
    assert not any("wifi" in topic for topic in none)
    assert "homeassistant/switch/mcz_stove/wifi_link/config" in obsolete_topics(cfg)
    monitor = dict(discovery_messages(cfg, wifi={"monitor"}))
    connected = monitor["homeassistant/binary_sensor/mcz_stove/wifi_connected/config"]
    assert connected["availability"] == [{"topic": "mcz_gateway/status"}]
    assert "homeassistant/switch/mcz_stove/wifi_link/config" not in monitor
    full = dict(discovery_messages(cfg, wifi={"monitor", "control"}))
    assert full["homeassistant/switch/mcz_stove/wifi_link/config"]["command_topic"] == "mcz_gateway/set/wifi_link"
    assert "homeassistant/button/mcz_stove/wifi_reconnect/config" in full
    assert obsolete_topics(cfg, {"monitor", "control"}) == ["homeassistant/sensor/mcz_stove/power_level/config"]


def test_gateway_recovers_wifi_choices():
    async def scenario():
        gw = Gateway(Config())
        await gw._recover_wifi(json.dumps({"released": True, "auto_reconnect": False}))
        await gw._recover_wifi(json.dumps({"released": False, "auto_reconnect": True}))
        return gw.wifi

    sup = run(scenario())
    assert sup.released and not sup.auto_reconnect


def test_stove_client_pauses(tmp_path):
    from mcz_gateway.stove import StoveClient

    async def scenario():
        client = StoveClient("127.0.0.1", 9, poll_interval=0.1)
        client.set_enabled(False)
        task = asyncio.create_task(client.run())
        await asyncio.sleep(0.2)
        assert not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    run(scenario())
