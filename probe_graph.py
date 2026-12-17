#!/usr/bin/env python3
"""Probe: fetch graph data for graph-type functions and dump raw value encodings.

Verifies how the server encodes GraphValue fields (timestamp/unsigned/signed/float)
so the Swift client's decode can be validated. Read-only, modest load.
"""

import struct
import sys
from datetime import datetime

from mdt_client import MDTClient
from protobuf_decoder import decode_protobuf

HOST = sys.argv[1] if len(sys.argv) > 1 else "10.10.20.45"
PASSWORD = "Admin4KNX"


def encode_varint(value):
    out = []
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value & 0x7F)
    return bytes(out)


def fv(fn, v):
    return encode_varint((fn << 3) | 0) + encode_varint(v)


def fb(fn, data):
    return encode_varint((fn << 3) | 2) + encode_varint(len(data)) + data


def get(fields, fn):
    for e in fields:
        if e[0] == fn:
            return e[1], e[2]
    return None, None


def main():
    client = MDTClient(timeout=25.0)
    client.connect(HOST, password=PASSWORD)
    print(f"Connected to {HOST}")

    # Find graph functions from the functions list (properties oneof field 41).
    graph_ids = {}
    cursor = 0
    while True:
        inner = b"" if cursor == 0 else fv(1, cursor)
        client.send(fb(6, inner))
        resp = decode_protobuf(client.recv())
        funcs, vtype = get(resp, 6)
        if funcs is None or vtype != "message":
            continue  # interleaved push update; read again
        for e in funcs:
            if e[0] == 1 and e[2] == "message":
                f = e[1]
                fid, _ = get(f, 1)
                label = None
                for fe in f:
                    if fe[0] == 2:
                        raw = fe[3] if len(fe) > 3 else fe[1]
                        label = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                        break
                props, ptype = get(f, 41)
                if props is not None:
                    graph_ids[fid] = label
        nxt, _ = get(funcs, 2)
        if not nxt:
            break
        cursor = nxt

    print(f"Graph functions: {graph_ids}")

    # Fetch first page of graph data for up to 2 graph functions, default range.
    for fid in list(graph_ids)[:2]:
        client.send(fb(11, fv(1, fid)))
        for _ in range(4):
            resp = decode_protobuf(client.recv())
            g, vtype = get(resp, 10)
            if g is not None and vtype == "message":
                break
        else:
            print(f"  func {fid}: no graph response")
            continue
        rfid, _ = get(g, 2)
        scope, _ = get(g, 6)
        vals = [e[1] for e in g if e[0] == 1 and e[2] == "message"]
        print(f"\n  func {fid} '{graph_ids[fid]}': resp_func={rfid} scope={scope} values={len(vals)}")
        for v in vals[:6]:
            ts, _ = get(v, 1)
            vu, vu_t = get(v, 2)
            vs, vs_t = get(v, 3)
            vf, vf_t = get(v, 4)
            parts = [datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") if ts else "?"]
            if vu is not None:
                parts.append(f"unsigned={vu} (wire={vu_t})")
            if vs is not None:
                raw = vs
                zigzag = (raw >> 1) ^ -(raw & 1)
                parts.append(f"signed raw_varint={raw} as_int32={struct.unpack('<i', struct.pack('<I', raw & 0xFFFFFFFF))[0]} as_zigzag={zigzag} (wire={vs_t})")
            if vf is not None:
                if vf_t == "fixed32":
                    parts.append(f"float={struct.unpack('<f', struct.pack('<I', vf))[0]:.2f} (wire=fixed32)")
                else:
                    parts.append(f"float wire={vf_t} raw={vf}")
            print("    " + "  ".join(parts))

    client.close()


if __name__ == "__main__":
    main()
