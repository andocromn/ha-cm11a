# X10 CM11A for Home Assistant

Controls X10 modules, and reacts to X10 remotes and motion sensors, through a **CM11A** computer
interface. It talks to the CM11A directly: no Heyu, no MQTT, no extra server, no YAML.

> [!WARNING]
> **Not yet tried on real hardware.** It has only been tested against a simulated CM11A, written from
> the published protocol. Expect surprises, and please report them.

## What it does

| X10 device                          | In Home Assistant                                                 |
| ----------------------------------- | ----------------------------------------------------------------- |
| Lamp module, dimming wall switch    | Light with brightness                                             |
| Appliance module                    | Switch                                                            |
| Motion sensor heard on the wiring   | Motion sensor                                                     |
| Remote or keypad button             | Event that can start an automation (on, off, dim, bright)         |
| A whole house code                  | Buttons for all lights on, all lights off and all units off       |

- **Hears remotes** and updates the lights and switches they control.
- **Sets the time by itself** after a power cut. A CM11A ignores everything until that is done.
- **Reconnects by itself** if the CM11A is unplugged.
- **Never changes the timers and macros stored in the CM11A.** If one runs, you get a repair notice.

## What X10 can't do

X10 is from the 1970s. No software can fix these:

- **Most modules never say what state they are in.** What Home Assistant shows is a best guess.
- **Commands get lost,** in surge protectors and UPSs, or between the two halves of a house's wiring.
- **It is slow.** A command takes about a second, and a long dim takes several.
- **Remotes talk to modules directly.** If you dim a lamp by six steps and the CM11A hears two, Home
  Assistant shows the wrong brightness until you next set one.

### How brightness stays right anyway

When you add a light, you choose its type, or let the integration test it:

- **Newer modules,** made since about 2007, accept "go to this brightness". A wrong guess doesn't
  matter: the next brightness you set is exact.
- **Older modules** only understand "dimmer" and "brighter". When a remote has changed the light, the
  integration dims it fully before going to the brightness you asked for. You see a dip. For each light
  you can choose to do that always, only when uncertain, or never.

The light's `brightness_certain` attribute says whether the shown brightness can be trusted.

Older modules that fade up when turned on can be stopped partway, so asking for 40% doesn't flash to
full first. Low levels may still overshoot a little.

## What you need

- Home Assistant 2026.10 or later.
- A CM11A with its serial cable. The European CM11 and CM12 are said to use the same protocol,
  but haven't been tried.
- A way to connect it:
  - **A USB to RS-232 adapter** on the Home Assistant machine. If that is a virtual machine, pass the
    adapter through to it.
  - **An ESP32 running ESPHome's serial proxy,** with an RS-232 level converter. The CM11A can then sit
    at whichever outlet works best.
  - **A serial port on another computer,** shared over the network: `socket://host:port` or
    `rfc2217://host:port`. These have no password, so only use them on a network you trust.

> [!CAUTION]
> Don't connect the CM11A straight to the pins of a Raspberry Pi or ESP32. RS-232 uses higher voltages
> and can damage them. Use a level converter.

If the cable is lost, one can be made:

| Signal, seen from the computer | 9-pin serial plug | CM11A's phone-style jack (RJ11) |
| ------------------------------ | ----------------- | ------------------------------- |
| Receive                        | 2                 | 1                               |
| Transmit                       | 3                 | 3                               |
| Ground                         | 5                 | 4                               |
| Ring                           | 9                 | 2                               |

The integration doesn't use the ring wire.

## Install

<!-- ha-marketplace:exclude-start -->
1. In the Marketplace or HACS, add `https://github.com/andocromn/ha-cm11a` as a custom repository, of
   type Integration.
2. Install **X10 CM11A** and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

Then:

1. Go to **Settings > Devices & services > Add integration** and choose **X10 CM11A**.
2. Pick the port and the house code most of your devices use. Checking for the CM11A sends nothing over
   your wiring.
3. On the integration's page, add your lights, switches, motion sensors and remote buttons.

If the CM11A was watching another house code, its clock is set and its record of the other code is lost.

## Sending any command

The action **Send X10 command** (`cm11a.send_command`) covers modules the integration doesn't know:

```yaml
action: cm11a.send_command
data:
  house_code: A
  unit_codes: [3, 4]
  command: dim
  amount: 30
```

## If it doesn't work

1. **Try a lamp module on the same circuit as the CM11A,** with no surge protector or UPS on either.
   If that works, the signal is getting lost on the way to the others.
2. **Setup says no CM11A answered:** check the cable and that the CM11A is plugged into a live outlet.
3. **A light stops at the wrong brightness:** check its type and fade time under **Change light**.
4. **Report it** with the diagnostics file, from the menu on the integration's page.

## Development

See [CLAUDE.md](CLAUDE.md) for how the project works and [docs/plans](docs/plans) for the design. Tests
need Python 3.14.2 or later:

```bash
pip install -r requirements_test.txt
pytest
```

This is an independent project, not affiliated with X10 or Home Assistant.

## Licence

[MIT](LICENSE)
