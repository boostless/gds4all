# AGENTS.md

Diagnostic program for Hyundai and Kia vehicles up to 2010 (Python, PySide6), driven by the decrypted definitions of GDS, the manufacturer's tool. Main target: a 2007 Hyundai Coupe GK FL2 2.0 (`HD COUPE(GK)`, 2007, `G 2.0 DOHC`) with a Tactrix OpenPort 2.0.

**Tried once on the real car (2026-12-28, recording with v0.0.6):** reading the engine ECU over K-line (`EHSC`: identification, trouble codes, readiness, live data) works. Everything else, all writing and testing included, rests on the simulator, the definitions and other people's notes. Never write or say that something works on a car until a recording shows it.

Read next:
- [docs/status.md](docs/status.md): what is done, what is open, what to do with a recording from the car
- [docs/protocols.md](docs/protocols.md): definition format, framing, pins, BCM, and how sure each fact is
- [README.md](README.md): for users

## Commands

Windows, from the repository root. `venv/` is ignored by git.

```
python -m venv venv
venv/Scripts/python -m pip install -r requirements-build.txt
venv/Scripts/python gui.py                      # run it, pick "Simulator" as adapter
venv/Scripts/python gui.py --self-test          # exit code 0 if definitions, assets and OpenPort driver load
venv/Scripts/python -m pytest -q tests          # about 40 s, test files are independent and can run in parallel
venv/Scripts/python -m PyInstaller --noconfirm packaging/gds4all.spec
venv/Scripts/python packaging/make_icon.py      # after changing the icon drawing
```

Python 3.12 or newer, gkbus needs it. The UI tests run offscreen (`tests/conftest.py`). A modal dialog in a test hangs it: patch `QMessageBox`, or `failed`/`confirm` of the page.

## Layout

| File | Job |
|---|---|
| `frames.py` | Hex strings of definitions to `Request`s, and where the PDU starts. `Framing` tells the four protocols apart |
| `data_types.py` | `Module` and everything in it, built from a definition's XML. Conversions, decoding |
| `selection.py`, `utils.py` | Upstream's file loading and text tables, used by the CLI and by `definitions.py` |
| `definitions.py` | Vehicle list, cached `Definition`s, BCM variants |
| `connection.py` | `EcuConnection`: connect, request, retry, DTCs, live data, actuation. Thread safe, one request at a time |
| `legacy_kline.py` | ISO 9141-2 and Bosch BCM on top of gkbus' J2534 adapter |
| `bcm_tests.py` | Which BCM writes are allowed, and the lock |
| `dtc_details.py` | Counter, operating hours, freeze frame and readiness of engine ECUs |
| `special_functions.py` | GDS' step by step procedures, runs the simple ones |
| `guided_tests.py` | Measuring tests with conditions and an evaluation |
| `vehicle_id.py` | VIN reading and lookup |
| `car_test.py`, `recorder.py` | The car test, its recording, replay as an adapter |
| `simulator.py` | A fake gkbus device below the framing, so tests cover the real framing code |
| `ui/engine.py` | The only thread that touches the adapter. Pages submit jobs, results come back on the UI thread |
| `ui/pages.py`, `ui/main_window.py` | One class per tab, and the window around them |
| `gds4all.py`, `scan_dtcs.py` | Command line tools from upstream |
| `decrypted_xef/`, `Lut/` | GDS data. Don't edit |

## Rules that protect the car

Keep these, and their tests, unless the user explicitly decides otherwise:

- **Connecting only opens sessions and reads** (`CONNECT_SERVICES`, `DISCONNECT_SERVICES` in `data_types.py`). Some definitions switch outputs or start routines there.
- **Scan, car detection and car test use `read_only=True` connections**, which refuse everything outside `READ_ONLY_SERVICES`.
- **BCM writes are locked** by `CONFIRMED_VARIANTS` in `bcm_tests.py`, enforced in `BcmTransport`. Add a variant only after a recording from a real car. [docs/status.md](docs/status.md) has the checklist.
- **Every actuation test is stopped** by a time limit in the engine thread, on disconnect and on exit. Tests without a usable stop request aren't offered. Only reads are repeated after a timeout.
- **Never run** immobilizer, key, coding, security access or flashing procedures.
- **Don't guess values to send.** If the definitions don't have them, leave the function out and say so. That is why the oxygen sensor and idle tests only measure.
- **VIN serial numbers don't go into recordings** (`hide_serial`). Don't commit recordings or real VINs.

## Conventions

- Work on `main`, no branches or pull requests. Push after the tests pass.
- A release is a pushed `v*` tag. `.github/workflows/release.yml` tests, builds, installs, self-tests and publishes. Only tag when the user asks.
- `hiscan-pro/` in the working directory is the user's private, third-party material. It is excluded in `.git/info/exclude`, which a fresh clone doesn't have. Never commit it.
- `data_types.py`, `utils.py` and `gds4all.py` use tabs like upstream, the other files spaces.
- Comments say why. Mark inferred protocol facts as inferred and name the source.
- User interface: English, light theme only, no translation or dark mode (the user's decision). Plain words, no hex or service ids where a user has to decide something. Look at screenshots after changing it, also at the minimum size of 1000x600.
- `origin` is the fork `boostless/gds4all`, `upstream` is `OpenGK-org/gds4all`. Don't open anything upstream without being asked.

## Traps

- `Aborted` (the Abort button) is deliberately not a `DiagnosticError`, so code that skips modules that don't answer can't swallow it. The check is dropped once a module is connected for use, and on disconnect: stop requests are always sent.
- Painting errors are only printed, tests that never draw a widget miss them. Draw new ones with `grab()`.
- `datatype` of a live value is its byte order (1 msb, 2 lsb first). Siemens ECUs send most 16 bit values lsb first.
- One GDS code can mean several files (`BCF1` is `BCF1G0` and `BCF1N0`). `load_ecu()` takes the largest, `bcm_variants()` tells BCMs apart.
- `utils` has a global named `collections`, so `from utils import *` hides the standard module.
- Two definitions can't be parsed (one malformed, one in an encoding expat doesn't know). Catch `ParseError` and `ValueError`.
- Texts can be Korean. Windows consoles with other code pages crash on printing them, set `PYTHONIOENCODING=utf8` in scripts.
- `python-can` prints warnings about `uptime` and `vxlapi` at start. They are harmless.
- gkbus is pinned to 0.6.20. `KLineOnlyChannel` overrides its private `_connect`, check that when updating.
