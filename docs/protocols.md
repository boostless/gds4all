# Protocols and definition format

How sure a fact is:

- **data**: checked by script across the definitions
- **source**: documented by someone else, linked
- **inferred**: our reading of the data, plausible but unconfirmed

- **car**: seen in a recording from the user's 2007 Coupe 2.0, 2026-12-28

## Definitions

`decrypted_xef/vehiclesdata_HME.xml` (Hyundai) and `_KME.xml` (Kia): model → year → engine → system → ECU codes. They also carry the VIN patterns `vehicle_id.py` uses. A code leads to `<code>.xml` or `<code>[DGN]0.xml`. The meaning of many attribute values is in `keyvalue.xml`, `keyvalueUnit.xml` and `add-ENG.xml`, names are in `dtc-ENG.xml`.

2,907 definitions load, 2,316 of them use a supported protocol (data).

### Positions

GDS counts bytes from 1 in the whole frame, header included, two bytes for a CAN id. Offset into the PDU (service id = 0):

- live data: `startpos + realpos - 2 - header`
- DTCs, identification, special functions: `startpos - 1 - header`

`header` is 2 for CAN and BCM, 3 for ISO 9141-2, and 3 or 4 for KWP2000 depending on whether the response pattern has a separate length byte (`response_header_size`). The result matches the table [GKFlasher](https://github.com/Dante383/GKFlasher) uses for SIMK43 ECUs, which is a test.

### Byte order

`datatype` of a `currentdatanode`: 1 is msb first, 2 lsb first (data: `keyvalue.xml` says so; car: on `EHSC` only lsb first gives sensible values, such as 1333 rpm target idle and 420 mV from the oxygen sensors). Both occur in one definition. Up to v0.0.6 everything was read msb first, so most 16 bit values of Siemens ECUs were wrong.

Special functions have no such attribute. The memory read of the ignition test is read msb first, unconfirmed. As the CPU stores lsb first, that may be wrong.

### Conversions (`convrule`)

| `convtype` | Meaning |
|---|---|
| 1 | `A * x + B`, unsigned |
| 2 | `A * x + B`, signed |
| 3 | Lookup in `Lut/<A>.lut`. `D` is the mask, `B` the width in bits, `C` the size in bytes. `B` = 9: index of the one bit that is set (inferred) |
| 5, 10, 11 | `(A*x+B) % C`, `(A+x)/B`, `A/x+B` |
| others | Not known, shown as hex |

`floatrange`: 1 integer, 2 one decimal, 3 two, 7 three.

## Transport

| Framing | Example | Notes |
|---|---|---|
| CAN | `07E0 02 2101` | 500 kbit/s, ISO-TP by the adapter, pins 6 and 14 |
| KWP2000 K-line | `82 11 F1 21 01 A6` | Fast init, 10400 baud. Some modules only take `80 28 F1 02 21 01 ..` with a length byte |
| ISO 9141-2 | `68 6A F1 B1 0E 82` | 5-baud init at `initaddress`. Answers `48 6B <address> ..`. No length, a frame ends with a gap. Up to three DTCs per frame, more frames follow |
| Bosch BCM | `04 EA 50 FF 2B 68` | No init. Length, `EA`, PDU, checksum. Answers start with `<length> EB` |

ISO 9141-2 and the ABS, airbag and TCS details agree with [Dante383's notes](https://github.com/Dante383/cascade-rs/tree/main/protocol) from the Hi-Scan Pro firmware (source, derived in an emulator).

DTC status of KWP2000 services 0x13/0x18: bits 5-6 are not detected / stored / pending / present, bit 7 is the warning lamp. This isn't the UDS layout that `decode_dtc_status` has (data: masks and texts of GDS' "DTC Information", and source, same notes).

### More about trouble codes (`dtc_details.py`)

| Request | Answer |
|---|---|
| `17 <code>` | `57 01 <code> <status>`, then at PDU offset 10 a counter, at 12, 14 and 16 the operating time (16 bit, steps of 6 minutes) when the code appeared, when codes were erased, and now |
| `12 00 00` | Freeze frame. `EHSC` has the layout, `ES1G` doesn't. Which code it belongs to isn't known |
| `01 01` | `41 01 A B C D`, readiness as in SAE J1979 |

GDS has the layout of `17` for later ECUs on CAN, Hi-Scan the same one for K-line Siemens ECUs (data and source). `01 01` is only from the Hi-Scan notes; that it works on `ES1G` too is inferred.

GDS lists the values of `12 00 00` among the live data. They are from when a code was stored, so `Module.freeze_frame` keeps them apart.

### OpenPort 2.0

- gkbus ships the [openport-j2534](https://github.com/bisak/openport-j2534) driver, nothing has to be installed on Windows.
- K-line data only on pins 7 and 15, no pin switching. Other pins need an adapter lead (source).
- It may pulse the L-line (pin 15) during initialization. The driver's author hasn't measured it. On the GK that pin switches a relay, so ISO 9141-2 and BCM connect with `K_LINE_ONLY`, and KWP2000 uses it on the second of three attempts.

## OBD pins of the Coupe GK, 2005-2008

| Pin | Use |
|---|---|
| 6, 14 | CAN |
| 7 | K-line: engine, transmission, immobilizer, BCM, probably headlight levelling |
| 8 | K-line: ABS/ESP |
| 12 | K-line: airbag |
| 15 | [Relay in the BCM](https://opengk.org/index.php?title=L-line): grounded sends the K-line to the BCM, open to the ECU |

8 and 12 are from a wiring diagram in the Hi-Scan kit and from the [OpenGK wiki](https://opengk.org/index.php?title=Data_link_connector_(OBD2)). The mapping from GDS' `k_linech` to pins (`KLINE_CHANNEL_PINS`) was found by comparing the systems on each channel with Hyundai's pin table: channels 4 to 10 are pins 7 to 13. Channel 0, used by the headlight levelling, is left open: the table suggests pin 1, the cascade notes say Hi-Scan uses the engine line, pin 7.

## ECUs of the 2007 Coupe 2.0

| System | Candidates |
|---|---|
| Engine, EOBD | **`EHSC` (K-line 0x11) on the user's car**, no answer on CAN (car). GDS also lists `ES1G` (CAN 7E0/7E8) |
| ABS/ESP | `ABSK` (KWP2000, 0x28) or `ABS9` (ISO 9141-2, init 0x30) |
| Airbag | `BAGI` (KWP2000, 0x58) or `BAG5` (ISO 9141-2, init 0x36). Probably `BAGI` |
| BCM | `BCF1` or `BCM0` |

The emulator author's [notes](https://github.com/Dante383/cascade-refreshed/blob/HEAD/docs/cars) list what the Hi-Scan firmware does per car (source, not from a car): the four-cylinder Tiburon uses K-line for 2003-2006 and **CAN from 2007**, the airbag from 2007 only `80 58 F1 01 81`, ABS first `28` and then a 5-baud init at `30`, the BCM `05 EA 52 23 45 00 A9` on the engine line at 10400 baud. A car built around the change may still have the older ECU, and GDS lists both for 2007.

GK from 2002 to 2006: the same families, engine always on K-line. RC (1997-2001) engines mostly use `SIEMENS_DUPLEX`, which isn't supported, nor is anything in the S-Coupe (data).

VIN: `1A 90`, as GKFlasher reads it. Engine software version: `1A 8D`.

What the engine ECU of the user's car says (car): `81` → `C1 EF 8F`, VIN blank (`FF`), `1A 8E` `G7FCMP6A----` (calibration), `1A 8D` `KR77025160--` (program), `1A 8C` `KR77025241--`. `18 00 FF 00` → `58 00`. The immobilizer `IMMA` is the same ECU, address 0x11. GKFlasher identifies it as SIMK43 2.0 4 Mbit. The program id is the one found in ca663056 files, at `0x2005C` of a full image. The software version isn't in GDS' ignition test table, so that test is refused.

An ECU whose session wasn't ended with `82` ignores the next fast init, but still answers requests (car).

## Ignition test

Step 1 of special function 53000 lists software versions, the steps from 4 on hold memory addresses. GDS doesn't say which belongs to which. They match by position (inferred): in all 86 definitions both lists have the same length, and of 103 versions only 5 lead to different addresses in different places. A version listed twice with different addresses in one definition is refused.

## Bosch BCM

Not reached yet (car): `05 EA 52 23 45 00 A9` got no answer, with pin 15 grounded and without. Right after an open engine session the answer was `03 7F EA 11 7D`. Read as KWP2000 without addresses that is "service EA not supported", so the engine ECU was on the line (inferred). The attempt with pin 15 grounded failed after 0.1 s instead of the 1 s timeout, so something answered there too: grounding it through the OpenPort probably did not take the ECU off the line (inferred).

PDU commands: `50 <address>` reads a byte, `51 <address> <value>` writes one, `52 23 45 00` starts, `60 01` ends.

**Variant byte:** GDS reads `0843` (`0834` in the oldest definitions) and expects `AA` for `BCF1G0` and `55` for `BCF1N0`. The [wiki](https://opengk.org/index.php?title=Body_Control_Module) describes an EEPROM flag at `0x34`: `55` on 2.0 cars with SMARTRA, `AA` on the V6. That both are the same thing is inferred, so a 2.0 should report `55`.

**Output tests** (inferred): three bytes per group of signals. For the left turn signal lamp:

| Address | Meaning | On | Off |
|---|---|---|---|
| `FF00` | State | read | read |
| `FF02` | Which bits to force | `51 FF02 10` | `51 FF02 00` |
| `FF01` | Values to force | `51 FF01 10` | |

30 of 32 tests in `BCF1G0` and 26 of 28 in `BCF1N0` have exactly this shape. The crash signal and room lamp don't and are left out, the starter inhibit relay is left out by name. `BCM0D0/G0/N0` have irregular values that look like placeholders and no variant byte to check, so they stay locked.
