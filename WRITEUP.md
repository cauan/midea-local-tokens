# One missing field: how I got my Midea ACs working locally in Home Assistant

*A debugging journey from a useless `3004 "value is illegal"` error to a one-line fix upstreamed to `midea-local` — by way of an Android emulator, a packed app, Frida, and a UDP relay.*

---

## TL;DR

My Midea air conditioners refused to work with Home Assistant's local `midea_ac_lan` integration. Every attempt to fetch the per-device LAN `token`/`key` from Midea's cloud returned `{"code":"3004","msg":"value is illegal."}`. After ruling out credentials and the `udpid`, I extracted the real request the official Android app sends and found the difference: the app includes one extra field, **`applianceCodes`**, that the library omits. Adding it makes the cloud return the tokens. All four ACs now run fully local, no cloud. The fix is a single line.

The interesting part isn't the fix — it's how you *see* a request that an app only makes when it thinks it's on the same Wi‑Fi as the device.

---

## The setup

- 4× Midea ACs (type `0xAC`, protocol V3), on my LAN.
- Home Assistant on a Raspberry Pi, with the community `midea_ac_lan` integration (which uses the `midea-local` Python library).
- A Midea **MSmartHome** account that owns the devices.

`midea_ac_lan` controls V3 devices **locally**, but to do so it needs a `token` + `key` per device. Those come from the Midea cloud via `GET`/`POST /v1/iot/secure/getToken`. That call is the only cloud dependency — once you have the token, control is 100% on the LAN.

## The wall

```
login()           -> OK
list_appliances() -> OK, all 4 devices listed
get_cloud_keys()  -> {"code":"3004","msg":"value is illegal."}
```

Login works. Listing works. Token fetch fails with a maddeningly generic "value is illegal." No indication of *which* value.

Things I tried and ruled out, testing the library's cloud client directly against the real API:

- **Credentials** — login returns a valid session (access token, uid). Using the *wrong* token gives a different error (`40002 "user token not exist"`), so the auth is fine; `3004` comes from the getToken business logic itself.
- **The `udpid`** — `midea-local` derives the udpid from the device id and tries multiple methods. I brute-forced ~40 derivations (different byte orders, lengths, SHA/MD5, hashing the serial, the MAC, …). **Every single one returned the identical `3004`.** If the udpid were merely *wrong*, you'd expect an empty token list, not a rejection. Identical rejection across all inputs means the problem isn't the udpid value — it's the request *shape*.
- **The signature / headers** — the library signs getToken exactly like the login call, which succeeds. Not it.

So the request body itself was being rejected, and the only thing that knew the correct body was the official app. I needed to see what the app actually sends.

## Watching the app

The catch: the app only calls getToken when it's establishing a **local** connection to a device — i.e., when it believes it's on the same network as the AC. On a desktop or emulator that's not true, so it never makes the call. I needed the app running somewhere I could both instrument it *and* let it reach the ACs.

I used a rooted Android emulator on my Mac and installed the MSmartHome app (`com.midea.ai.overseas`). Pulling the APK without a Google account was easiest with [`apkeep`](https://github.com/EFForg/apkeep):

```bash
brew install apkeep
apkeep -a com.midea.ai.overseas .
```

Then three problems showed up, each more interesting than the last.

### Problem 1: the app is hardened

The app is packed with **360 Jiagu** and ships anti-debugging. Static decompilation (jadx) yields a handful of loader stubs — the real code is decrypted at runtime. And the moment Frida attaches, the app detects it and restarts.

Renaming `frida-server` and moving it off the default port didn't help — Jiagu also scans process memory for Frida's telltale strings and thread names. The fix is a **stealth build of frida-server** that patches those artifacts. [Florida](https://github.com/Ylarod/Florida) is one such drop-in. With it, the app runs happily instrumented:

```bash
# Florida frida-server, renamed, on a non-standard port
adb shell "su 0 sh -c 'nohup /data/local/tmp/dmsvc -l 127.0.0.1:47291 &'"
adb forward tcp:47291 tcp:47291
```

Now I had full runtime access to the (unpacked) Midea SDK classes — `MSLanControlManager`, `EncodeAndDecodeUtils`, the cloud HTTP wrappers, etc.

### Problem 2: the emulator can't discover the ACs

The app discovers local devices with a UDP **broadcast** to `255.255.255.255:6445`. But the emulator lives behind a NAT on `10.0.2.x`; its broadcast goes to `10.0.2.255` and never reaches my real ACs on `192.168.20.x`. No discovery → the app treats every device as "remote" → it controls over the cloud and **never calls getToken**. I confirmed this by hooking the network layer: plenty of cloud traffic, zero connections to a device.

So I had a perfectly instrumented app that would never make the one call I cared about.

### Problem 3 (which solves problem 2): relay the discovery

The emulator can't *broadcast* to the LAN, but it can reach the ACs by **unicast** — outbound TCP/UDP to `192.168.20.125` routes out through the Mac just fine. So I hooked the app's discovery send and, whenever it broadcast to `10.0.2.255:6445`, I *also* sent the same probe to each AC's real IP:

```js
// Frida: relay the app's broadcast discovery to the real ACs by unicast
const DatagramSocket = Java.use('java.net.DatagramSocket');
DatagramSocket.send.implementation = function (pkt) {
  const ret = this.send(pkt);              // original broadcast (goes nowhere useful)
  const addr = pkt.getAddress().getHostAddress();
  if (pkt.getPort() === 6445 && addr.endsWith('.255')) {
    const data = pkt.getData(), len = pkt.getLength();
    for (const ip of ['192.168.20.125', '192.168.20.153',
                      '192.168.20.201', '192.168.20.206']) {
      const p = Java.use('java.net.DatagramPacket')
        .$new(data, len, Java.use('java.net.InetAddress').getByName(ip), 6445);
      this.send(p);                        // unicast to the real device
    }
  }
  return ret;
};
```

The ACs replied directly to the emulator, the app parsed the replies, marked the devices online, computed their real udpids — and, when I nudged `syncLanControlConnectToken()`, it finally fired the real getToken. I captured the request and response by hooking the request object:

```
REQ  POST .../v1/iot/secure/getToken
     {"reqId":"…","stamp":"…","clientType":"1","appId":"1010","format":"2",
      "deviceId":"…","udpid":"9145F010…","applianceCodes":"<device_id>"}

RESP {"code":"0","data":{"tokenlist":[{"udpId":"9145F010…",
      "token":"<TOKEN>","key":"<KEY>"}]}}
```

There it was. The app's body has **`applianceCodes`** — the device id. The library's body doesn't. That one field is the entire difference between `3004` and a valid token.

## The fix

In `midea-local`'s `cloud.py`, `get_cloud_keys()`:

```diff
-            data.update({"udpid": udp_id})
+            data.update({"udpid": udp_id, "applianceCodes": str(appliance_id)})
```

A/B test against the live cloud, all four devices, identical result:

| request | result |
|---|---|
| without `applianceCodes` | `3004 "value is illegal."` |
| **with `applianceCodes`** | `code 0` + valid `token`/`key` |

The returned token/key complete the V3 (8370) local handshake, and Home Assistant now talks to all four ACs entirely over the LAN — reading indoor *and* outdoor temperature, setting modes, fan speeds, target temp. No cloud in the control path.

---

*The tool that fell out of this lives in this repo — see [`README.md`](README.md) and [`midea_get_tokens.py`](midea_get_tokens.py). Everything here was done on my own devices and account, for local interoperability with Home Assistant; no credentials or tokens are included.*
