# gds4all

Diagnostic tool for 2010 and prior Hyundai and Kia vehicles, driven by the definitions of the manufacturer's GDS tool.

It shows what GDS knows about a vehicle's modules (connection payloads, DTCs, live data, actuation tests, additional functions) and uses it to talk to them over CAN and K-line.

This project is supported by [OpenGK.org](https://opengk.org)

![Live data, here from the built-in simulator](docs/live_data.png)

## Installation

**Windows:** download the installer from the [releases](https://github.com/boostless/gds4all/releases), or the portable zip. The program isn't signed, so Windows SmartScreen warns about it. To avoid that with the portable version, unblock the zip before extracting it: right click, Properties, tick Unblock. Do that only with a file from the releases page here, `SHA256SUMS.txt` there tells whether it is the original: `Get-FileHash gds4all-*-portable.zip`.

**From source**, with Python 3.12 or newer:

```
git clone https://github.com/boostless/gds4all.git
cd gds4all
python -m pip install -r requirements.txt
python gui.py
```

## Adapters

The **Tactrix OpenPort 2.0** does both CAN and K-line. Its driver is included, on Windows there is nothing else to install. Take the microSD card out of the cable, and close other programs that use it. On Linux it needs a udev rule, see [gkbus](https://github.com/Dante383/gkbus#j2534).

Everything else [gkbus](https://github.com/Dante383/gkbus) supports shows up in the adapter list too. "Simulator" needs no car, its values are made up.

## Using it

1. Press "Detect car", which reads the VIN from the engine ECU, or "Enter VIN" if the ECU doesn't have one. Or select make, model, year and engine yourself. Then select a system. A system often lists several ECUs, as GDS doesn't know which one a car has. Selecting the system tries them in turn.
2. Switch the ignition on and press Connect.

| Tab | |
|---|---|
| Overview | Protocol, addresses and wiring of the module, identification |
| Trouble codes | Read, clear, export. For engines also how often and how many engine hours ago, the freeze frame and the emission monitors. Lists every code the module can report |
| Live data | All values with min/max, plots of up to four, recording to CSV |
| Guided tests | Ignition (burn time per cylinder), oxygen sensors and idle, with an evaluation. They only measure |
| Actuation tests | Switch outputs, with a time limit |
| Special functions | Procedures such as resetting adaptive values. All are shown, the simple ones can be run |
| Vehicle scan | Identification and trouble codes of every module, with an HTML report |
| Car test | Read everything there is and record it to a file, which can be played back later without the car |
| Traffic | Everything sent and received, and raw requests |

### First time on a car

So far it has read one real car, the engine ECU of a 2007 Coupe 2.0 over K-line (identification, trouble codes, live data). Nothing else has been confirmed, so start with the **Car test**: ignition on, engine off, press "Start car test…" and choose where to save. It only reads and takes a few minutes. It is normal that some ECUs don't answer, as GDS lists several candidates per system and a car has one of them. "Include other K-line pins" is for an adapter lead, see Limits.

If something doesn't work, the saved `.jsonl` file shows why. The serial number of the VIN is blanked out in it.

Actuation tests are refused while the vehicle moves, or when the engine runs and the test needs it off, as far as the module reports speed and rpm. This is no replacement for looking at the car.

### Limits

- About 80% of the definitions use a supported protocol: KWP2000 over CAN or K-line, ISO 9141-2 with 5-baud init, and the Bosch BCM. The last two need a J2534 adapter like the OpenPort 2.0 and haven't been confirmed on a car. They build on what [Dante383](https://github.com/Dante383/cascade-rs) found in the Hi-Scan Pro firmware.
- The output tests of the Bosch BCM are built in but locked, as they write to its memory. They only open for a variant that a recording from a car has confirmed (`CONFIRMED_VARIANTS` in `bcm_tests.py`), and none has been yet. While connected, pin 15 is grounded, which switches the K-line of the Coupe GK to the BCM.
- Connecting only opens sessions and reads. Definitions that switch outputs or start routines at that point are connected to without that.
- The OpenPort 2.0 only does K-line on OBD pins 7 and 15. Modules on other pins, like ABS (8) and airbag (12) of the Coupe GK, need an adapter lead. One that joins pins 7, 8 and 12 of the car to pin 7 of the cable reaches them all, as they have different addresses. Leave pin 15 out of it: on the GK, grounding it [switches the K-line over to the BCM](https://opengk.org/index.php?title=L-line).
- The ignition test only works with ECU software versions GDS lists. GDS' own oxygen sensor and idle tests also command the engine, but the values for that aren't in the definitions, so the ones here watch the idling engine instead.
- Of the older Coupes, the GK (2002-2009) uses supported protocols nearly throughout. Most engine ECUs of the RC (1997-2001) and everything in the S-Coupe don't.
- Immobilizer, key and coding procedures are never run.

### Command line

- `python gds4all.py` prints everything in a definition
- `python scan_dtcs.py` reads and clears DTCs. `--interface` selects the adapter (default `j2534:openport`, or e.g. `can0`)
- `-i` `--interactive-select` prefills the selections with indices, `-k` `--kia` uses Kia vehicles

## Development

[AGENTS.md](AGENTS.md) describes the code and its rules, [docs/protocols.md](docs/protocols.md) the definition format and protocols, [docs/status.md](docs/status.md) what is open.

`python -m pip install -r requirements-build.txt`, then `python -m pytest tests`. The tests run the whole program against the simulator.

Pushing a tag like `v0.0.1` builds the Windows installer and portable zip and publishes them as a release.
