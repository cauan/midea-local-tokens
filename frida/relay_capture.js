/*
 * relay_capture.js — Frida script used to *discover* why midea-local's getToken
 * was failing, by capturing the real request the MSmartHome app sends.
 *
 * You almost certainly DON'T need this — `midea_get_tokens.py` gets your tokens
 * directly now that the fix (the `applianceCodes` field) is known. This script
 * is kept as a reference for how that field was found, and as a template if the
 * cloud API changes again.
 *
 * Context: the app only calls getToken when it believes it's on the same LAN as
 * a device. On a NAT'd emulator its discovery broadcast never reaches the real
 * devices, so it never makes the call. This script:
 *   1. relays the app's discovery broadcast to each device's real IP by unicast
 *      (the emulator can reach them directly even though it can't broadcast), so
 *      the app discovers them for real, then
 *   2. captures the getToken request body + response.
 *
 * Run against the MSmartHome app on a rooted emulator with a stealth
 * frida-server (e.g. Florida — the stock one is killed by the app's anti-debug):
 *   frida -D <device> -n com.midea.ai.overseas -l relay_capture.js
 * then, in the app, trigger a LAN scan (or call syncLanControlConnectToken()).
 *
 * Set DEVICE_IPS to your devices' LAN IPs.
 */

const DEVICE_IPS = [
  "192.168.1.50",
  "192.168.1.51",
  // ... add each Midea device's LAN IP
];

const MIDEA_DISCOVERY_PORT = 6445;

function looksInteresting(s) {
  return s && /udpid|token|tokenlist|"key"|secure|getToken/i.test(s);
}

Java.perform(function () {
  // --- 1. Relay the discovery broadcast to each device by unicast -----------
  const InetAddress = Java.use("java.net.InetAddress");
  const DatagramPacket = Java.use("java.net.DatagramPacket");
  const DatagramSocket = Java.use("java.net.DatagramSocket");

  DatagramSocket.send.implementation = function (pkt) {
    const ret = this.send(pkt); // let the original (broadcast) send happen
    try {
      const addr = pkt.getAddress().getHostAddress();
      // The app broadcasts to <subnet>.255:6445; mirror it to each real device.
      if (pkt.getPort() === MIDEA_DISCOVERY_PORT && addr.endsWith(".255")) {
        const data = pkt.getData();
        const len = pkt.getLength();
        const self = this;
        DEVICE_IPS.forEach(function (ip) {
          try {
            const np = DatagramPacket.$new(
              data, len, InetAddress.getByName(ip), MIDEA_DISCOVERY_PORT);
            self.send(np); // unicast — reaches the device even from a NAT
            send("RELAYED discovery -> " + ip);
          } catch (e) { send("relay error " + e); }
        });
      }
    } catch (e) {}
    return ret;
  };

  // --- 2. Capture the getToken request body + response ----------------------
  try {
    const JR = Java.use("com.midea.iot.msmart.cloud.request.MideaHttpJsonRequest");

    JR.sign.implementation = function () {
      try {
        const url = this.getURL ? "" + this.getURL() : "";
        const body = this.getBodyJson();
        const bs = body ? "" + body.getData() : "null";
        if (url.indexOf("getToken") >= 0 || bs.indexOf("udpid") >= 0) {
          send("REQUEST  " + url + "\n         " + bs);
        }
      } catch (e) {}
      return this.sign();
    };

    JR.onResponse.implementation = function (resp) {
      try {
        const url = this.getURL ? "" + this.getURL() : "";
        if (url.indexOf("getToken") >= 0 || url.indexOf("secure") >= 0) {
          send("RESPONSE " + url + "\n         code=" +
               (resp ? resp.getCode() : "?") + " " +
               (resp ? ("" + resp.getBody()).substring(0, 800) : "null"));
        }
      } catch (e) {}
      return this.onResponse(resp);
    };

    send("hooks installed — trigger a LAN scan in the app now");
  } catch (e) {
    send("could not hook MideaHttpJsonRequest: " + e);
  }
});
