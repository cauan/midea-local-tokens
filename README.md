# midea-local-tokens

Fetch the per-device **LAN `token` + `key`** for Midea V3 devices (air conditioners, etc.)
so you can control them **locally** — e.g. with Home Assistant's
[`midea_ac_lan`](https://github.com/wuwentao/midea_ac_lan) — with no cloud in the
control path.

It works around the `3004 "value is illegal"` error that the MSmartHome
("SmartHome") cloud returns for `getToken`: the official app sends an
**`applianceCodes`** field that [`midea-local`](https://github.com/midea-lan/midea-local)
omits. The script adds it (the one-line fix) at runtime, so it works today.

> 📖 **How that missing field was found** — the full reverse-engineering story
> (Android emulator, a packed app, Frida, and a UDP relay) is in
> **[WRITEUP.md](WRITEUP.md)**.

## Install

```bash
pip install -r requirements.txt   # midea-local + aiohttp
```

## Usage

Run it on a machine on the **same LAN** as your devices (it discovers them by
UDP broadcast; only login + getToken touch the cloud):

```bash
python midea_get_tokens.py --account you@example.com --password 'your-password'
```

It prints the `token` + `key` for each device. Enter them in Home Assistant →
**Settings → Devices & Services → Midea AC LAN → Add manually** (or use them
with any `midea-local`-based tool).

| option | meaning |
|---|---|
| `--json` | machine-readable output |
| `--server SmartHome` | which cloud (default; also `MeijuAC`, `NetHomePlus`, …) |
| `--ip 192.168.1.50` | query one device instead of broadcasting |

## The fix

One line in [`midea-local`](https://github.com/midea-lan/midea-local)'s
`cloud.py` → `get_cloud_keys()`:

```diff
-            data.update({"udpid": udp_id})
+            data.update({"udpid": udp_id, "applianceCodes": str(appliance_id)})
```

Without `applianceCodes` the cloud returns `3004 "value is illegal."`; with it,
it returns a valid `token`/`key`. Upstream PR: _TBD_.

## What's in this repo

| File | What it is |
|---|---|
| [`midea_get_tokens.py`](midea_get_tokens.py) | The standalone token fetcher. |
| [`WRITEUP.md`](WRITEUP.md) | The full story — how the missing field was reverse-engineered. |
| [`frida/relay_capture.js`](frida/relay_capture.js) | The Frida script used to *discover* the fix; kept as a reference (not needed to use the tool). |

## Scope & ethics

Everything here was done on my own devices and my own Midea account, purely for
**local interoperability** with Home Assistant. No credentials, tokens, or
account details are included in this repo. Don't use any of it against devices
or accounts that aren't yours.

## License

[MIT](LICENSE)
