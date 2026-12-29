# Status

Last updated 2026-12-28, after the first recording from the car. Update this file when something here changes.

## Done

- Trouble codes with operating hours, counter, freeze frame and readiness for engine ECUs
- Live data, actuation tests, simple special functions, identification
- KWP2000 over CAN and K-line, ISO 9141-2, Bosch BCM (reading)
- OpenPort 2.0 without an installed driver, other gkbus adapters, simulator
- Car detection by VIN, vehicle scan with report, guided tests
- Car test with recording and replay
- BCM output tests, built and locked
- Progress strip with step, time and Abort for scan, car test, detection and connecting
- Windows installer and portable zip from a tag, with checksums

## First recording from the car

2026-12-28, v0.0.6, ignition on, engine off, other pins included. Whether an adapter lead was connected isn't known.

| Module | Result |
|---|---|
| Engine `EHSC`, K-line | Works: identification, 0 trouble codes, readiness, 38 live values at 3.8 reads per second |
| Immobilizer `IMMA` | Connects, it is the engine ECU |
| `ES1G`, transmission | No answer, as expected: engine on K-line, manual gearbox |
| BCM `BCF1`, `BCM0`, `CS02` | No answer. See [protocols.md](protocols.md), stays locked |
| ABS, airbag, headlight levelling | No answer. Says nothing without an adapter lead for pins 8 and 12 |

Fixed because of it, after v0.0.6: byte order of 16 bit values, K-line sessions are always ended, a pause after grounding pin 15, a clear message when another module answers instead of the BCM.

Next from the car: a recording with the fixed version and the engine running and warm, to check rpm, air flow, fuel trims and oxygen sensors.

### What to do with a recording

1. Treat it as data from the user's car. Don't commit it. To keep something as a test, reduce it to a few exchanges and check that no VIN is in it.
2. Look at the steps and the errors:

   ```
   venv/Scripts/python -c "import json,sys; [print(e['name'], '|', e['result']) for e in map(json.loads, open(sys.argv[1], encoding='utf8')) if e['kind'] == 'step']" car_test.jsonl
   ```

   Lines with `"kind": "log"` have what the adapter driver said, `"kind": "traffic"` every PDU per module.
3. Play it back: Car test → Open a recording…, then connect. It behaves like the car did.
4. Check the live values for plausibility: coolant, battery voltage, rpm 0 with the engine off. Wrong ones point to a wrong offset or variant.
5. Write what is now confirmed into [protocols.md](protocols.md), and correct "not confirmed on a car" in the README, `legacy_kline.py` and `AGENTS.md` where it no longer holds.

v0.0.5 shows the freeze frame values of `EHSC` as live data and uses the frozen engine speed in the guided tests. Fixed on `main` after it. A recording made with it is still fine, the traffic is the same.

If nothing answered, look in this order: adapter found, battery voltage, `log` lines of the fast init, L-line (does the second attempt behave differently), then timing.

### Unlocking the BCM tests

Only if all of this holds in a recording from a car:

- the BCM answers, and the step says `variant byte 55 (BCF1N0)` or `AA (BCF1G0)`
- the frames have the shape in [protocols.md](protocols.md), including the echo of the address in the answers to `50`
- the live values fit the car (battery voltage, doors, key position)

Then add the system id to `CONFIRMED_VARIANTS`, change `test_nothing_is_confirmed_yet` and the README, and have the user start with something harmless, such as the turn signal lamp. The recording can't show that writing works as inferred. Ask the user before unlocking.

## Ideas, not started

In the order they were proposed to the user:

1. Stored airbag codes. Hi-Scan sends two requests to the airbag module, `18 00 FF 00` for current and `18 01 FF 00` for stored codes. The definition has only one.
2. Live data: saved sets of values, a viewer for recorded CSV files, faster K-line.
3. K-line pin selection for adapters that can switch pins, such as the Scanmatik SM2-PRO.
4. `SIEMENS_DUPLEX` for the engines of the older Coupe RC.
5. An update notice in the program.
6. Code signing against the SmartScreen warning. SignPath is free for open source, but the repository has no license, and upstream's authors would have to agree to one. The bundled gkbus and its driver are GPL-3.0.
7. The release workflow warns that `actions/checkout@v4` and `setup-python@v5` use Node.js 20.

Decided against: translation, dark mode, key programming, coding, ECU flashing (GKFlasher does that).

## Sources

- [gkbus](https://github.com/Dante383/gkbus), [GKFlasher](https://github.com/Dante383/GKFlasher): transport library, SIMK43 engine ECUs. GKFlasher has nothing about the BCM
- [cascade-rs](https://github.com/Dante383/cascade-rs) `protocol/`: ABS, airbag, TCS and engine of the 2003 Tiburon
- [cascade-refreshed](https://github.com/Dante383/cascade-refreshed) `docs/cars`: protocol, line and first frames per car and module, from the 2014 emulator. The rest is superseded by cascade-rs. Don't download its ROMs
- [openport-j2534](https://github.com/bisak/openport-j2534) `docs/`: what the OpenPort can and can't do
- [OpenGK wiki](https://opengk.org/index.php?title=Main_Page): pins, L-line, BCM hardware
- `hiscan-pro/`, only on the user's computer: Hi-Scan Pro manual, wiring diagram, firmware. Its programs were never run
