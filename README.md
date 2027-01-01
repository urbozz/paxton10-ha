# Paxton10 for Home Assistant

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=urbozz&repository=paxton10-ha&category=integration)

This custom integration connects Home Assistant to a Paxton10 access control server. It shows each door's lock state, fires an event for each door event in the Paxton log, can show the status of the door controllers and entry panels, and, if you turn it on, adds an **Open** button for each door, gate, and barrier.

It uses the Paxton10 web app's internal API. Paxton doesn't document or support that API, so a Paxton software upgrade can break the integration. It was built against Paxton10 4.11 SR1 (`4.11.9753.20528`), and also runs on 4.12 (`4.12.9798.29428`) and 4.13 (`4.13.9804.22498` and `4.13.9838.28844`).

Paxton10 for Home Assistant is an unofficial community project, not affiliated with or endorsed by Paxton Access Ltd. Product names, trademarks, and logos are the property of their respective owners, and are used only to identify the system this integration works with.

## Prerequisites

- A Paxton10 system. This integration doesn't work with Paxton Net2 or other Paxton systems, which use different software.
- Home Assistant 2026.10.0 or later.
- A network path from Home Assistant to the Paxton10 server (Direct), or Paxton remote access turned on for the site (Remote).
- A dedicated Paxton10 account for Home Assistant, so the Paxton event log shows which actions came from Home Assistant. Build and test with an administrator account first, then move to an account with only the permissions it needs, using **Reconfigure**: see [Paxton account permissions](#paxton-account-permissions).

## Install

### Marketplace

Paxton10 is in the Home Assistant Marketplace catalogue, so you don't need to add it from a link.

1. In Home Assistant, go to **Settings > Marketplace**, and search for **Paxton10**. Alternatively, click the badge at the top of this page.
2. Select **Install**, then select **Install** again in the dialog.
3. If Home Assistant asks for a restart, restart it.

The Marketplace offers published releases only, not the latest code on `main`. On Home Assistant 2026.10, which has no Marketplace, install Paxton10 from HACS in the same way.

### Manual

1. Download `paxton10.zip` from the latest [release](https://github.com/urbozz/paxton10-ha/releases/latest).
2. In your Home Assistant configuration folder, create the folder `custom_components/paxton10`, and unzip `paxton10.zip` into it. The zip holds the integration's files with no folders around them, so `manifest.json` ends up at `custom_components/paxton10/manifest.json`.
3. Restart Home Assistant.

## Set up

1. In Home Assistant, go to **Settings > Devices & services**.
2. Click **Add integration**, then search for **Paxton10**.
3. In **Connection**, choose **Direct** or **Remote**.
4. Enter the server details and the Paxton account on one screen:
   - Direct: in **Server address**, the server's IP address or host name, for example `192.0.2.10`.
   - Remote: in **Remote ID**, the ID from the site's remote access address, for example `abc123`. You can paste the whole address, such as `https://abc123.paxton10remote.com`.
   - The Paxton account's username (email address) and password.

   The integration signs in straight away. If it can't, the error and its cause appear on the same screen, so you can fix the address and try again.
5. Check the server name, software version, doors, and devices found.
6. Choose whether to turn on **Allow door control**, **Include controllers and entry panels**, and **Include user names in events**. All three are off by default. You can change them later in **Configure**.
7. Click **Submit**.

Home Assistant stores only the SHA-1 password hash that the Paxton10 sign-in expects, never the password. That hash is enough to sign in to this Paxton10 server, so treat Home Assistant backups as sensitive.

### Installation parameters

| Parameter | Description |
|---|---|
| Connection | **Direct** connects to the server over HTTPS. The server's self-signed certificate isn't checked. **Remote** goes through Paxton's remote access relay at `p10remote.com`. Use Direct when Home Assistant can reach the server: it's faster, and it keeps all traffic on your network. Use Remote when it can't, or as the fallback route. Every Remote request goes through Paxton's relay, so the integration reads less often on Remote: see [How data updates](#how-data-updates). |
| Server address (Direct) | The server's IP address or host name, with an optional port. A pasted URL is reduced to its host. |
| Remote ID (Remote) | The site's remote ID. A pasted `paxton10remote.com` address is reduced to its ID. |
| Username | The Paxton10 account's email address. |
| Password | The Paxton10 account's password. Only its hash is stored. |
| Allow door control | See [Options](#options). |
| Include controllers and entry panels | See [Options](#options). |
| Include user names in events | See [Options](#options). |

To change the connection or the Paxton account later, open the integration, click the three dots, then click **Reconfigure**. You can switch to another account on the same site without deleting the integration, so entity names, areas, and dashboards are kept. Enter the new account's password; to change only the address, leave the password blank to keep the current one. Reconfigure refuses a server that belongs to a different site. If you switch between Direct and Remote while a fallback route is on, also update the fallback address in **Configure**: Reconfigure doesn't change it, and it must belong to the other route. If the password changes, Home Assistant asks you to sign in again.

## Paxton account permissions

Paxton10 controls what an account can do with two kinds of permission. Building permissions say which doors the user can open. Software permissions say what the user can see and change in the Paxton10 software. Each part of the software is set to Full, Read, or Events.

| What the integration does | What the Paxton account needs |
|---|---|
| Doors, their names, and the Lock sensor | Read permission on the doors. |
| The door each event happened at | Events permission on the doors. |
| The event log | The **Reports** software permission. Without it, the integration logs a warning and fires no door events. Everything else keeps working. |
| Controllers, entry panels, and the summary | Permission to see them in Paxton10. The exact setting hasn't been mapped yet. Without it, those entities aren't created. |
| **Open** buttons | Read permission on the doors: without it, Paxton10 4.11 doesn't let the account open them from software. Paxton's lockdown application note (APN-0063) says that software opens also follow the user's building permissions, so give the account building permission to each door it opens. How Paxton refuses an account without it hasn't been tested. |

The integration never changes Paxton's configuration, so it doesn't need Full permission.

### A login that sees only one person's activity

Each user can have their own Home Assistant, signed in with their own Paxton account, that shows only their own door events. Paxton10 4.11 filters events by the person's software permission, both in the event log and on the live feed.

Paxton's software permissions select groups of people, not individuals. So first, add the person to a group of their own: a person can belong to several groups, and the new group doesn't change their door access unless you add it to a building permission.

Then create a software permission for them, apply it to their own person record, and give it these software elements. To move an existing installation to that person's account, use **Reconfigure**.

| Software element | Read | Events | Why |
|---|---|---|---|
| Reports | Yes | | The event log. |
| Devices, or the device groups the person uses | Yes | | The doors, their names and state, and opening them. |
| The device groups the person uses | | Yes | Adds which door each of their events happened at. Without it, the events carry only a reader's serial number. It doesn't add other people's events. |
| People: the person's own group | | Yes | Their events, and no one else's. |

Leave everything else unticked, including Software events and Hardware events.

With this set-up, tested on 4.11:

- Door events, from the event log and the live feed, are only that person's own, including their opens from software. Other people's events, exit button presses, and intercom calls don't appear.
- The Lock sensors still show every unlock and relock of the doors the account can see, without saying who. A door's real lock state isn't personal data.
- The server's summary sensors (Active users and the others) are site-wide figures.
- Leave **Include controllers and entry panels** off: a person's own login rarely needs the building's hardware, and it saves most of the traffic, which matters if each person's Home Assistant uses Remote.
- Each of the integration's sign-ins appears in Paxton's event log under that person's name.

**Not tested:** whether **Open** is limited to the doors the person can open with a credential. Paxton's documentation says software opens follow building permissions (APN-0063). Before you turn on **Allow door control** for a login like this, check that **Open** fails on a door the person has no building permission for.

## Options

Open the integration and click **Configure**.

| Option | Default | Description |
|---|---|---|
| Allow door control | Off | Adds an **Open** button for each door, gate, and barrier (Paxton calls them access points). When off, Home Assistant creates no buttons and the client refuses every write. |
| Include controllers and entry panels | Off | Adds a device for each controller and entry panel, with Connectivity, Status, Battery, Battery state, Power supply, Firmware, and IP address. Reading them is most of the integration's traffic on a site with several controllers (about 80% on Direct at the 13-door test site), so leave it off if you only need doors, their lock state, events, and **Open**, as most users do. Turn it on to monitor the building's hardware, for example to be told when a controller goes offline or loses mains power. Turning it off removes those devices. Installs from before version 0.7.12 keep it on. |
| Use a fallback route | Off | If the configured route fails, try the other one. Home Assistant raises a repair issue while it uses the fallback. Every hour it tests the main route on a separate connection, and switches back only once that connection signs in. |
| Fallback address or remote ID | Empty | The address or remote ID for the fallback route. Required when the fallback is on. |
| Include user names in events | Off | Adds the user's name to door events. User names are personal data. |
| Include credential names in events | Off | Adds `credential_name` to access events: the name the credential was given in Paxton, as it was entered. Paxton has no credential type field, so the integration doesn't report one. |

Changing an option reloads the integration.

How often the integration reads from Paxton isn't an option. Home Assistant's rules for its own integrations say that polling intervals shouldn't be configurable, and this integration follows them. The intervals are fixed, and chosen to keep traffic low. See [How data updates](#how-data-updates).

## Supported devices

| Paxton10 item | Home Assistant device |
|---|---|
| Server | One device with the system summary and software version. |
| Door controller (GEN1 and GEN2) | One device per controller, named after the door it drives, connected via the server. Only with **Include controllers and entry panels** on. |
| Door, gate, or barrier | One device per door, connected via the controller that drives it. A door no controller drives, or any door while **Include controllers and entry panels** is off, is connected via the server. |
| Entry panel | Only with **Include controllers and entry panels** on. One device per panel, named after the door it serves. A panel that serves no door keeps its Paxton name, or is called **Entry panel** and its ID if Paxton only has its serial number. |

The integration doesn't suggest areas. Paxton door names usually include the floor already, and Home Assistant adds the area to new entity IDs, so a suggested area would repeat it. Assign areas yourself in **Settings > Areas, labels & zones**.

Contacts, push buttons, break glass units, and other inputs in the device tree aren't added. Cameras, users, credentials, and temporary PINs aren't supported.

## Entities

| Device | Entity | Notes |
|---|---|---|
| Server | Active users, Total users, Unacknowledged alarms, Offline devices | From `System/Summary`. Created only if the account can read it. Active users is Paxton's own count, which Paxton can leave hours out of date: see [Known limitations](#known-limitations). |
| Server | Total devices, Software version | Diagnostic. Total devices comes from the same summary, so it needs the same permission. |
| Door | Open (button) | Only when **Allow door control** is on. Releases the door for its door open time, the same as opening it from the Paxton10 software, then it relocks. There's no command to keep a door unlocked or to lock it: see [Known limitations](#known-limitations). If Paxton accepts the request but the door doesn't unlock within 5 seconds, the press fails with an error. |
| Door | Event (event) | Named after the door, for example `event.main_entrance_door`. See [Events](#events). |
| Door | Lock (binary sensor) | On while the door is unlocked: for its door open time after a credential, exit button, or **Open** press, while a time profile or toggle operating mode keeps it unlocked, while a fire alarm releases it, or while it's held open. Off while locked. The `door_state` attribute gives Paxton's state: `locked`, `unlocked`, `forced_or_left_open`, `offline`, or `online`. Unavailable while Paxton reports the door offline, and unknown while it reports `online`, which says the door is connected but not whether it's locked. Created only if the server and account can read door state. |
| Door | Forced or left open (binary sensor) | **Untested.** Disabled by default. On while Paxton reports the door forced or left open. Needs a door contact fitted and wired to the controller. Built from the Paxton10 web app's door states, but no live site has reported this state yet, so how and when it clears is unconfirmed. Turn it on per door in the entity settings, and report what you see. |
| Controller and entry panel | Connectivity (binary sensor) | Diagnostic. On while the device is connected to the server, including while it runs on battery, updates its firmware, or refreshes. Off while it's offline, rebooting, or reinstating. |
| Controller and entry panel | Status | Diagnostic. `online`, `online_on_battery`, `updating`, `offline`, `refreshing`, `reinstating`, or `rebooting`, as the web app shows them. `online_on_battery` means the controller has lost mains power. |
| Controller and entry panel | Firmware | Diagnostic. |
| Controller and entry panel | IP address | Diagnostic. Disabled by default. |
| Controller | Battery | Diagnostic. `good`, `low`, `critical`, or `not_connected` (no battery fitted). Matches the web app's battery icon, so a fitted battery that reports no charge shows its charging state as `low` (charging) or `critical` (discharging). |
| Controller | Battery state | Diagnostic. `charging` or `discharging`. |
| Controller | Power supply | Diagnostic. `external` (mains) or `failure` (running on battery). |

The controller and entry panel entities exist only with **Include controllers and entry panels** on.

The battery and power supply states use the codes from the Paxton10 web app. A code the web app calls unknown shows as unknown.

Every press of an **Open** button is logged at info level with the door's name, and appears in the Paxton event log as opened by software.

## Events

The integration fires a `paxton10_event` event on the Home Assistant event bus for each new entry in the Paxton event log, and triggers the matching door's event entity.

| Field | Description |
|---|---|
| `event_type` | See [Event types](#event-types). `other` for a type the integration doesn't know, with Paxton's number in `event_type_id`. |
| `reader` | `entry` or `exit`: which reader an `access_permitted` event came from. `null` for other events. |
| `event_type_id` | Paxton's numeric event type. |
| `event_id` | Paxton's event ID, a 24-character string. It doesn't sort by time. |
| `entity_id`, `device_id` | The door's event entity and device in Home Assistant. Use these in automations. Both are `null` for events that aren't about a known door. |
| `door_entity_id`, `door_name` | The door's numeric ID and name in Paxton. Both are `null` for events that aren't about a known door. |
| `time` | When the event happened, in ISO 8601 format. |
| `user_name` | Only when **Include user names in events** is on. For intercom events, the user who was called. |
| `credential_name` | Only when **Include credential names in events** is on. The name the credential was given in Paxton. Never the credential's number. |
| `config_entry_id` | The integration entry the event came from. |

### Event types

| `event_type` | Paxton type | What happened |
|---|---|---|
| `access_permitted` | 5 | A credential opened the door. `reader` says whether it was the entry or exit reader. |
| `exit_request` | 6 | Someone pressed the exit button. |
| `opened_by_software` | 7 | An operator, Home Assistant, or an intercom release opened the door from software. |
| `unknown_credential` | 1 | Access denied: the credential isn't known. |
| `lost_credential` | 2 | Access denied: the credential is marked lost. |
| `no_permission` | 4 | Access denied: the user has no permission for this door at this time. |
| `access_not_made` | 3 | Access was granted, but the door wasn't opened. |
| `intercom_unlocked` | 140 | The called user unlocked the door from their intercom. |
| `intercom_not_unlocked` | 141 | The called user declined to unlock the door. The called user's name isn't extracted yet for this type. |
| `call_made` | 145 | Someone called a user from the entry panel. |
| `call_not_answered` | 142 | The called user didn't answer. |
| `unlocked`, `relocked` | 8, 9 | A time profile unlocked or relocked the door. |
| `toggled_open`, `toggled_closed` | 17, 18 | The door was toggled unlocked or locked again, by a credential in toggle operating mode or by a trigger and action. |
| `left_open` | 10 | The door was left open. |
| `closed` | 11 | The door closed. |
| `forced` | 16 | The door was forced open. |
| `operator_logged_on` | 700 | Someone signed in to the Paxton10 software, including the integration itself when it renews its sign-in token, about every 12 hours. Its sign-in at start-up doesn't fire, because it happens before the integration starts listening. Not about a door. |
| `operator_logged_off` | 701 | Someone signed out of the Paxton10 software. Not about a door. |
| `operator_logged_on_remotely` | 708 | Someone signed in to the Paxton10 software through remote access. Not about a door. |

The numbers come from the Paxton10 4.11 web app, except the intercom types, which were read from a live event log. Types 2, 3, 4, 8 to 11, 16, 17, 18, and 708 haven't been seen live yet, so their descriptions follow the web app's names for them.

Events that aren't about a door, such as the sign-in types, fire `paxton10_event` with `entity_id` and `device_id` set to `null`, and don't trigger a door's event entity. They still appear in **Activity**, for example "Paxton10 logged a sign-in by Alex Smith".

Events from before Home Assistant started are never replayed.

Each event also appears in **Activity**, both in the sidebar and on the door's device page, for example "Front Door logged access permitted by Alex Smith (credential: Keyfob 12)". The user's name appears only when **Include user names in events** is on, and the credential's name only when **Include credential names in events** is on.

## How data updates

- **Events:** live, on Direct and Remote. The integration subscribes to the server's live event feed, the same one the Paxton10 web app uses, and fires each event as it arrives. On Direct that's usually within a second. With **Include user names in events** on, an event whose live message names the user by ID only first waits for one event log read to get the name. On Paxton10 4.11, fob and card events arrive with the name, and software opens don't. If that read fails, the event still fires, without the name. Every 5 minutes the integration also reads the event log, in case the feed missed one.
- **Events while the live feed is down:** every 10 seconds, the integration reads the newest 50 entries in the event log and fires the ones it hasn't seen. It tries the live feed again with backoff, up to every 5 minutes.
- **Door lock state:** live on the same feed, and also read every 30 seconds. A poll never overwrites a newer live update. A door added while Home Assistant is running uses only the 30-second read until the live feed next reconnects.
- **Summary:** every 30 seconds. The figures are Paxton's own, and Paxton doesn't always keep them up to date: see [Known limitations](#known-limitations).
- **Controllers and entry panels** (connectivity, status, battery, power supply, firmware), only with **Include controllers and entry panels** on: the full list is large, about 57 KB per controller, so it's read only when needed. That's straight away when the summary's offline device or unacknowledged alarm count changes, or when a controller reports a hardware event (such as a restart, a reinstate, going offline or online, a power failure, or a low battery), and otherwise every 10 minutes (30 minutes on Remote). If the account can't read the summary, nothing else would show a change, so the list is read every 30 seconds instead. The hourly layout check reads the list too, and counts as one of these reads. A restart or reinstate shows within about a second, through its hardware event. Going offline should log a hardware event too, but that hasn't been seen on a live site yet; failing that, it shows once Paxton's offline device count changes, or at the next controller read. A change that moves neither count and logs no event, such as a firmware version, can take up to 10 minutes (30 on Remote) to show.
- **Layout:** every hour, the integration reads the device tree again, and the controller list if **Include controllers and entry panels** is on. It adds new doors and devices at once. It removes a door or device only when two of these checks in a row don't find it, so one incomplete reply from Paxton can't remove your doors. Until then, a missing door stays available, and a missing controller or entry panel shows as unavailable. A door that was already missing when Home Assistant started is unavailable until Paxton lists it again. If Paxton returns no doors at all, or no controllers at all, the integration treats that as a fault and doesn't remove them. You can delete a device yourself, from its page, once it's gone from the server.

If the 30-second read fails (the summary, door state, or the controller list when it's due), every entity becomes unavailable and Home Assistant logs it once. An event log read that fails does the same only while the live feed is down. Entities stay unavailable until the read that failed succeeds again. A success on the other read doesn't hide the failure. The 30-second read tries again after a minute, then with backoff up to 5 minutes, and straight away once Paxton accepts a sign-in again. While the live feed is down, the event log is still tried every 10 seconds. Tokens last 12 hours. The integration signs in again by itself when a token expires. After a failed sign-in, it waits 10 seconds before the next one, doubling up to 5 minutes. If Paxton says the username or password is wrong, polling stops and Home Assistant asks you to sign in again, so a changed password can't lock the account. While the Paxton server starts up, for example after an upgrade, Paxton can refuse a sign-in for a short time without saying the credentials are wrong. The integration retries that, and only asks you to sign in again if it lasts 15 minutes.

While the live feed is up, a failed event log read leaves entities available, because the feed still delivers events. The integration tries the read again after at least 30 seconds, and usually within two minutes. If three of those reads in a row fail, it logs one warning.

An event never fires twice, even when it arrives both live and from the event log. A live feed failure on its own doesn't make entities unavailable, because the event log covers the gap. Home Assistant logs at info level when the live feed connects and when it falls back to polling. Diagnostics show which is in use as `event_source`: `live` or `polling`, or `starting` for a moment after start-up.

On Direct, the live feed is an ASP.NET SignalR 2 long poll at `/signalr` on the server. On Remote, the same events and door states arrive through Paxton's remote access relay, on the connection the integration already uses for everything else, so Remote needs no extra network access.

## Examples

Notify when a particular door is forced. In the automation editor, this is the **Event received** trigger on the door's event entity:

```yaml
triggers:
  - trigger: event.received
    target:
      entity_id: event.main_entrance_door
    options:
      event_type:
        - forced
actions:
  - action: notify.notify
    data:
      message: Main entrance door was forced open
```

Notify when any door is forced, including doors added later. This uses the `paxton10_event` bus event, which also names the door:

```yaml
triggers:
  - trigger: event
    event_type: paxton10_event
    event_data:
      event_type: forced
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.event.data.door_name }} was forced open"
```

Open a gate from a dashboard button or an automation (needs **Allow door control**):

```yaml
actions:
  - action: button.press
    target:
      entity_id: button.vehicle_gate_open
```

Alert when a controller goes offline (needs **Include controllers and entry panels**):

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.main_entrance_door_controller_connectivity
    to: "off"
    for: "00:05:00"
actions:
  - action: notify.notify
    data:
      message: Main entrance door controller is offline
```

Alert when a controller loses mains power and runs on its battery (needs **Include controllers and entry panels**):

```yaml
triggers:
  - trigger: state
    entity_id: sensor.main_entrance_door_controller_status
    to: online_on_battery
actions:
  - action: notify.notify
    data:
      message: Main entrance door controller has lost mains power
```

Entity IDs depend on your areas and names. Check them in **Settings > Devices & services > Entities**.

## Use cases

- Alerts for forced doors, doors left open, and, with **Include controllers and entry panels** on, offline controllers.
- Releasing the gate for a visitor or a delivery from Home Assistant.
- A dashboard of door lock state and unacknowledged alarms, plus controller status with **Include controllers and entry panels** on.
- Recording door activity alongside other building systems.

## Known limitations

- The API is undocumented and can change with any Paxton upgrade. Paxton publishes integration documentation for Net2 only, not Paxton10.
- Paxton10 has no software command to keep a door unlocked or to lock it. Its software open is a timed release, which is what the **Open** button sends. A door stays unlocked only through Paxton10's own configuration: toggle operating mode, a time profile, triggers and actions, or a fire alarm. That's why the integration has an **Open** button and a Lock sensor, not a lock entity.
- Paxton10 doesn't open a door from software while an intruder alarm covering it is armed, or while the door is in lockdown, unless the account is exempt from the lockdown. Paxton accepts the request anyway, so the integration waits up to 5 seconds for the door to unlock, and fails the press if it doesn't. If the door is already unlocked, or the account can't read door state, it can't check, so the press succeeds once Paxton accepts it.
- Lockdown events (lockdown activated or deactivated, doors entering or leaving lockdown) arrive as `other`.
- While the live feed is down, events are polled. A door event can then take up to 10 seconds to appear.
- The Lock sensor shows the lock state, not whether the door is physically open. Paxton only reports forced or left open with a door contact fitted, and the integration then shows it as unlocked, with `door_state` set to `forced_or_left_open`.
- The **Forced or left open** sensor is untested on a live site. The forced and left open door events (`forced`, `left_open`) are separate: they come from Paxton's events, live or from the log, and don't depend on this sensor.
- While polling, if more than 50 events happen between two polls, only the newest 50 are fired.
- Controller status and the summary are polled, not pushed. Paxton accepts the live feed's controller status and battery subscriptions but sent nothing during a live controller restart and reinstate, so the integration doesn't use them. The hardware events that trigger an early device refresh come from the Paxton10 web app's event list. Only type 12, which Paxton logs when a controller restarts or is reinstated, has been seen on a live site.
- The Connectivity mapping comes from the Paxton10 web app's status list. Online and refreshing have been seen live. Offline, on battery, updating, rebooting, and reinstating haven't yet.
- The controller list is large (about 57 KB per controller) because Paxton includes every input and output. That's why it's read every 10 minutes (30 on Remote), or when something changes, rather than every 30 seconds. Traffic scales with the number of controllers: about 8 MB a day per controller on Direct, and about 3 MB a day per controller on Remote. Before version 0.7.0, which read it every 30 seconds, it was about 165 MB a day per controller. The rest adds about 25 MB a day, depending on how busy the doors are. With **Include controllers and entry panels** off, the controller list is never read, so the integration uses only that 25 MB or so. On Remote, all of it goes through Paxton's relay, which Paxton doesn't support for this use and could limit.
- **Active users** can be hours out of date. Paxton resets it at midnight UTC, and recalculates it only when a new session starts: when someone signs in to the Paxton10 web app, or when Home Assistant starts or reloads the integration. It doesn't change each time someone uses a credential, and reading it more often doesn't help. Signing in again on a schedule would refresh it, but every sign-in adds an "operator logged on" entry to Paxton's event log, so the integration doesn't. Use door events for anything that needs to be timely. The offline device count comes from the same summary. A controller that restarts or is reinstated also logs a hardware event, which triggers a controller read straight away; going offline is expected to as well, but that hasn't been seen on a live site yet.
- Lists are read 100 items at a time, and only the first 100 are read: the controllers, the entry panels, and each group in the device tree. Only the first 200 groups are read. A site with more than this would be missing the rest. The largest site tested has 13 doors.
- The server isn't discovered automatically. Enter its address yourself.

## Safety rules

These rules are enforced in the client (`api.py`) and are covered by the tests:

- The client never sends `DELETE`. `DELETE /api/v2/Events/All` wipes the server's whole event log.
- The client sends `POST` or `PUT` only to paths on its allowlist. The only write on that list is door release (`/api/v2/System/ActivateAppliances`), and it's blocked unless **Allow door control** is on.
- The integration never calls endpoints that look like reads but change configuration, such as `POST /api/v2/device/states`, or `POST` and `PUT` on users, time constraints, dashboards, or permissions.
- Tokens, passwords, and hashes are never logged. Diagnostics redact credentials, addresses, serial numbers, the site ID, the system and server names, user names, and credential names. They do include door names and the names of door groups, so read the file before you share it.
- If the account isn't allowed to read something (HTTP 403 or 405, or 404 for door state), the integration skips those entities instead of failing. A 401 means the sign-in was rejected: the integration signs in again once, and if Paxton says the username or password is wrong, Home Assistant asks you to sign in again. Any other sign-in failure, such as HTTP 502 while the Paxton server restarts, is retried like a network error. So is a refusal that doesn't say the credentials are wrong, unless it lasts 15 minutes.

## Troubleshooting

| Symptom | What to check |
|---|---|
| **Can't connect** during setup | For Direct, check that Home Assistant can reach the server on port 443. For Remote, check that remote access is on in Paxton10. |
| **The username or password is wrong** | Sign in to the Paxton10 web app with the same account. |
| **Open** fails: the door didn't unlock within 5 seconds | Check whether an intruder alarm covering the door is armed, whether the door is in lockdown, and whether the door is online. Also check that the account has Read permission on the door, and building permission to it: see [Paxton account permissions](#paxton-account-permissions). |
| Fewer entities than expected | No controllers or entry panels: check **Include controllers and entry panels** in **Configure**, which is off for new installs. Otherwise the account may lack permission for devices or the summary: try an administrator account to compare. |
| No door events, and the log says the account can't read the event log | The Paxton account lacks the **Reports** permission, which the event log needs. Everything else keeps working without it. Grant the permission in Paxton10, then reload the integration. |
| No door events | Download diagnostics (open the integration, click the three dots, then **Download diagnostics**) and check `event_log_forbidden` and `event_source`. `event_log_forbidden: true` means the account lacks the **Reports** permission (see the row above). If the event log can't be read, the Home Assistant log says so: after three failed reads in a row while the live feed is up, or straight away while it's down, when every entity also becomes unavailable. For more detail, turn on debug logging for `custom_components.paxton10`. `last_event_id` isn't a health check: it's `null` while the event log is empty or unreadable, and it can be set by the start-up read alone. |
| **Paxton10 is using the fallback route** repair | The main route failed. Check the network path. The repair clears itself within an hour of the main route working again. |

For more answers, see the [FAQ](https://github.com/urbozz/paxton10-ha/wiki/FAQ) in the wiki.

Debug logging:

```yaml
logger:
  logs:
    custom_components.paxton10: debug
```

## Remove

1. In Home Assistant, go to **Settings > Devices & services > Paxton10**.
2. Click the three dots, then **Delete**.
3. Optional: remove the integration's files. If you installed it from the Marketplace, Home Assistant offers this as soon as you delete the integration: select **Uninstall**. To do it later, go to **Settings > Marketplace > Paxton10**, then select **⋮ > Uninstall**. If you start there instead, **Delete and uninstall** does step 2 for you. On Home Assistant 2026.10, open **HACS > Paxton10 > ⋮ > Remove**. If you installed it manually, delete `custom_components/paxton10`, then restart Home Assistant.
4. Optional: delete or disable the Home Assistant account in Paxton10.

## Development

The tests use `pytest-homeassistant-custom-component` and a fake Paxton server under the real client, so the allowlist runs in every test. They never contact a real system.

```bash
uv venv -p 3.14 .venv && uv pip install -p .venv/bin/python -r requirements_test.txt
```

```bash
.venv/bin/python -m pytest --cov
```

```bash
.venv/bin/mypy --strict custom_components/paxton10
```

```bash
.venv/bin/ruff check .
```

CI runs the same checks: ruff, mypy, and the tests, plus Home Assistant's hassfest and the HACS validation. The Marketplace still reads `hacs.json`, so that file and its validation stay.

Home Assistant usually releases on the first Wednesday of the month, and its first beta comes out a week earlier. Every day from the 24th to the 8th, which covers that week, and every Monday, a separate job runs mypy and the tests against the newest Home Assistant beta, using Home Assistant's own `pytest-homeassistant` kit, and fails on any deprecation warning about this integration. It's an early warning, so a failure there doesn't mean the current release is broken.

### Releasing

Only changes to the integration itself need a release. Changes to the README, tests, or workflows only need a push.

1. Test on a real system: add the integration over Direct and then over Remote, confirm the entities, and test door release on one door with someone watching it.
2. Push the changes to `main`, and wait for the Tests and Validate checks to pass. Run the **Home Assistant beta** workflow by hand as well.
3. Change `version` in `custom_components/paxton10/manifest.json`, in a commit of its own, for example `Release 1.2.3`.
4. Tag that commit with the same version and a `v` in front, for example `v1.2.3`, and push the commit and the tag.
5. Publish a GitHub release from the tag, with notes on what changed. The **Release asset** workflow checks that the tag matches the manifest, and attaches `paxton10.zip` if it's missing. The Marketplace and HACS install that file.

## Licence

MIT. See `LICENSE`.

This project isn't affiliated with or endorsed by Paxton Access Ltd. Paxton and Paxton10 are trademarks of their owner.
