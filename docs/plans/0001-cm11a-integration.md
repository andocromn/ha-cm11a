# Plan 0001: an X10 CM11A integration for Home Assistant

Status: approved 2026-12-28. Phases 1 to 4 are built and tested against a simulated CM11A. Phases 5 and 6
are not started.

## Goal

Control X10 modules, and react to X10 remotes and sensors, from Home Assistant through a CM11A. It
installs like any other custom integration and is set up entirely on screen.

The CM11A is a plug-in box that sends X10 commands over a house's electrical wiring and reports the
ones it hears. It connects to a computer by RS-232, an older kind of serial port.

## What exists (checked 2026-12-28)

| Option                             | Why it isn't enough                                                                                                          |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Home Assistant's own `x10`         | Runs the separate Heyu program, which Home Assistant OS doesn't include. Lights only. Marked "legacy", with no code owner    |
| XTen2MQTT                          | Works with the CM11A on Home Assistant OS, but is closed source, needs an MQTT broker, and was first published 2026-12-16     |
| CM11 to MQTT add-on                | On and off only, no dimming, and needs an MQTT broker (according to its forum thread)                                        |
| `heyu-x10-bridge`                  | Built around one house, needs Heyu and MQTT, and has no licence, so it can't be reused                                        |

## Design

- **A custom integration,** in `custom_components/cm11a`. The name `x10` is taken by Home
  Assistant's own integration, and HACS doesn't accept ones that override it as defaults.
- **Two parts.** A protocol part that knows nothing about Home Assistant, and the integration on
  top. The first can be tested alone, and could become its own library later.
- **One dependency:** `serialx` (Apache 2.0), which Home Assistant already ships.
- **Set up on screen:** choose the port, then add X10 devices one by one. No YAML.

### Ways to connect

The integration takes any address `serialx` can open:

- **USB to RS-232 adapter** on the Home Assistant machine, passed through if it is a virtual machine.
  A passed-through adapter ties the virtual machine to that host.
- **ESPHome serial proxy:** an ESP32 with an RS-232 level converter, over Wi-Fi. The CM11A can then
  sit at whichever outlet works best, and nothing ties Home Assistant to a host.
- **Serial over the network** from another computer. `serialx` opens `socket://`, `tcp://` and
  `rfc2217://` addresses.

### How the CM11A behaves

From the published protocol document; phase 5 checks these on a real one.

- **Port settings:** 4800 baud, 8 data bits, no parity, 1 stop bit.
- **Sending** takes two steps: pick the unit (such as A1), then the action. The CM11A returns a
  checksum, the integration confirms it, and the CM11A says when it is done. One command at a time,
  so commands wait in a queue.
- **Receiving:** when it has heard something, the CM11A repeats `0x5A` every second until answered.
- **After a power cut** it repeats `0xA5` and ignores everything else until its clock is set. The
  integration has to answer this, or nothing works after an outage.
- **A trap:** a checksum can happen to equal `0x5A` or `0xA5`. The code must tell them apart from
  what it is waiting for.
- **Stored timers and macros** in the CM11A can act without Home Assistant. The first version never
  writes that memory. If a stored one runs, the integration logs it and shows a repair notice.

### What X10 can't do

- **Most modules never report back,** so states are Home Assistant's best guess, and are marked that
  way.
- **Remotes make that worse.** Their commands go straight to the module. If a remote sends six dims and
  the CM11A hears two, the lamp may be at 50% while Home Assistant shows 89%, with no sign of a problem.
- **Dimming is relative on many modules:** "a bit dimmer", in 22 steps, not "to 40%".
- **It is slow,** and signals can be lost between circuits or in surge protectors and UPSs.

The README says all this plainly.

### Keeping track of state

Nothing can detect a missed command on a module that can't report back. So the integration tracks what
it can, and sets levels in ways that don't depend on the old level being right.

**What the CM11A remembers.** It keeps on, off and "dimmed" for the 16 units of one house code, and
`0x8B` reads that back. It does not keep a level, and it misses whatever it didn't hear. Heyu's
`info` command shows this record; Heyu tracks levels for every house code itself, separately.

**What the integration does:**

- **Tracks every house code** from commands sent and heard, including how far each heard dim went.
- **Reads the CM11A's record at startup,** to catch on and off commands from while Home Assistant was
  down. This covers the one house code it watches, which is chosen during setup. Setting the clock must
  not clear that record or change its house code. An "off" in the record is ignored for a light that
  accepts exact levels, because the record may leave out the commands that set them.
- **Marks a level as uncertain** after a remote dims or brightens the light, or after a restart. This
  shows as an attribute on the light.
- **Asks modules that can answer.** A device marked "two-way" is sent a status request at startup and
  after a remote uses it. The first version reads on and off replies; reading levels comes later.

**How a level is set,** by the type chosen for each light:

| Type                   | Examples                                           | Setting 40%                                                           |
| ---------------------- | -------------------------------------------------- | --------------------------------------------------------------------- |
| Accepts exact levels   | LM465 and WS467 redesigned around 2007, LM14A      | One "go to this level" command (extended code). A wrong old level doesn't matter |
| Relative only          | The original LM465 and WS467                       | Dims or brightens from the tracked level. If that is uncertain, it dims fully first and then brightens to 40% |

- Dimming fully first gives a known starting point, but the lamp visibly dips. Each relative light can
  do this only when uncertain (the default), always, or never.
- "When uncertain" can't catch a command that wasn't heard at all. "Always" covers that.
- If even on or off is uncertain, it sends "off" first, because a dim sent to an original module that is
  off takes it to full brightness.
- The redesigned modules have the same model numbers as the originals. Setup offers a test: send an
  extended "on" and "off", and ask whether the lamp responded. Only the redesigned ones do.

### Turning on at a set brightness

This is for relative-only modules; the others go straight to a level. Asking for 40% on a lamp that is off could mean a flash to full brightness first, because X10 has no
"on at 40%" command. The way round it: send **on**, not a brightness command. The module then fades up
slowly, and a **dim** sent partway stops it before it reaches full.

- Each light has a setting for it: "Fades up when turned on", with how long the full fade takes. The
  integration sends "on", waits for the right share of that time, then sends one dim step.
- The dim goes out without picking the unit again, which would add a delay. If another command got in
  between, the lamp could be missed, so nothing else is sent until both are done.
- Sending a command takes time on the wiring, so there is a lowest level this can stop at. Below it,
  the integration stops the fade as early as it can and then dims the rest of the way.
- Heyu's notes time the fade on a redesigned LM465 at about two seconds. If the others are similar, low
  levels will need the extra dimming above.
- **Not every module may fade up.** For one that jumps straight to full, the setting stays off and the
  integration sends "on" and then dims. The README says that lamp will flash.
- The remembered level is an estimate after either method.

## First version

| X10 device                            | In Home Assistant                                             |
| ------------------------------------- | ------------------------------------------------------------- |
| Lamp module, dimming wall switch      | Light with brightness                                         |
| Appliance module                      | Switch                                                        |
| Motion sensor heard on the wiring     | Motion sensor, with an adjustable time before it clears       |
| Remote or keypad button               | Event that can start an automation                            |

Also:

- "All lights on" and "all units off", sent and heard.
- An action to send any standard X10 command, for unusual modules.
- Exact levels, uncertain-level handling, and on/off replies from two-way modules, as described above.
- States remembered across a restart; devices shown as unavailable when the CM11A is unplugged,
  and reconnected on their own.
- A diagnostics download, for bug reports.

Later items are in `docs/PRODUCTION-READINESS.md`.

## Testing

- **Simulated lamp modules,** covering exact-level, relative-only, fade-up, jump-to-full and two-way.
- **Missed commands:** a simulated remote whose dims reach the lamp but only partly reach the CM11A.
  Tests check that the next level set still ends up right.
- **A simulated CM11A** covers normal use and the awkward cases: bad checksums, power-cut requests,
  signals arriving mid-command, unplugging, and a CM11A that stops answering.
- **Tests run inside a real Home Assistant test setup,** against its current release.
- **GitHub Actions** on every pull request: tests, code style, type checks, licence check, and the
  Home Assistant and HACS validators.
- **Python 3.14** is needed, because Home Assistant now requires it.

## Publishing

- Home Assistant stopped taking new integrations into its core on 2026-12-01 and sends them to its
  Marketplace, built in since version 2026.11. HACS remains the other route.
- Both need a public GitHub repository. For HACS: a description, topics, README, `hacs.json`, an icon
  and complete `manifest.json`, plus passing checks and a full release for its default list.
- The icon is original, without X10's or Home Assistant's logos.
- Anyone can install it by adding the repository's address before it is listed. HACS says its own
  review takes months.
- Setup instructions include the CM11A's cable wiring and a warning not to connect RS-232 straight to
  a Raspberry Pi or ESP32, which can damage it.

## Phases

1. (Done) **Protocol and simulator,** with tests. Confirm which network addresses `serialx` opens, and read
   the Marketplace's publishing guide in full.
2. (Done) **Connection and lights:** on-screen setup, lights and switches, both ways of setting a level, queue,
   power-cut recovery, reconnecting.
3. (Done) **Receiving:** state updates from remotes, uncertain levels, the CM11A's record, two-way replies,
   button events, motion sensors, "all" commands.
4. (Done) **Ready to publish:** README, icon, diagnostics, translations file, GitHub Actions.
5. **Real hardware,** each step with the owner's OK: read the CM11A's status, then one lamp module,
   then dimming, a remote, unplugging, and a power cut. Time the fade on each kind of lamp module, and
   check that a dim stops it. Find out which modules accept exact levels, and dim one
   from a remote to see how much the CM11A hears. Also check these, which
   the protocol document leaves unclear: whether the CM11A's record includes commands it sent itself and
   exact-level commands, how it reports a heard extended command, whether it answers when its clock is
   set, and which half of a status byte holds the house code. Corrections go back into the simulator.
6. **Release 0.1** on GitHub as a test version, then submit it to the Marketplace and HACS.

Phases 1 to 4 need no hardware. Phase 5 needs a CM11A with its serial cable, an RS-232 adapter or
ESP32 with a level converter, and a lamp module.

## Risks

- **X10 may work poorly in the test house.** That affects testing, not the design. Trying a lamp module
  on the same circuit as the CM11A first, with no surge protector, separates the two.
- **Few people still use X10,** so bug reports may involve hardware nobody on the project has. The
  diagnostics download and simulator are the answer.

## Sources

- [CM11A protocol](http://www.heyu.org/docs/protocol.txt)
- [New integrations go to the Marketplace](https://developers.home-assistant.io/blog/2026/12/01/new-integrations-go-to-the-marketplace/)
- [Heyu's notes on the redesigned LM465](http://www.heyu.org/docs/New_LM465.txt) and
  [WS467](http://www.heyu.org/docs/New_WS467.txt)
- [Heyu's manual](https://github.com/HeyuX10Automation/heyu), read for facts only; no code is copied
- [HACS requirements for integrations](https://www.hacs.xyz/docs/publish/integration/)
- [Home Assistant's `x10` integration](https://www.home-assistant.io/integrations/x10)
- [`serialx`](https://pypi.org/project/serialx/)
