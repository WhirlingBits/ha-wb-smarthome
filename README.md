<img src="custom_components/wb_smarthome/brand/logo.png" alt="WB Smarthome" height="80">

# WB Smarthome for Home Assistant

Native Home Assistant integration for Whirlingbits devices with the
[WB Smarthome local API](https://gitlab.whirlingbits.de/whirlingbits/wb-smarthome-protocol):
local push over WebSocket, no MQTT broker, no cloud.

- Found automatically with mDNS (`_wb-smarthome._tcp`), or added manually by address
- Optional access token, re-authentication when it changes
- Entities are described by the device itself: new firmware with new entities needs no new integration version
- The device is reloaded automatically when it announces a changed entity list

Devices that only use the MQTT transport of the firmware don't need this integration: they appear in the
MQTT integration through MQTT discovery.

## Configuration page

*Settings → Devices & services → WB Smarthome → Configure* has two pages:

- **Device settings:** name, Wi-Fi, MQTT broker and access token **on the device** (`Sys.SetConfig`), optionally
  followed by a restart. A battery device receives them at its next wake-up. When the access token changes,
  Home Assistant stores the new one too, so it keeps access after the restart.
- **Connection of Home Assistant:** address, port and access token Home Assistant uses.

The integration brings its own logo (`custom_components/wb_smarthome/brand/`). Home Assistant shows it in versions
that load brand images of custom integrations (tested with 2026.8; 2026.2 does not).

## Displays (Tegulo)

For devices with a display ([Tegulo](https://gitlab.whirlingbits.de/whirlingbits/tegulo-firmware), methods
`Display.*`) the layout is **stored on the device**, with the data source of each widget; Home Assistant keeps no
copy. It can be edited in three ways:

- **Layout editor** (overview page *WB Smarthome* → *Edit layout* at the display): the pages as a grid, add a widget
  by clicking a free cell, move and resize widgets by dragging, pick type, label, icon (`mdi:...`), action and the
  entity, or one entity per field (e.g. temperature and humidity from two sensors). *Save* stores it on the device
  after the same checks as the device does; the sources of openHAB stay as they are.

The configuration page of the device has a page **Display** with two more ways:

- **Choose entities:** a clock and one widget per entity, 12 per page (4 × 3): lights (`light`, brightness),
  switches (`switch`), climate entities (`thermostat` with −/+), covers (`cover`, up/stop/down), weather (`weather`,
  forecast of 3 days), media players (`media`), power sensors (`energy`); other switchable entities as tiles that
  toggle on a tap, scenes, scripts, buttons and automations as buttons, sensors with their value.
- **Edit the layout (YAML):** shows what the device stores: pages, grid, positions, actions and the `source` of
  each widget (`homeassistant: <entity id>`, short `entity_id`), or one entity per field of the widget type
  (`homeassistant: {temperature: sensor.t, humidity: sensor.h}`; fields in the
  [Display API](https://gitlab.whirlingbits.de/whirlingbits/tegulo-firmware/-/blob/main/docs/display-api.md#widgets)):

```yaml
home: home
pages:
  - id: home
    title: Office
    grid: {cols: 4, rows: 3}
    widgets:
      - {id: clock, type: clock, col: 0, row: 0, col_span: 2, row_span: 2}
      - {id: desk, type: tile, label: Desk, col: 2, row: 0, action: toggle,
         source: {homeassistant: light.desk, openhab: Desk_Light}}
      - {id: temp, type: sensor, label: Temperature, col: 3, row: 0, entity_id: sensor.office_temperature}
      - {id: focus, type: button, label: Focus, col: 2, row: 1, action: press, entity_id: scene.focus}
      - {id: heating, type: thermostat, label: Heating, col: 0, row: 2, entity_id: climate.office}
      - {id: room, type: climate, label: Room, col: 1, row: 2,
         source: {homeassistant: {temperature: sensor.office_temperature, humidity: sensor.office_humidity}}}
      - {id: more, type: button, label: More, col: 3, row: 2, action: page, target_page: detail}
  - id: detail
    title: Detail
    nav: false
    widgets: []
```

On every connect Home Assistant reads the layout from the device. **The device asks for values**: after the
connect, when another page is shown and every minute. Home Assistant answers with the values of its sources (one
entity: state and attributes, e.g. `current_temperature`, `hvac_action`, `current_position`, `media_title`; the
forecast of a weather entity through `weather.get_forecasts`, at most every 30 minutes) and sends the changes of
the shown page until the next request. Icons: the entity's own (attribute or registry), else one for its device class or domain. Thermostats get
`min_temp`, `max_temp`, `target_temp_step` and `hvac_modes`, lights with a colour their `rgb_color`. Taps and
controls run what fits the widget: mode: `climate.set_hvac_mode` (or `select_option` for a field entity); colour:
`light.turn_on` with `rgb_color`; position: `cover.set_cover_position`; volume: `media_player.volume_set`;
`toggle`:
`homeassistant.toggle`; `press`: `scene.turn_on`, `script.turn_on`, `button.press`, `input_button.press`,
`automation.trigger`, otherwise `homeassistant.turn_on`; brightness: `light.turn_on`; target temperature:
`climate.set_temperature` (or `number`/`input_number.set_value` for a field entity); covers: `cover.open_cover`,
`stop_cover`, `close_cover`; media: `media_player.media_play_pause`, `media_next_track`, `media_previous_track`.
It writes the layout only when the page is saved, and keeps the `openhab` sources of the same widgets, so a
display can show items of openHAB and entities of Home Assistant side by side. The layout is checked with the
rules and limits of the device (`wb_smarthome.display`). A layout that an earlier version kept in the options is
moved to the device once.

## Overview page

The integration adds **WB Smarthome** to the sidebar (administrators only): all devices with connection state
(connected, sleeping, unavailable), battery, firmware, address, wake-up period, last seen, hub connection and the
commands waiting for a sleeping device. Per device: open its web UI, open the device page, show its status
(uptime, heap, Wi-Fi), restart it (while it is awake), reload it, discard waiting commands.

## Battery powered devices

Battery devices sleep and connect to Home Assistant on every wake-up (protocol section 13):

1. Wake the device (e.g. press its button) and add it while it is awake. The integration then tells the device
   to connect to `ws://<Home Assistant>:8123/api/wb_smarthome/ws` with a token created for this device.
   Home Assistant needs an **internal URL** for this (*Settings → System → Network*).
2. While the device sleeps its entities keep their last values and stay available until a wake-up is missed
   (1.5 × period + 30 s). Commands are queued and delivered at the next wake-up.
3. After a restart of Home Assistant the device is set up from the stored description, without waking it.

Without an internal URL the integration falls back to mDNS: it connects as soon as the device announces itself.

## Installation

### HACS

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=WhirlingBits&repository=ha-wb-smarthome&category=integration)

In HACS: *⋮ → Custom repositories*, add `https://github.com/WhirlingBits/ha-wb-smarthome` with type
*Integration*, install *WB Smarthome* and restart Home Assistant. HACS offers the
[releases](https://github.com/WhirlingBits/ha-wb-smarthome/releases) of this repository.

### Releasing

Development happens on GitLab; GitHub is a mirror for HACS. To publish a version:

1. Set `version` in `custom_components/wb_smarthome/manifest.json`, commit and tag it as `v<version>`.
2. Run the manual CI job `push_to_github` (`.gitlab/ci/push_to_github.yml`, needs the CI/CD variable
   `GITHUB_TOKEN`); it pushes `main` and the tags.
3. On GitHub the tag starts the workflow `release` (`.github/workflows/release.yml`): it checks that tag and
   manifest version match and creates the release with `wb_smarthome.zip`. The workflow `validate` runs the HACS
   and hassfest checks on every push.

### Manual

Copy `custom_components/wb_smarthome` to `<config>/custom_components/` and restart Home Assistant.

The integration has no requirements to install: the client library
[`wb-smarthome`](https://gitlab.whirlingbits.de/whirlingbits/wb-smarthome) is embedded in
`custom_components/wb_smarthome/lib/` (see below). It only needs `aiohttp`, which is part of Home Assistant,
so it also works offline and on Home Assistant OS.

## Supported entity types

| Device type | Home Assistant platform |
|---|---|
| `sensor` (incl. diagnostics) | sensor (numeric when the entity has a unit, state class or numeric device class) |
| `binary_sensor` | binary_sensor |
| `switch` | switch |
| `number` | number (`attrs.mode`: auto / box / slider) |
| `select` | select |
| `button` | button |
| `text` | text |
| `light` | light (JSON schema: on/off, brightness, RGB, color temperature, effects, transition) |
| `cover` | cover (open/close/stop, `position`, `tilt`) |
| `climate` | climate (`mode`, `temperature`, range, `fan_mode`, `preset_mode`, `swing_mode`, humidity, `action`) |
| `event`, `trigger`, `tag` | event (triggers fire their `trigger_type`, tags fire `scan` with the tag id) |
| `update` | update (install, progress) |
| `fan` | fan (on/off, `percentage`, `preset_mode`, `oscillation`, `direction`) |
| `lock` | lock (lock, unlock, open; locking/unlocking/jammed states) |
| `valve` | valve (open/close/stop, or position with `attrs.reports_position`) |
| `siren` | siren |
| `scene` | scene (activated on the device) |
| `date`, `time`, `datetime` | date, time, datetime (datetime without zone: local time of Home Assistant) |

Not mapped yet (the device announces them, the integration ignores them): `humidifier`, `water_heater`,
`alarm_control_panel`, `device_tracker`, `notify`, `vacuum`, `lawn_mower`, `image`, `image_url`, `camera`,
`infrared_emitter`, `infrared_receiver`. Each is one new platform file following the pattern of `switch.py`.

## Embedded client library

`custom_components/wb_smarthome/lib/wb_smarthome` is a copy of the library from the repository
`wb-smarthome` (without the simulator). Do not edit it here: change `wb-smarthome`, then

```bash
tools/sync_lib.sh                 # copies ../wb-smarthome/src/wb_smarthome, writes lib/SOURCE.txt
tools/sync_lib.sh --check         # CI: fails if the copy is outdated
```

The integration imports it with `from .lib.wb_smarthome import ...`. The tests check that no module imports
an installed `wb_smarthome` package and that the copy matches `../wb-smarthome` when it is checked out.

## Development

Tests run against a real Home Assistant and the device simulator of `wb-smarthome` (Python 3.13+). The installed
`wb-smarthome` package is only used for the simulator:

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt      # or: pip install -e "../wb-smarthome[simulator]"
pytest
```

Try it in a Home Assistant test instance (Docker, host network, port 8125, the integration mounted from this
repository):

```bash
docker compose -f devenv/docker-compose.yml up -d     # http://<this host>:8125
docker logs -f wb-smarthome-ha-test                   # debug log of the integration
```

Set *Settings → System → Network → Local network* to `http://<this host>:8125` (needed for battery devices).
After code changes restart Home Assistant (*Developer tools → Restart*).

Without hardware, start the simulator next to it:

```bash
wb-smarthome-simulator --mdns --demo 5     # appears under "Discovered" in Home Assistant
```

## Towards Home Assistant core

1. Core does not accept embedded libraries: publish `wb-smarthome` on PyPI, delete `lib/`, set
   `"requirements": ["wb-smarthome==<version>"]` and change the imports back to `from wb_smarthome import ...`.
2. Fork `home-assistant/core`, move `custom_components/wb_smarthome` to `homeassistant/components/wb_smarthome`
   and the tests to `tests/components/wb_smarthome`, drop `version` from `manifest.json`, add `codeowners`,
   run `python -m script.hassfest` and `python -m script.translations develop`.
3. Brand images: PR to `home-assistant/brands` (`core_integrations/wb_smarthome/icon.png`, `logo.png`).
4. New integrations are reviewed with the Integration Quality Scale (Bronze is the minimum).
