#!/usr/bin/env python3
"""Probe: dump textOnID/textOffID (and icon IDs) for binary functions from the live server.

Used to verify how the app should resolve ETS state labels.
Read-only, single connection, functions list only (~19 round trips).
"""

import sys

from mdt_client import MDTClient, MDTError
from protobuf_decoder import decode_protobuf

HOST = sys.argv[1] if len(sys.argv) > 1 else "10.10.20.45"
PASSWORD = sys.argv[2] if len(sys.argv) > 2 else "Admin4KNX"

# Properties oneof fields carrying icon/text IDs
BINARY_PROPS = {20: "switchDouble", 21: "switchSingle", 35: "statusDefault"}


def encode_varint(value):
    result = []
    while value > 0x7F:
        result.append((value & 0x7F) | 0x80)
        value >>= 7
    result.append(value & 0x7F)
    return bytes(result)


def field_varint(fn, v):
    return encode_varint((fn << 3) | 0) + encode_varint(v)


def field_bytes(fn, data):
    return encode_varint((fn << 3) | 2) + encode_varint(len(data)) + data


def get(fields, fn):
    for entry in fields:
        if entry[0] == fn:
            return entry[1], entry[2]
    return None, None


def main():
    client = MDTClient(timeout=25.0)
    client.connect(HOST, password=PASSWORD)
    print(f"Connected to {HOST}")

    cursor = 0
    rows = []
    while True:
        inner = b"" if cursor == 0 else field_varint(1, cursor)
        client.send(field_bytes(6, inner))  # MDTRequest.functions
        plaintext = client.recv()
        resp = decode_protobuf(plaintext)
        funcs_resp, vtype = get(resp, 6)
        if funcs_resp is None or vtype != "message":
            print("Unexpected response, stopping")
            break
        for entry in funcs_resp:
            if entry[0] != 1 or entry[2] != "message":
                continue
            f = entry[1]
            fid, _ = get(f, 1)
            # Label may have been mis-decoded as a nested message; recover raw bytes.
            label = None
            for fentry in f:
                if fentry[0] == 2:
                    raw = fentry[3] if len(fentry) > 3 else fentry[1]
                    label = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                    break
            for pf, pname in BINARY_PROPS.items():
                props, ptype = get(f, pf)
                if props is None or ptype != "message":
                    continue
                icon_on, _ = get(props, 1)
                icon_off, _ = get(props, 2)
                text_on, _ = get(props, 3)
                text_off, _ = get(props, 4)
                rows.append((fid, label, pname, icon_on, icon_off, text_on, text_off))
        nxt, _ = get(funcs_resp, 2)
        if not nxt:
            break
        cursor = nxt

    client.close()
    print(f"\n{'id':>4} {'label':<28} {'type':<14} {'iconOn':>6} {'iconOff':>7} {'textOn':>6} {'textOff':>7}")
    for fid, label, pname, ion, ioff, ton, toff in rows:
        print(f"{fid:>4} {label:<28} {pname:<14} {str(ion):>6} {str(ioff):>7} {str(ton):>6} {str(toff):>7}")


if __name__ == "__main__":
    main()
