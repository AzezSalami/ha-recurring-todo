"""Tests for the WebSocket API behind the sidebar panel."""

from homeassistant.core import HomeAssistant

from .conftest import DOMAIN, ENTITY
from .test_integration import items


async def _ws(client, msg):
    await client.send_json_auto_id(msg)
    return await client.receive_json()


async def test_ws_create_edit_run_delete(hass: HomeAssistant, entry, hass_ws_client):
    client = await hass_ws_client(hass)

    r = await _ws(client, {"type": f"{DOMAIN}/lists"})
    assert r["success"]
    assert r["result"] == [
        {"entry_id": entry.entry_id, "title": "Chores", "entity_id": ENTITY, "task_count": 0,
         "notify_services": ["notify.mobile_app_phone"], "later_minutes": 30,
         "labels": {"done": "Done", "later": "Later", "skip": "Not doing"}}
    ]

    # Create
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/create", "entry_id": entry.entry_id,
        "task": {"name": "Plants", "frequency": "weekly", "weekdays": ["fri"], "time": "09:00"},
    })
    assert r["success"], r
    task = r["result"]
    assert task["next_due"].startswith("2026-11-20T09:00")
    tid = task["task_id"]

    # Validation errors
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/create", "entry_id": entry.entry_id,
        "task": {"name": "plants", "frequency": "daily"},
    })
    assert not r["success"] and r["error"]["code"] == "already_exists"
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/create", "entry_id": entry.entry_id,
        "task": {"name": "Other", "frequency": "weekly"},
    })
    assert r["error"]["code"] == "weekdays_required"

    # Run now puts it on the list
    r = await _ws(client, {"type": f"{DOMAIN}/task/run", "entry_id": entry.entry_id, "task_id": tid})
    assert r["success"]
    assert [i["summary"] for i in await items(hass)] == ["Plants"]

    # Edit: switch to monthly, rename; the open item follows the new name
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/update", "entry_id": entry.entry_id, "task_id": tid,
        "task": {"name": "Water plants", "frequency": "monthly", "day_of_month": 25,
                 "time": "18:30", "description": "Kitchen too", "notify": False},
    })
    assert r["success"], r
    upd = r["result"]
    assert upd["task_id"] == tid
    assert upd["weekdays"] == [] and upd["day_of_month"] == 25
    assert upd["next_due"].startswith("2026-11-25T18:30")
    its = await items(hass)
    assert its[0]["summary"] == "Water plants" and its[0]["description"] == "Kitchen too"

    # Renaming to its own name (different case) is fine; to another task's name is not
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/update", "entry_id": entry.entry_id, "task_id": tid,
        "task": {"name": "WATER PLANTS", "frequency": "daily"},
    })
    assert r["success"]
    await _ws(client, {
        "type": f"{DOMAIN}/task/create", "entry_id": entry.entry_id,
        "task": {"name": "Bins", "frequency": "daily"},
    })
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/update", "entry_id": entry.entry_id, "task_id": tid,
        "task": {"name": "bins", "frequency": "daily"},
    })
    assert r["error"]["code"] == "already_exists"

    r = await _ws(client, {"type": f"{DOMAIN}/tasks", "entry_id": entry.entry_id})
    assert sorted(t["name"] for t in r["result"]) == ["Bins", "WATER PLANTS"]

    # Delete
    r = await _ws(client, {"type": f"{DOMAIN}/task/delete", "entry_id": entry.entry_id, "task_id": tid})
    assert r["success"]
    r = await _ws(client, {"type": f"{DOMAIN}/tasks", "entry_id": entry.entry_id})
    assert [t["name"] for t in r["result"]] == ["Bins"]
    r = await _ws(client, {"type": f"{DOMAIN}/task/delete", "entry_id": entry.entry_id, "task_id": tid})
    assert r["error"]["code"] == "not_found"
    r = await _ws(client, {"type": f"{DOMAIN}/tasks", "entry_id": "nope"})
    assert r["error"]["code"] == "not_found"


async def test_per_task_devices(hass: HomeAssistant, entry, notify_calls, hass_ws_client):
    """A task can notify its own devices instead of the list's default."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    tablet_calls = async_mock_service(hass, "notify", "mobile_app_tablet")
    manager = entry.runtime_data
    client = await hass_ws_client(hass)

    r = await _ws(client, {"type": f"{DOMAIN}/notify_targets"})
    services = [t["service"] for t in r["result"]]
    assert "notify.mobile_app_phone" in services and "notify.mobile_app_tablet" in services

    # Own devices (prefix optional, duplicates dropped)
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/create", "entry_id": entry.entry_id,
        "task": {"name": "Feed cat", "frequency": "daily",
                 "notify_services": ["mobile_app_tablet", "notify.mobile_app_tablet"]},
    })
    assert r["result"]["notify_services"] == ["notify.mobile_app_tablet"]
    cat = r["result"]["task_id"]
    # No devices given -> list default
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/create", "entry_id": entry.entry_id,
        "task": {"name": "Dishes", "frequency": "daily"},
    })
    assert r["result"]["notify_services"] == []
    dishes = r["result"]["task_id"]

    await manager.async_run_task(cat)
    await hass.async_block_till_done()
    assert [c.data["message"] for c in tablet_calls] == ["Feed cat"]
    assert notify_calls == []

    await manager.async_run_task(dishes)
    await hass.async_block_till_done()
    assert [c.data["message"] for c in notify_calls] == ["Dishes"]
    assert len(tablet_calls) == 1

    attrs = hass.states.get(ENTITY).attributes["recurring_tasks"]
    by_name = {t["name"]: t["notify_services"] for t in attrs}
    assert by_name == {"Feed cat": ["notify.mobile_app_tablet"], "Dishes": ["notify.mobile_app_phone"]}

    # Done on the tablet clears it there too
    done = tablet_calls[0].data["data"]["actions"][0]["action"]
    hass.bus.async_fire("mobile_app_notification_action", {"action": done})
    await hass.async_block_till_done()
    assert tablet_calls[-1].data["message"] == "clear_notification"

    # Editing back to the default
    r = await _ws(client, {
        "type": f"{DOMAIN}/task/update", "entry_id": entry.entry_id, "task_id": cat,
        "task": {"name": "Feed cat", "frequency": "daily", "notify_services": []},
    })
    assert r["result"]["notify_services"] == []
    assert manager.services_for_task(manager.tasks[cat]) == ["notify.mobile_app_phone"]


async def test_add_task_service_with_devices(hass: HomeAssistant, entry):
    resp = await hass.services.async_call(
        DOMAIN, "add_task",
        {"entity_id": ENTITY, "name": "Bins", "frequency": "weekly", "weekdays": ["mon"],
         "notify_services": "notify.mobile_app_tablet"},
        blocking=True, return_response=True,
    )
    tid = resp[ENTITY]["task_id"]
    assert entry.runtime_data.tasks[tid]["notify_services"] == ["notify.mobile_app_tablet"]


async def test_button_words(hass: HomeAssistant, entry, notify_calls, hass_ws_client):
    """Each list can use its own words on the notification buttons."""
    client = await hass_ws_client(hass)
    r = await _ws(client, {
        "type": f"{DOMAIN}/settings/save", "entry_id": entry.entry_id,
        "notify_services": ["notify.mobile_app_phone"], "later_minutes": 30,
        "labels": {"done": "  Klaar ", "later": "Snooze   it", "skip": ""},
    })
    assert r["success"]
    await hass.async_block_till_done()
    # Extra spaces are tidied, an empty field means the default word
    assert entry.options == {"notify_services": ["notify.mobile_app_phone"], "later_minutes": 30,
                             "label_done": "Klaar", "label_later": "Snooze it"}

    manager = entry.runtime_data
    task = await manager.async_add_task({"name": "Plants", "frequency": "daily"})
    await manager.async_run_task(task["task_id"])
    await hass.async_block_till_done()
    actions = notify_calls[-1].data["data"]["actions"]
    assert [a["title"] for a in actions] == ["Klaar", "Snooze it", "Not doing"]
    # The action ids don't change, so the buttons work as before
    assert [a["action"].split("_")[1] for a in actions] == ["DONE", "LATER", "SKIP"]

    r = await _ws(client, {"type": f"{DOMAIN}/lists"})
    assert r["result"][0]["labels"] == {"done": "Klaar", "later": "Snooze it", "skip": "Not doing"}

    # Words that are left as the default are not stored
    r = await _ws(client, {
        "type": f"{DOMAIN}/settings/save", "entry_id": entry.entry_id,
        "notify_services": [], "later_minutes": 60, "labels": {"done": "Done"},
    })
    assert r["success"]
    await hass.async_block_till_done()
    assert entry.options == {"notify_services": [], "later_minutes": 60}


async def test_settings_from_the_page(hass: HomeAssistant, entry, notify_calls, hass_ws_client, hass_admin_user):
    """The Recurring To-do page saves the list settings without a reload."""
    manager = entry.runtime_data
    client = await hass_ws_client(hass)
    r = await _ws(client, {"type": f"{DOMAIN}/subscribe", "entry_id": entry.entry_id})
    sub_id = r["id"]

    await client.send_json_auto_id({
        "type": f"{DOMAIN}/settings/save", "entry_id": entry.entry_id,
        "notify_services": ["mobile_app_phone", "notify.mobile_app_tablet"],
        "later_minutes": 45,
        "labels": {"done": "Klaar", "later": "", "skip": " Vandaag   niet "},
    })
    # The open page is told to refresh, then gets the saved settings back
    msgs = [await client.receive_json(), await client.receive_json()]
    assert any(m["id"] == sub_id and m["type"] == "event" for m in msgs)
    result = next(m for m in msgs if m["type"] == "result")
    assert result["success"]
    await hass.async_block_till_done()

    assert entry.options == {
        "notify_services": ["mobile_app_phone", "notify.mobile_app_tablet"],
        "later_minutes": 45, "label_done": "Klaar", "label_skip": "Vandaag niet",
    }
    # Applied without reloading the list
    assert entry.runtime_data is manager
    assert manager.labels == {"label_done": "Klaar", "label_later": "Later", "label_skip": "Vandaag niet"}
    assert manager.later_minutes == 45

    r = await _ws(client, {"type": f"{DOMAIN}/lists"})
    assert r["result"][0]["labels"] == {"done": "Klaar", "later": "Later", "skip": "Vandaag niet"}
    assert r["result"][0]["later_minutes"] == 45

    task = await manager.async_add_task({"name": "Plants", "frequency": "daily"})
    await manager.async_run_task(task["task_id"])
    await hass.async_block_till_done()
    sent = [c for c in notify_calls if c.data["message"] == "Plants"][-1]
    assert [a["title"] for a in sent.data["data"]["actions"]] == ["Klaar", "Later", "Vandaag niet"]

    # Bad values and non-admins are refused
    r = await _ws(client, {
        "type": f"{DOMAIN}/settings/save", "entry_id": entry.entry_id,
        "notify_services": [], "later_minutes": 0,
    })
    assert not r["success"]
    hass_admin_user.groups = []
    r = await _ws(client, {
        "type": f"{DOMAIN}/settings/save", "entry_id": entry.entry_id,
        "notify_services": [], "later_minutes": 30,
    })
    assert r["error"]["code"] == "unauthorized"
    assert entry.options["later_minutes"] == 45
