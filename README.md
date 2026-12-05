# FlowQ for Home Assistant

A [Home Assistant](https://www.home-assistant.io/) integration for print farms
run with FlowQ. It talks to FlowQ's public API directly, so
it needs a FlowQ API key and nothing installed on the farm.

> **Status: first release, 0.1.0.** Setup, printer selection, printer status
> and the Ready button work. [CHANGELOG.md](CHANGELOG.md) tracks what is in
> each release.

This project is independent and is not affiliated with or endorsed by FlowQ.
See [NOTICE](NOTICE).

## Install

The integration installs through [HACS](https://hacs.xyz/) as a custom
repository:

1. In Home Assistant, open **HACS**.
2. Open the menu (top right) and choose **Custom repositories**.
3. Enter `https://github.com/malamaker/ha-flowq`, choose the type
   **Integration**, and select **Add**.
4. Search HACS for **FlowQ**, open it and select **Download**.
5. Restart Home Assistant.

Home Assistant 2026.3 or newer is required.

### Manual install

Copy `custom_components/flowq` from this repository into the
`custom_components` folder of your Home Assistant configuration directory, then
restart Home Assistant.

## Setup

Go to **Settings → Devices & services → Add integration** and choose **FlowQ**.

1. **API key.** Create a key in FlowQ's settings and paste the whole of it, in
   the form `key-id.secret`. Home Assistant checks it by reading your printers
   before saving anything.
2. **Printers.** Every printer FlowQ lists as idle is offered, all ticked.
   Untick any you do not want in Home Assistant. Your FlowQ account may include
   printers that are not yours to control, so check the list.
3. **Add new printers automatically** (on by default). When FlowQ lists a printer
   this integration has not seen before, it becomes a device without asking.

One entry is one FlowQ account. A second key for an account that is already set
up is refused when FlowQ lists any of that account's known printers as idle,
because its printers would appear twice. If every printer is busy at that moment
the check cannot tell, so add a second key only for a different account.

## Options

Open the integration and choose **Configure** to change:

- **Printers**: which printers are devices. Unticking one removes its device and
  entities; ticking it again restores them with the same entity ids.
- **Add new printers automatically**: as in setup.
- **Update interval**: how often FlowQ is read, from 15 to 3600 seconds
  (default 30).

## Entities

Each selected printer is a device named as in FlowQ, with these entities. If you
rename a printer in FlowQ, the device follows, unless you renamed it yourself in
Home Assistant.

| Entity | Key | Type | What it shows |
|---|---|---|---|
| Status | `status` | Sensor (enum) | FlowQ's status for the printer: preparing, starting, printing, idle, busy, ready, attention, paused, stopped, finished or error. A value FlowQ adds later reads unknown, and the `raw_status` attribute keeps the text. |
| Time left | `time_left` | Sensor (duration, shown in minutes) | Time left on the current print, as FlowQ reports it. Unknown when nothing is printing. FlowQ reports seconds; Home Assistant shows whole minutes. To see hours instead, open the entity's settings and change **Unit of measurement**. |
| Current file | `current_file` | Sensor | The file being printed. Unknown when nothing is printing or the print was not started through FlowQ. |
| Ready | `ready` | Button | Tells FlowQ the printer's bed is clear, so FlowQ can start its next print. See [The Ready button](#the-ready-button) before automating it. |
| Connection | `api_reachable` | Binary sensor (connectivity, diagnostic) | On the account's own device: on while Home Assistant can read FlowQ with this key, off when it cannot. It stays available while FlowQ is down, so an automation can react to the outage. |

## A dashboard card per printer

Home Assistant's automatic dashboard gives each entity its own tile, so one
printer spreads over four tiles. On that dashboard the Ready tile reads
**Unknown** until its first press and then a time: a button's state is the
time it was last pressed, not anything about the printer.

An Entities card puts one printer on one card, with Ready as a row that has a
**Press** action. Edit a dashboard, add a card, choose **Manual**, and paste:

```yaml
type: entities
title: Bay 1
entities:
  - entity: sensor.bay_1_status
    name: Status
  - entity: sensor.bay_1_time_left
    name: Time left
  - entity: sensor.bay_1_current_file
    name: File
  - entity: button.bay_1_ready
    name: Ready
```

Replace `bay_1` with your printer's entity IDs: open the printer's device page
(**Settings > Devices & services > FlowQ**) and each entity's settings show
its ID. Add one card per printer; a dashboard of cards in a grid or masonry
view fits a whole farm on one screen.

Read [The Ready button](#the-ready-button) before you press it from a card: it
starts the printer's next print.

## The Ready button

Pressing **Ready** does what marking a printer ready in FlowQ does: it tells
FlowQ the bed is clear, and **FlowQ may start the next print on that printer
straight away**. Treat it like the button in FlowQ, not like a status toggle.

- It is **on by default**, for every printer you selected. To remove it from a
  printer, open the entity and disable it (**Settings → Devices & services →
  Entities → Ready → ⚙ → Enabled**), or deselect the printer in **Configure**.
- One press sends exactly one request, and **a failed press is never retried**:
  a press that may have reached FlowQ must not become two. You see an error
  saying which of these happened:
  - FlowQ refused it. FlowQ gives no reason; check the printer in FlowQ.
  - FlowQ answered with an error status, or with something unreadable. Check
    FlowQ before pressing again: the press may still have been acted on.
  - No answer came. The press **may or may not have been received**; check FlowQ
    before pressing again.
  - FlowQ's rate limit was reached, with how long to wait.
  - FlowQ refused the key (Home Assistant asks you to re-authenticate).
- A second press of the same printer while the first is still waiting is
  refused and sends nothing.
- The button works whatever the status sensor says. FlowQ decides; the status
  shown can lag behind or be wrong. It is unavailable only when Home Assistant
  cannot read FlowQ at all.
- Every press leaves one line in the Home Assistant log naming the printer and
  how it ended.
- The button's own state is the time it was last pressed, set by Home
  Assistant before FlowQ answers. It records attempts, not confirmations, so do
  not trigger automations on it.

### Example: press Ready from a physical button

Press Ready only when a person has looked at the bed. A press triggered by a
time or by a status change can start a print onto a bed that is not clear.

```yaml
automation:
  - alias: "Bay 1: bed cleared"
    triggers:
      - trigger: state
        entity_id: event.bay_1_bed_clear_button  # a physical switch by the printer
        # A switch dropping off the network and coming back is not a press.
        not_from: [unavailable, unknown]
        not_to: [unavailable, unknown]
    actions:
      - action: button.press
        target:
          entity_id: button.bay_1_ready
```

## How the data updates

The integration polls FlowQ's cloud API every update interval (30 seconds by
default), making two requests each time: the idle printers and the active
prints. FlowQ allows 300 requests a minute per account, shared with anything
else using that account. If FlowQ asks it to slow down, nothing is sent until
the wait FlowQ gave has passed. If one of the two requests fails, the entities
show what the other one says; if both fail, the printers become unavailable and
**Connection** on the FlowQ device turns off. A rejected key asks you to re-authenticate under
**Settings → Devices & services**.

After a confirmed Ready press the integration reads FlowQ again straight away.

## Known limitations

- **FlowQ's status is not reachability.** It is what FlowQ's cloud last heard,
  not whether a printer can be reached on your network right now. For local
  state, use a source on the farm network itself.
- **No progress percentage.** FlowQ's API reports time left, not progress.
- **A printer appears the first time FlowQ lists it as idle.** FlowQ has no
  list of an account's printers, only idle printers and active prints, so a
  printer that is busy when you set up appears once its current print ends.
  A printer that is always printing, needs attention, or is offline in FlowQ
  never appears until it goes idle once. If one is missing, check its state in
  FlowQ. Once it is idle it is added within one update when **Add new printers
  automatically** is on, or can be ticked under **Configure**.
- **FlowQ's listings are read as one page.** FlowQ has never sent a paged
  listing. If a listing ever arrives as an object with keys beside its rows,
  the log warns once, naming those keys. Paging signalled some other way, such
  as in headers, would not be noticed.
- **Live status needs unique printer names.** FlowQ ties a print to its printer
  only by name. If two printers share a name, neither shows its prints until
  one is renamed in FlowQ. The log says so once.
- **A printer that leaves FlowQ is not deleted automatically.** It becomes
  unavailable. Delete its device yourself from the device page; this is allowed
  only for a printer that was in neither of FlowQ's lists at the latest update,
  and only when both lists answered.

## Troubleshooting

- **"Could not reach FlowQ" during setup or printers unavailable:** check that
  Home Assistant can reach the internet, then look at **Connection** on the FlowQ device.
- **A printer is missing:** it is busy, deselected in **Configure**, or new while
  automatic adding is off. Busy printers appear when FlowQ next lists them idle.
- **Status reads unknown:** read the `raw_status` attribute; FlowQ sent a status
  this version does not know. Please report it.
- **Diagnostics:** the integration's menu offers **Download diagnostics**. The
  file holds counts, statuses and timings only: no API key, FlowQ ids, printer
  names or file names.

## Removal

1. If the integration has been set up, go to **Settings → Devices & services**,
   open **FlowQ**, and delete each entry. Deleting an entry also deletes the list
   of printers it remembered.
2. In **HACS**, open **FlowQ** and choose **Remove**. For a manual install,
   delete the `custom_components/flowq` folder instead.
3. Restart Home Assistant.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and
[SECURITY.md](SECURITY.md) to report a vulnerability privately.
[docs/quality-scale.md](docs/quality-scale.md) lists which of Home Assistant's
quality-scale rules this integration meets and which are planned.

## Licence

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
