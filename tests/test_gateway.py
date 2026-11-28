import asyncio
import json

from mcz_gateway.config import Config
from mcz_gateway.gateway import Gateway

from test_protocol import EXTRA_FRAME, FRAME

COOLING = "01|29" + FRAME[5:]  # state 41: cooling, after "off" or before an eco pause


def run(coro):
    return asyncio.run(coro)


def test_previous_mode_is_recovered_from_the_broker():
    async def scenario():
        gw = Gateway(Config())
        await gw._recover_state(json.dumps({"hvac_mode": "heat"}))
        await gw._on_stove_message(COOLING)
        return gw.state

    state = run(scenario())
    assert state["stove_state_text"] == "Cooling"
    assert state["hvac_mode"] == "heat"
    assert state["power"] is True


def test_without_previous_state_cooling_reads_off():
    async def scenario():
        gw = Gateway(Config())
        await gw._recover_state("not json")
        await gw._on_stove_message(COOLING)
        return gw.state

    assert run(scenario())["hvac_mode"] == "off"


def test_recovery_only_once():
    async def scenario():
        gw = Gateway(Config())
        await gw._recover_state(json.dumps({"hvac_mode": "off"}))
        await gw._recover_state(json.dumps({"hvac_mode": "heat"}))
        return gw.previous_mode

    assert run(scenario()) == "off"


def test_extra_parameters_are_merged_into_the_state():
    async def scenario():
        gw = Gateway(Config())
        await gw._recover_state("{}")
        await gw._on_stove_message(EXTRA_FRAME)
        await gw._on_stove_message(FRAME)
        return gw.state

    state = run(scenario())
    assert state["eco_stop_hysteresis"] == 1
    assert state["eco_stop_delay"] == 10
    assert state["ambient_temperature"] == 20.0
