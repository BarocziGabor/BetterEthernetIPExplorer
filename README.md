# BetterEthernetIPExplorer

> This is a remake of the EthernetIP Explorer, running in the browser.
> Created with Claude Code. **Use at your own risk.**

A local web app (Python + FastAPI, plain HTML/JS UI) to browse any EtherNet/IP (CIP) device: Device > Class > Instance >
Attribute, raw bytes and decoded members, a log pane. You can define your own decoders for attributes (table editor,
JSON, or Python plugins), remember names and decoder assignments per device, connect to several devices at once and,
if you enable it, write values back.

**Writing can move a robot or machine.** Writes are off until you tick *Allow writes*. Test with a simulator or the included
mock server first.

## Features
- ListIdentity discovery from every local network adapter; manual connect by IP
- Browse classes (Message Router object list or probing), instances, attributes, Get_Attributes_All
- Decoders: JSON table editor with BIT/BOOL/INT/REAL/strings, enums, scale, offsets, nested structs; Python plugin decoders
- Live test panel (device values or sample bytes) with a bit grid
- Names, decoder assignments and scan ranges remembered per device (`data/profile.json`)
- Writes: edit decoded values, tick boxes or raw bytes; read-back verification; optional instant write
- Several devices at once

## Install and run
Python 3.10+ (developed on 3.13).

```
python -m venv venv
venv\Scripts\activate            # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
python run_explorer.py            # opens http://127.0.0.1:8765/
```
Options: `--port`, `--bind`, `--decoders DIR`, `--profile FILE`, `--no-browser`.

No device at hand? Start the mock robot (two assemblies, 102 read-only and 152 writable) in a second terminal and connect to `127.0.0.1`:
```
python mock_server/mock_fanuc.py --run
```
A ROBOGUIDE virtual controller with the EtherNet/IP option also worked for the author (connect to the PC's own address).

## Windows exe (no Python needed)
```
pip install -r requirements.txt -r requirements-build.txt
python build_exe.py               # -> dist/EthernetIPExplorer.exe (about 16 MB, one file)
```
The exe takes the same options as `run_explorer.py` (`EthernetIPExplorer.exe --port 8800 --no-browser --profile my.json`,
`--help` lists them). It is a console program so you can see the log. Your own `decoders/` folder and `data/profile.json`
are created next to the exe (the example decoders are copied in on the first run); `--decoders` and `--profile` change that.
Windows may ask once to allow network access, and unsigned exes can trigger SmartScreen or antivirus warnings.

## Notes
- `data/profile.json` is created on first use and is git-ignored: it holds your device IPs and names.
- `decoders/fanuc_*.json` are examples for a FANUC R-30iA assembly pair (102 / 152); edit or delete them.
- Built on [cpppo](https://github.com/pjkundert/cpppo) for CIP explicit messaging and [FastAPI](https://fastapi.tiangolo.com/).
- Licensed under the [MIT License](LICENSE).

## Layers (build from the bottom)
| Module | Role |
|---|---|
| `eipx/client.py` | `CipClient`: cpppo `proxy_simple` wrapped to return raw bytes + CIP status, locked, logged |
| `eipx/discovery.py` | UDP ListIdentity broadcast from every adapter (raw sockets, tolerant parser) |
| `eipx/browser.py` | class / instance / attribute scans |
| `eipx/decoding/` | `Decoder` contract, JSON `DeclarativeDecoder`, `Registry` (JSON + Python plugins), generic views |
| `eipx/service.py` | `ExplorerService`: what the UI calls; no HTTP inside |
| `eipx/api.py`, `web/` | FastAPI endpoints and the static UI |

## Safe mode (fragile devices)
Tick **Safe mode** in the toolbar (or start with `--safe`) for devices that crash on unusual requests. A ROBOGUIDE virtual
controller did: reading class 4, instance 0, attribute 1 (the Assembly class attributes) made it fault with a system error.
In safe mode the explorer sends **no existence probes at all**: the tree shows exactly the classes, instances and attributes you
typed in the scan ranges (at most 32 each, e.g. classes `1,2,4`, instances `100-102,150-152`, attributes `3`; attributes show
"not read yet"), and the device is only asked when you select an attribute. It also never reads instance 0 or sends
Get_Attributes_All, and sends one request at a time. (ROBOGUIDE also hung on a read of an assembly instance that does not exist,
which a real robot answers with "path unknown".) Normal mode is faster and fine for real robots.

## Browsing notes
- Scan ranges are per device, applied immediately (no reconnect: the loaded part of the tree is re-scanned and keeps what
  you had open) and remembered in `data/profile.json`; new devices start with the ranges you used last.
- Classes come from the Message Router object list (class 2, instance 1, attribute 1). If the device has none, the
  `classes` range is probed. `+ Class` adds one by hand. Instance and attribute ranges are the toolbar fields.
- Instance 0 = class attributes.  `All attributes` appears when Get_Attributes_All works.

## Custom decoders
Put files in `decoders/` (or edit JSON in the app: **Decoders...**). Specific matches beat wildcards, and the
generic views (UINT[], UDINT[], REAL[], raw) are always in the dropdown. See `decoders/fanuc_handshake.json`
(JSON) and `decoders/example_plugin.py` (Python plugin: `DECODERS = [Decoder subclass instances]`).

## Writing
1. Tick **Allow writes** (per device; resets on connect/disconnect; enforced on the server too).
2. Select an attribute and edit it in either place, they stay in sync:
   - **DecodedMembers**: change a value (units, scale and enum labels are handled) or tick a **BOOL/BIT** box, or
   - **RawData**: change a byte cell (0-255) or the hex line.
   Changed bytes/fields turn yellow; **Discard edits** resets.
3. Press the single **Write** button. The attribute is read back and the result is shown next to the button.
4. **⚡ instant write** (off by default, off again after a reload) sends every edit to the device at once. For decoded fields it
   re-reads the attribute first and changes only that field. The robot acts on what you write: use it carefully.
Devices refuse writes to read-only attributes (e.g. an input assembly: `Attribute_not_settable`) and wrong sizes (`Not_enough_data`).

## Discovery
Broadcast ListIdentity is sent from every local adapter (a plain broadcast leaves only one). Unreadable replies are skipped.

## Decoder editor
**Decoders...** = table editor (name, type, count, offset, scale, unit, enum `0=idle, 1=busy`, bits `0=run, 3=fault`, skip bytes)
and a JSON view for nested structs. Python plugins are edited as files.
- **BIT** type: one bit instead of a byte. Consecutive BIT fields pack 8 per byte (in_1..in_8 = byte 0, in_9..in_16 = byte 1);
  any byte-sized field after them starts at the next whole byte. Decoder setting "bit order": bit 0 first (default) or bit 7 first.
- **offset** (optional, any field): a byte number (`4`) or `byte.bit` (`2.3`) to read from instead of "right after the previous
  field"; following fields continue from there.
- Rows: paste tab-separated rows from Excel into any cell, **Copy table**, Tab in the last cell adds a row. The **bottom row** of
  the table generates many fields at once: fill it like a field, set "x how many" and pick *add counter* (`in_1`, `in_2`, ...) or
  *copy the name*. **BOOL -> BIT** converts every BOOL row (a BOOL is a whole byte).
- **Test** (separate from assigning): decodes live values of an attribute (Read now / auto-refresh) or typed sample bytes, using the
  table as it is right now (unsaved), refreshing as you edit. The bit grid shows every byte as bits (hover = which field owns the
  bit); in sample mode you can click bits. **Assign decoder to this attribute** saves the file and assigns it.

## Several devices at once
Connect as many devices as you like (type an IP or pick from Discover): each becomes a root in the tree with its own
session. **Allow writes** and **Disconnect** act on the device you selected last; devices with writes enabled are red in the tree.
Log lines are prefixed with the device IP.

## Names and decoder assignments (remembered)
Right-click a tree node (or F2 to rename):
- **Rename...** device, class, instance or attribute (empty = default name again).
- **Assign decoder...** on an **attribute** only (an instance has no data of its own, its attributes differ in layout):
  that decoder is then used automatically for that attribute. One decoder can be assigned to many attributes.
  The Properties pane also has **Assign** for the decoder you are viewing.
- Create/edit the decoders themselves under **Decoders...**; assignment only picks one by name.

Saved per device IP in `data/profile.json` (`--profile FILE` to change). Safe when things change: names and assignments for
instances that no longer exist are kept but do nothing (a warning is logged only if the instance was inside the scanned range
and the device did not list it); an assignment to a deleted decoder falls back to the automatic one with a warning;
a damaged profile file is renamed `profile.bad` and the app starts empty. **Profile...** lists everything saved for a device
and lets you remove entries.
