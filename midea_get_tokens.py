#!/usr/bin/env python3
"""
midea_get_tokens.py — fetch the per-device LAN token+key for Midea V3 devices
from the MSmartHome / NetHomePlus / Meiju cloud, so you can control them
locally (e.g. with Home Assistant's `midea_ac_lan`).

This works around the `3004 "value is illegal"` error that the MSmartHome
("SmartHome") cloud returns for getToken: the official app includes an
`applianceCodes` field in the request body that `midea-local` omits.
See the accompanying write-up (README) and the upstream fix:
    data.update({"udpid": udp_id, "applianceCodes": str(appliance_id)})

Requirements:
    pip install "midea-local>=6.6.0"
Run it on a machine on the SAME LAN as your devices (it discovers them by
UDP broadcast). Nothing here touches the cloud except login + getToken.

Usage:
    python midea_get_tokens.py --account you@example.com --password 'secret'
    python midea_get_tokens.py -a you@example.com -p secret --server SmartHome
    python midea_get_tokens.py -a you@example.com -p secret --ip 192.168.1.50
    python midea_get_tokens.py ... --json   # machine-readable output
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import aiohttp
from midealocal.cloud import MideaCloud, get_midea_cloud
from midealocal.discover import discover


# --- The fix --------------------------------------------------------------
# Patch MideaCloud.get_cloud_keys to include `applianceCodes` in the getToken
# body. Without it, the SmartHome cloud rejects the request with 3004.
# (Identical to the one-line upstream change; kept here so the script works
#  even before that release is published.)
async def _get_cloud_keys_fixed(self: MideaCloud, appliance_id: int) -> dict:
    result: dict[int, dict[str, str]] = {}
    for method in (1, 2):
        udp_id = self._security.get_udp_id(appliance_id, method)
        data = self._make_general_data()
        data.update({"udpid": udp_id, "applianceCodes": str(appliance_id)})  # <-- the fix
        response = await self._api_request(
            endpoint="/v1/iot/secure/getToken", data=data,
        )
        if response and "tokenlist" in response:
            for token in response["tokenlist"]:
                if token["udpId"] == udp_id:
                    result[method] = {
                        "token": token["token"].lower(),
                        "key": token["key"].lower(),
                    }
    return result


MideaCloud.get_cloud_keys = _get_cloud_keys_fixed  # type: ignore[method-assign]
# --------------------------------------------------------------------------


async def run(args: argparse.Namespace) -> int:
    print(f"Discovering Midea devices on the LAN"
          f"{' at ' + args.ip if args.ip else ''} ...", file=sys.stderr)
    devices = discover(ip_address=args.ip) if args.ip else discover()
    if not devices:
        print("No devices found. Are you on the same LAN as the devices?",
              file=sys.stderr)
        return 1

    async with aiohttp.ClientSession() as session:
        cloud = get_midea_cloud(args.server, session, args.account, args.password)
        if not await cloud.login():
            print(f"Cloud login failed for account {args.account} "
                  f"on server {args.server!r}.", file=sys.stderr)
            return 2

        results = []
        for device_id, dev in devices.items():
            if int(dev.get("protocol", 0)) != 3:
                # V1/V2 devices don't need a cloud token
                results.append({**_base(dev, device_id), "note": "non-V3, no token needed"})
                continue
            keys = await cloud.get_cloud_keys(int(device_id))
            entry = _base(dev, device_id)
            if keys:
                k = keys[next(iter(keys))]  # first working udpid method
                entry.update(token=k["token"], key=k["key"])
            else:
                entry["note"] = "no token returned (device not owned by this account?)"
            results.append(entry)

    _print(results, as_json=args.json)
    return 0


def _base(dev: dict, device_id: int) -> dict:
    return {
        "name": f"Midea {device_id}",
        "device_id": int(device_id),
        "type": dev.get("type"),
        "ip_address": dev.get("ip_address"),
        "port": dev.get("port", 6444),
        "model": dev.get("model"),
        "protocol": dev.get("protocol"),
        "sn": dev.get("sn"),
    }


def _print(results: list[dict], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(results, indent=2))
        return
    for r in results:
        print("-" * 60)
        print(f"  device_id : {r['device_id']}")
        print(f"  ip        : {r['ip_address']}:{r['port']}")
        print(f"  type/model: {r.get('type')!r} / {r.get('model')}")
        if r.get("token"):
            print(f"  token     : {r['token']}")
            print(f"  key       : {r['key']}")
        else:
            print(f"  token     : <none> ({r.get('note', 'unknown')})")
    print("-" * 60)
    print("Enter token+key in Home Assistant > Midea AC LAN > 'Add manually'.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-a", "--account", required=True, help="Midea account email")
    p.add_argument("-p", "--password", required=True, help="Midea account password")
    p.add_argument("--server", default="SmartHome",
                   help="cloud name (default: SmartHome; also MeijuAC, NetHomePlus, ...)")
    p.add_argument("--ip", default=None,
                   help="discover a single device IP instead of broadcasting")
    p.add_argument("--json", action="store_true", help="output JSON")
    args = p.parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
