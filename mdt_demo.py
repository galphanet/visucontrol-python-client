#!/usr/bin/env python3
"""MDT VisuControl Object Server demo/interactive client."""

import argparse
import struct
import sys
from datetime import datetime

from mdt_client import MDTClient, MDTError, MDTAuthError
from protobuf_decoder import decode_and_print, decode_protobuf, pretty_print, MDT_FIELD_NAMES


# ── Protobuf encoding helpers ───────────────────────────────────────

def encode_varint(value):
    """Encode an integer as a protobuf varint."""
    result = []
    while value > 0x7F:
        result.append((value & 0x7F) | 0x80)
        value >>= 7
    result.append(value & 0x7F)
    return bytes(result)


def encode_field_varint(field_number, value):
    """Encode a varint field (wire type 0)."""
    tag = (field_number << 3) | 0
    return encode_varint(tag) + encode_varint(value)


def encode_field_bytes(field_number, data):
    """Encode a length-delimited field (wire type 2)."""
    tag = (field_number << 3) | 2
    return encode_varint(tag) + encode_varint(len(data)) + data


def encode_field_fixed32(field_number, value):
    """Encode a fixed32 field (wire type 5). value is a 32-bit unsigned int."""
    tag = (field_number << 3) | 5
    return encode_varint(tag) + struct.pack("<I", value)


def encode_field_float(field_number, value):
    """Encode a float as a fixed32 field (wire type 5)."""
    raw = struct.unpack("<I", struct.pack("<f", value))[0]
    return encode_field_fixed32(field_number, raw)


def make_request(field_number, inner=b""):
    """Build an MDTRequest with the given field number and inner message."""
    return encode_field_bytes(field_number, inner)


def extract_field(fields, field_number):
    """Extract a field value from decoded protobuf fields list."""
    for entry in fields:
        fn, value, vtype = entry[0], entry[1], entry[2]
        if fn == field_number:
            return value, vtype
    return None, None


# ── Paginated fetch ─────────────────────────────────────────────────

# Pagination config: (MDTRequest field#, cursor field# in inner request,
#                     MDTResponse field# for response, cursor field# in response)
PAGINATED = {
    # cmd:     (req_field, cursor_field, resp_field, next_cursor_field, resp_type_name)
    "rooms":         (3, 1, 3, 2, "RoomsResponse"),
    "functions":     (6, 1, 6, 2, "FunctionsResponse"),
    "functiontypes": (4, 1, 4, 2, "FunctionTypesResponse"),
}


def fetch_all_pages(client, cmd):
    """Fetch all pages for a paginated command. Returns list of all response plaintexts."""
    req_field, cursor_field, resp_field, next_cursor_field, resp_type = PAGINATED[cmd]
    cursor = 0
    page = 0
    all_responses = []

    while True:
        page += 1
        # Build request: MDTRequest { field[req_field]: InnerRequest { field[cursor_field]: cursor } }
        if cursor == 0:
            inner = b""  # first page, no cursor needed
        else:
            inner = encode_field_varint(cursor_field, cursor)
        payload = make_request(req_field, inner)

        client.send(payload)
        print(f"  Page {page}: sent with cursor={cursor}")

        plaintext = client.recv()
        all_responses.append(plaintext)

        # Decode response to find nextCursor
        resp_fields = decode_protobuf(plaintext)
        # The response is MDTResponse { field[resp_field]: InnerResponse { ... nextCursor ... } }
        inner_value, inner_vtype = extract_field(resp_fields, resp_field)
        if inner_value is None or inner_vtype != "message":
            # No matching response field — treat as end of pagination
            decode_and_print(plaintext, "MDTResponse", label=f"Page {page} (end)")
            break

        # Extract next cursor from the inner response
        next_cursor, nc_type = extract_field(inner_value, next_cursor_field)
        if next_cursor is None or next_cursor == 0:
            # Last page
            decode_and_print(plaintext, "MDTResponse", label=f"Page {page} (final)")
            break
        else:
            decode_and_print(plaintext, "MDTResponse", label=f"Page {page}")
            cursor = next_cursor

    return all_responses


# ── Graph fetching ──────────────────────────────────────────────────

# Graph function registry — populated dynamically by discover_graph_functions()
GRAPH_FUNCTIONS = {}

# Time range presets for graph offsetFirst (Unix timestamp offsets in seconds)
# The server determines scope (day/week/month/year) based on the date range.
# offsetFirst=0 means "default" (server picks, usually last 24h).
import time as _time
GRAPH_RANGES = {
    "day": 86400,          # 24 hours
    "week": 7 * 86400,    # 7 days
    "month": 30 * 86400,  # 30 days
    "year": 365 * 86400,  # 365 days
}


def print_terminal_graph(values, title="", width=72, height=18):
    """Render a list of (timestamp, value) as a terminal chart.

    Uses Unicode block characters for sub-cell resolution (8 levels per row).
    """
    # Filter out None values
    data = [(ts, v) for ts, v in values if v is not None and ts is not None]
    if not data:
        print("    No plottable data")
        return

    timestamps = [ts for ts, _ in data]
    vals = [v for _, v in data]
    n = len(vals)

    v_min = min(vals)
    v_max = max(vals)

    # Add some padding so the line doesn't touch edges
    v_range = v_max - v_min
    if v_range == 0:
        v_range = 1.0
        v_min -= 0.5
        v_max += 0.5

    # Determine time format from data span
    t_span = timestamps[-1] - timestamps[0] if n > 1 else 0
    if t_span < 86400 * 2:
        t_fmt = "%H:%M"
    elif t_span < 86400 * 60:
        t_fmt = "%m-%d"
    else:
        t_fmt = "%Y-%m"

    # Y-axis label width
    def fmt_val(v):
        if abs(v) >= 1000:
            return f"{v:.0f}"
        elif abs(v) >= 10:
            return f"{v:.1f}"
        else:
            return f"{v:.2f}"

    y_label_w = max(len(fmt_val(v_min)), len(fmt_val(v_max)), 6)

    # Chart area
    chart_w = min(width, n)  # one column per data point, capped at width
    left_margin = y_label_w + 2  # "value |"

    # If more data points than columns, downsample by averaging
    if n > chart_w:
        bucket_size = n / chart_w
        sampled_vals = []
        sampled_ts = []
        for i in range(chart_w):
            start = int(i * bucket_size)
            end = int((i + 1) * bucket_size)
            bucket = vals[start:end]
            sampled_vals.append(sum(bucket) / len(bucket))
            sampled_ts.append(timestamps[start])
        vals = sampled_vals
        timestamps = sampled_ts
        n = chart_w

    # Map values to row positions (0 = bottom, height-1 = top)
    # Use 8x sub-cell resolution with braille-like blocks
    BLOCKS = " ▁▂▃▄▅▆▇█"  # 9 levels: 0=empty, 8=full

    scaled = []
    for v in vals:
        pos = (v - v_min) / v_range * (height - 1)
        scaled.append(pos)

    # Title
    print(f"\n    {'─' * (left_margin + n + 2)}")
    title_str = f"  {title}  ({len(data)} pts, {fmt_val(v_min)}–{fmt_val(v_max)})"
    print(f"    {title_str}")
    print(f"    {'─' * (left_margin + n + 2)}")

    # Render rows top to bottom
    for row in range(height - 1, -1, -1):
        # Y-axis label: show at top, middle, bottom
        if row == height - 1:
            label = fmt_val(v_max).rjust(y_label_w)
        elif row == 0:
            label = fmt_val(v_min).rjust(y_label_w)
        elif row == height // 2:
            label = fmt_val((v_min + v_max) / 2).rjust(y_label_w)
        else:
            label = " " * y_label_w

        line = []
        for i in range(n):
            pos = scaled[i]
            full_row = int(pos)
            frac = pos - full_row

            if full_row > row:
                line.append("█")
            elif full_row == row:
                # Fractional fill
                level = int(frac * 8)
                line.append(BLOCKS[level + 1])  # +1 because 0 frac still means "in this row"
            else:
                line.append(" ")

        print(f"    {label} │{''.join(line)}│")

    # X-axis
    print(f"    {' ' * y_label_w} └{'─' * n}┘")

    # X-axis time labels
    if n >= 2:
        t_start = datetime.fromtimestamp(timestamps[0]).strftime(t_fmt)
        t_end = datetime.fromtimestamp(timestamps[-1]).strftime(t_fmt)
        if n > len(t_start) + len(t_end) + 4:
            t_mid_idx = n // 2
            t_mid = datetime.fromtimestamp(timestamps[t_mid_idx]).strftime(t_fmt)
            gap1 = t_mid_idx - len(t_start)
            gap2 = n - t_mid_idx - len(t_mid) - len(t_end) + len(t_start)
            if gap1 > 1 and gap2 > 1:
                x_labels = t_start + " " * max(1, gap1) + t_mid + " " * max(1, gap2) + t_end
            else:
                padding = n - len(t_start) - len(t_end)
                x_labels = t_start + " " * max(1, padding) + t_end
        else:
            padding = n - len(t_start) - len(t_end)
            x_labels = t_start + " " * max(1, padding) + t_end
        print(f"    {' ' * (y_label_w + 1)}{x_labels}")

    # Raw values table
    print()
    # Determine time format for table
    if t_span < 86400 * 2:
        tbl_fmt = "%Y-%m-%d %H:%M"
    elif t_span < 86400 * 60:
        tbl_fmt = "%Y-%m-%d %H:%M"
    else:
        tbl_fmt = "%Y-%m-%d"

    # Print in columns (up to 3 columns side by side)
    cols = 3
    rows_per_col = (len(data) + cols - 1) // cols
    col_width = 28

    print(f"    {'Timestamp':>{16}}  {'Value':>10}" + (
        f"  │ {'Timestamp':>{16}}  {'Value':>10}" * (min(cols, (len(data) - 1) // rows_per_col + 1) - 1) if rows_per_col > 0 else ""))
    print(f"    {'─' * 28}" + (
        f"──┼{'─' * 28}" * (min(cols, (len(data) - 1) // rows_per_col + 1) - 1) if rows_per_col > 0 else ""))

    for r in range(rows_per_col):
        parts = []
        for c in range(cols):
            idx = r + c * rows_per_col
            if idx < len(data):
                ts, val = data[idx]
                ts_str = datetime.fromtimestamp(ts).strftime(tbl_fmt)
                if isinstance(val, float):
                    val_str = f"{val:.2f}"
                else:
                    val_str = str(val)
                parts.append(f"{ts_str:>{16}}  {val_str:>10}")
            else:
                parts.append(" " * col_width)
        print(f"    {'  │ '.join(parts)}")
    print()


def discover_graph_functions(client):
    """Find graph-type functions (field 41 = DptsGraph).

    Uses discover_function_types() which fetches both the functions list
    and getdpts to build the full function registry, then filters for
    graph functions (dpts_field == 41).
    """
    global GRAPH_FUNCTIONS
    if GRAPH_FUNCTIONS:
        return GRAPH_FUNCTIONS

    # Build full registry if not already done
    discover_function_types(client)

    # Graph functions have dpts_field == 41
    for func_id, info in FUNCTION_REGISTRY.items():
        if info["dpts_field"] == 41:
            GRAPH_FUNCTIONS[func_id] = info["label"]

    print(f"  Found {len(GRAPH_FUNCTIONS)} graph functions: "
          + ", ".join(f"{fid}={name}" for fid, name in sorted(GRAPH_FUNCTIONS.items())))
    return GRAPH_FUNCTIONS


def fetch_graph(client, function_id, label=None, time_range=None):
    """Fetch all pages of graph data for a function. Returns list of (timestamp, value) tuples.

    time_range: if set, seconds back from now to use as offsetFirst (e.g. 86400 for last day).
                The server determines the scope/granularity based on this date range.
    """
    if label is None:
        label = GRAPH_FUNCTIONS.get(function_id, f"Function {function_id}")
    range_name = [k for k, v in GRAPH_RANGES.items() if v == time_range][0] if time_range else "default"
    # Calculate offsetFirst as a Unix timestamp for the start of the requested range
    offset_first = int(_time.time()) - time_range if time_range else 0
    print(f"\n  Fetching graph: {label} (id={function_id}, range={range_name}"
          + (f", offsetFirst={offset_first}" if offset_first else "") + ")")

    all_values = []
    page = 0
    offset = offset_first

    while True:
        # Build GraphRequest: { functionId(1), page(2), offsetFirst(3) }
        inner = encode_field_varint(1, function_id)
        if page > 0:
            inner += encode_field_varint(2, page)
        if offset > 0:
            inner += encode_field_varint(3, offset)
        # MDTRequest field 11 = graph
        payload = make_request(11, inner)

        client.send(payload)
        plaintext = client.recv()

        # Decode MDTResponse -> field 10 (graph) -> GraphResponse
        resp_fields = decode_protobuf(plaintext)
        graph_resp, graph_vtype = extract_field(resp_fields, 10)
        if graph_resp is None or graph_vtype != "message":
            print(f"    Unexpected response:")
            decode_and_print(plaintext, "MDTResponse", label="GraphResponse")
            break

        # Extract metadata
        resp_func_id, _ = extract_field(graph_resp, 2)
        resp_page, _ = extract_field(graph_resp, 3)
        last_page, _ = extract_field(graph_resp, 4)
        offset_next, _ = extract_field(graph_resp, 5)
        resp_scope, _ = extract_field(graph_resp, 6)
        bar_count, _ = extract_field(graph_resp, 7)

        # Extract values (field 1, repeated GraphValue)
        page_values = []
        for entry in graph_resp:
            fn, value, vtype = entry[0], entry[1], entry[2]
            if fn == 1 and vtype == "message":
                ts, _ = extract_field(value, 1)
                # Value can be unsigned (2), signed (3), or floating (4)
                val_unsigned, _ = extract_field(value, 2)
                val_signed, _ = extract_field(value, 3)
                val_float, _ = extract_field(value, 4)
                # Pick the value that's present
                if val_float is not None:
                    # fixed32 float
                    val = struct.unpack("<f", struct.pack("<I", val_float))[0]
                elif val_signed is not None:
                    val = val_signed
                elif val_unsigned is not None:
                    val = val_unsigned
                else:
                    val = None
                page_values.append((ts, val))

        all_values.extend(page_values)
        page_num = resp_page if resp_page is not None else page
        scope_names = {0: "day", 1: "week", 2: "month", 3: "year"}
        scope_str = scope_names.get(resp_scope, str(resp_scope))
        print(f"    Page {page_num}: {len(page_values)} values"
              f" (scope={scope_str}, barCount={bar_count},"
              f" lastPage={last_page}, offsetNext={offset_next})")

        if last_page or offset_next is None or offset_next == 0:
            break
        page += 1
        offset = offset_next

    # Print terminal chart
    if all_values:
        print_terminal_graph(all_values, label or f"Function {function_id}")
    else:
        print("    No data points received")

    return all_values


def fetch_all_graphs(client, time_range=None):
    """Fetch graph data for all known graph functions."""
    client.drain()
    discover_graph_functions(client)
    for func_id, label in sorted(GRAPH_FUNCTIONS.items()):
        try:
            fetch_graph(client, func_id, label, time_range=time_range)
        except MDTError as e:
            print(f"    Error: {e}")
    print()


# ── SetDatapoints ──────────────────────────────────────────────────

# Registry of known functions: {func_id: {"label": str, "dpts_field": int, "dpts_type": str}}
# Populated by discover_function_types()
FUNCTION_REGISTRY = {}

# Map from Dpts type name to (field_number_in_SetDatapointsRequest, settable_fields)
# Each settable_field: (field_number, field_name, value_type)
# value_type: "bool", "uint", "int", "float", "string"
DPTS_SETTERS = {
    "DptsSwitchDouble": (20, [
        (1, "onOff", "bool"),
    ]),
    "DptsSwitchSingle": (21, [
        (1, "onOff", "bool"),
        (2, "button", "bool"),
    ]),
    "DptsSliderDefault": (22, [
        (1, "pressedLeftShort", "bool"),
        (2, "pressedRightShort", "bool"),
        (3, "pressedLeftLong", "bool"),
        (4, "pressedRightLong", "bool"),
        (5, "releasedLeftLong", "bool"),
        (6, "releasedRightLong", "bool"),
        (7, "sliderValue", "uint"),
    ]),
    "DptsSliderDouble": (23, [
        (1, "pressedLeftShort1", "bool"),
        (2, "pressedRightShort1", "bool"),
        (3, "pressedLeftLong1", "bool"),
        (4, "pressedRightLong1", "bool"),
        (5, "sliderValue1", "uint"),
        (6, "pressedLeftShort2", "bool"),
        (7, "pressedRightShort2", "bool"),
        (8, "pressedLeftLong2", "bool"),
        (9, "pressedRightLong2", "bool"),
        (10, "sliderValue2", "uint"),
    ]),
    "DptsSymbolDefault": (24, [
        (1, "pressedLeftShort", "bool"),
        (2, "pressedRightShort", "bool"),
        (3, "pressedLeftLong", "bool"),
        (4, "pressedRightLong", "bool"),
        (5, "releasedLeftLong", "bool"),
        (6, "releasedRightLong", "bool"),
        (7, "symbolValue", "uint"),
    ]),
    "DptsUpDown": (26, [
        (1, "pressedLeftShort", "bool"),
        (2, "pressedRightShort", "bool"),
        (3, "pressedLeftLong", "bool"),
        (4, "pressedRightLong", "bool"),
        (5, "releasedLeftLong", "bool"),
        (6, "releasedRightLong", "bool"),
    ]),
    "DptsDimmerRgb": (27, [
        (1, "red", "uint"),
        (2, "green", "uint"),
        (3, "blue", "uint"),
        (4, "onOffStatus", "bool"),
        (5, "onOffToggle", "bool"),
    ]),
    "DptsDimmerHsv": (28, [
        (1, "hue", "uint"),
        (2, "saturation", "uint"),
        (3, "value", "uint"),
        (4, "onOffStatus", "bool"),
        (5, "onOffToggle", "bool"),
    ]),
    "DptsInputValue": (29, [
        (1, "inputUint", "uint"),
        (2, "inputInt", "int"),
        (3, "inputFloating", "float"),
        (4, "inputString", "string"),
    ]),
    "DptsInputFixed": (30, [
        (1, "sendValue", "bool"),
    ]),
    "DptsInputColourFixed": (31, [
        (1, "sendColour", "bool"),
    ]),
    "DptsInputColour": (32, [
        (1, "red", "uint"),
        (2, "green", "uint"),
        (3, "blue", "uint"),
    ]),
    "DptsScene": (33, [
        (1, "pressedShort", "bool"),
        (2, "pressedLong", "bool"),
    ]),
    "DptsMultimedia": (34, [
        (1, "play", "bool"),
        (2, "pause", "bool"),
        (3, "stop", "bool"),
        (4, "titelNext", "bool"),
        (5, "titelPrev", "bool"),
        (6, "volumeUp", "bool"),
        (7, "volumeDown", "bool"),
    ]),
    "DptsRoomTemperature": (38, [
        (1, "actualTemperature", "float"),
        (2, "setpointTemperature", "float"),
        (3, "setpointTemperatureUp", "bool"),
        (4, "setpointTemperatureDown", "bool"),
        (5, "heatingMode", "uint"),
        (6, "cooling", "bool"),
        (7, "frostAlarm", "bool"),
    ]),
    "DptsTunableWhite": (42, [
        (1, "onOffStatus", "bool"),
        (2, "onOffToggle", "bool"),
        (3, "percentageTemperature", "uint"),
        (4, "percentageBrightness", "uint"),
    ]),
}

# Reverse lookup: field_name -> (dpts_type, field_number, value_type)
_FIELD_NAME_LOOKUP = {}
for _dpts_type, (_dpts_field, _fields) in DPTS_SETTERS.items():
    for _fn, _fname, _vtype in _fields:
        # Some names collide across types — store all, prefer by context
        if _fname not in _FIELD_NAME_LOOKUP:
            _FIELD_NAME_LOOKUP[_fname] = []
        _FIELD_NAME_LOOKUP[_fname].append((_dpts_type, _fn, _vtype))


def discover_function_types(client):
    """Build FUNCTION_REGISTRY from getdpts: maps func_id to its Dpts type."""
    global FUNCTION_REGISTRY
    if FUNCTION_REGISTRY:
        return FUNCTION_REGISTRY

    # First get labels from functions list
    func_labels = {}
    func_responses = fetch_all_pages(client, "functions")
    for pt in func_responses:
        resp_fields = decode_protobuf(pt)
        func_resp, _ = extract_field(resp_fields, 6)
        if func_resp is None:
            continue
        for entry in func_resp:
            fn, value, vtype = entry[0], entry[1], entry[2]
            if fn == 1 and vtype == "message":
                func_id, _ = extract_field(value, 1)
                func_label, ltype = extract_field(value, 2)
                if func_id is not None:
                    if isinstance(func_label, str):
                        func_labels[func_id] = func_label
                    elif ltype == "bytes" and isinstance(func_label, bytes):
                        try:
                            func_labels[func_id] = func_label.decode("utf-8")
                        except UnicodeDecodeError:
                            pass
                    elif ltype == "message" and len(entry) > 3 and entry[3]:
                        try:
                            func_labels[func_id] = entry[3].decode("utf-8")
                        except (UnicodeDecodeError, AttributeError):
                            pass

    # Then get property types from getdpts
    client.drain()
    payload, _ = KNOWN_REQUESTS["getdpts"]
    client.send(payload)
    dpt_responses = client.recv_all()

    # Map of SetDatapointsRequest field numbers to Dpts type names
    dpts_field_to_type = {}
    for dpts_type, (dpts_field, _) in DPTS_SETTERS.items():
        dpts_field_to_type[dpts_field] = dpts_type

    for pt in dpt_responses:
        resp_fields = decode_protobuf(pt)
        update_dpts, _ = extract_field(resp_fields, 1)
        if update_dpts is None:
            continue
        for entry in update_dpts:
            fn, value, vtype = entry[0], entry[1], entry[2]
            if fn == 1 and vtype == "message":
                func_id, _ = extract_field(value, 1)
                if func_id is None:
                    continue
                # Find which Dpts field (20-43) is present
                for sub_entry in value:
                    sfn = sub_entry[0]
                    if 20 <= sfn <= 43 and sfn in dpts_field_to_type:
                        dpts_type = dpts_field_to_type[sfn]
                        FUNCTION_REGISTRY[func_id] = {
                            "label": func_labels.get(func_id, f"Function {func_id}"),
                            "dpts_field": sfn,
                            "dpts_type": dpts_type,
                        }
                        break

    print(f"  Discovered {len(FUNCTION_REGISTRY)} settable functions")
    return FUNCTION_REGISTRY


def encode_dpts_value(field_number, value_str, value_type):
    """Encode a single field value for a Dpts sub-message."""
    if value_type == "bool":
        if value_str.lower() in ("1", "true", "on", "yes"):
            return encode_field_varint(field_number, 1)
        elif value_str.lower() in ("0", "false", "off", "no"):
            return encode_field_varint(field_number, 0)
        else:
            raise ValueError(f"Invalid bool: {value_str} (use: true/false, on/off, 1/0)")
    elif value_type == "uint":
        val = int(value_str)
        if val < 0:
            raise ValueError(f"Unsigned int cannot be negative: {val}")
        return encode_field_varint(field_number, val)
    elif value_type == "int":
        val = int(value_str)
        # Protobuf sint32 zigzag encoding
        zigzag = (val << 1) ^ (val >> 31)
        return encode_field_varint(field_number, zigzag)
    elif value_type == "float":
        val = float(value_str)
        return encode_field_float(field_number, val)
    elif value_type == "string":
        return encode_field_bytes(field_number, value_str.encode("utf-8"))
    else:
        raise ValueError(f"Unknown value type: {value_type}")


def build_set_datapoints(func_id, dpts_field, field_values):
    """Build a SetDatapointsRequest wrapped in MDTRequest.

    Args:
        func_id: function ID (int)
        dpts_field: field number in SetDatapointsRequest for the Dpts type (20-43)
        field_values: encoded bytes for the Dpts sub-message fields
    Returns:
        Complete MDTRequest payload bytes
    """
    # Build Dpts sub-message
    # Build SetDatapointsRequest: functionId + dpts sub-message
    inner = encode_field_varint(1, func_id) + encode_field_bytes(dpts_field, field_values)
    # Wrap in MDTRequest field 8
    return make_request(8, inner)


def set_datapoint(client, func_id, field_name, value_str):
    """Set a single datapoint field on a function.

    Returns True on success, False on error.
    """
    if not FUNCTION_REGISTRY:
        print("  Discovering function types...")
        discover_function_types(client)

    if func_id not in FUNCTION_REGISTRY:
        print(f"  Error: Function {func_id} not found in registry")
        print(f"  Known function IDs: {sorted(FUNCTION_REGISTRY.keys())}")
        return False

    func_info = FUNCTION_REGISTRY[func_id]
    dpts_type = func_info["dpts_type"]
    dpts_field = func_info["dpts_field"]

    # Find the field in the Dpts type
    _, settable_fields = DPTS_SETTERS[dpts_type]
    target_field = None
    for fn, fname, vtype in settable_fields:
        if fname == field_name:
            target_field = (fn, fname, vtype)
            break

    if target_field is None:
        valid_fields = [fname for _, fname, _ in settable_fields]
        print(f"  Error: Field '{field_name}' not found in {dpts_type}")
        print(f"  Valid fields: {', '.join(valid_fields)}")
        return False

    fn, fname, vtype = target_field

    # Encode the value
    try:
        field_bytes = encode_dpts_value(fn, value_str, vtype)
    except ValueError as e:
        print(f"  Error: {e}")
        return False

    # Build and send
    payload = build_set_datapoints(func_id, dpts_field, field_bytes)
    print(f"  Setting {func_info['label']} (id={func_id}): {fname}={value_str} "
          f"[{dpts_type} field {dpts_field}]")
    print(f"  Payload: {payload.hex()}")

    client.drain()
    client.send(payload)

    # The server responds with an UpdateDatapoints confirming the new state
    recv_all_and_print(client, label="SetDatapoints response")
    return True


def print_function_list():
    """Print known settable functions and their fields."""
    if not FUNCTION_REGISTRY:
        print("  No functions discovered yet. Run 'set' to auto-discover.")
        return
    for func_id in sorted(FUNCTION_REGISTRY.keys()):
        info = FUNCTION_REGISTRY[func_id]
        dpts_type = info["dpts_type"]
        _, fields = DPTS_SETTERS[dpts_type]
        field_strs = [f"{fname}({vtype})" for _, fname, vtype in fields]
        print(f"  {func_id:4d}: {info['label']:30s} [{dpts_type}] → {', '.join(field_strs)}")


# ── TimeSwitch ─────────────────────────────────────────────────────

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def weekdays_str(bitmask):
    """Convert a weekday bitmask to a human-readable string."""
    if bitmask is None:
        return "?"
    days = []
    for i, name in enumerate(WEEKDAY_NAMES):
        if bitmask & (1 << i):
            days.append(name)
    return ",".join(days) if days else "none"


def fetch_timeswitch_overview(client, func_id):
    """Fetch time switch channel overview for a function."""
    inner = encode_field_varint(1, func_id)
    payload = make_request(9, inner)  # MDTRequest field 9 = timeSwitchOverview
    client.drain()
    client.send(payload)
    plaintext = client.recv()
    decode_and_print(plaintext, "MDTResponse", label=f"TimeSwitchOverview func={func_id}")
    return plaintext


def fetch_timeswitch_channel(client, func_id, channel_no):
    """Fetch a time switch channel's full configuration."""
    # TimeSwitchRequest { getChannel: { functionId, channelNo } }
    get_ch = encode_field_varint(1, func_id) + encode_field_varint(2, channel_no)
    inner = encode_field_bytes(1, get_ch)  # field 1 = getChannel
    payload = make_request(10, inner)  # MDTRequest field 10 = timeSwitch
    client.drain()
    client.send(payload)
    plaintext = client.recv()

    # Decode and show human-readable slot info
    resp_fields = decode_protobuf(plaintext)
    ts_resp, ts_vtype = extract_field(resp_fields, 8)  # MDTResponse field 8 = timeSwitch
    if ts_resp is None or ts_vtype != "message":
        decode_and_print(plaintext, "MDTResponse", label="TimeSwitchResponse")
        return plaintext

    get_ch_resp, _ = extract_field(ts_resp, 1)  # field 1 = getChannel
    if get_ch_resp is None:
        decode_and_print(plaintext, "MDTResponse", label="TimeSwitchResponse")
        return plaintext

    resp_func, _ = extract_field(get_ch_resp, 1)
    resp_ch, _ = extract_field(get_ch_resp, 2)
    resp_dpt, _ = extract_field(get_ch_resp, 3)
    print(f"  TimeSwitch channel: func={resp_func}, channel={resp_ch}, dpt={resp_dpt}")

    # Parse slots
    slot_count = 0
    for entry in get_ch_resp:
        fn, value, vtype = entry[0], entry[1], entry[2]
        if fn == 4 and vtype == "message":  # field 4 = repeated TimeSwitchSlot
            slot_count += 1
            slot_no, _ = extract_field(value, 1)
            weekdays, _ = extract_field(value, 3)
            hour, _ = extract_field(value, 4)
            minute, _ = extract_field(value, 5)
            time_mode, _ = extract_field(value, 6)
            editable, _ = extract_field(value, 2)

            # Find action value (fields 20-25)
            action_str = ""
            for sub in value:
                sfn, sval, svtype = sub[0], sub[1], sub[2]
                if 20 <= sfn <= 25:
                    action_names = {20: "onOff", 21: "itemList", 22: "valueInt",
                                    23: "valueFloat", 24: "shutter", 25: "onOffPercentage"}
                    action_str = f" → {action_names.get(sfn, f'field{sfn}')}"
                    if svtype == "message":
                        # Try to show the key value
                        first_val, _ = extract_field(sval, 1)
                        if first_val is not None:
                            action_str += f"={first_val}"
                    break

            mode_names = {0: "fixed", 1: "astro"}
            mode_str = mode_names.get(time_mode, str(time_mode)) if time_mode is not None else ""
            time_str = f"{hour:02d}:{minute:02d}" if hour is not None and minute is not None else "??:??"
            edit_str = " [editable]" if editable else ""

            print(f"    Slot {slot_no:2d}: {weekdays_str(weekdays):20s} {time_str} "
                  f"({mode_str}){action_str}{edit_str}")

    if slot_count == 0:
        print("    No slots")

    return plaintext


# ── Unified view ───────────────────────────────────────────────────

# Map Dpts field number to (type_name, value_summary_fields)
# value_summary_fields: list of (field_number, display_name, format)
# format: "bool", "uint", "int", "float", "string"
DPTS_VALUE_SUMMARY = {
    20: ("switchDouble",     [(1, "onOff", "bool")]),
    21: ("switchSingle",     [(1, "onOff", "bool")]),
    22: ("sliderDefault",    [(7, "sliderValue", "uint")]),
    23: ("sliderDouble",     [(5, "slider1", "uint"), (10, "slider2", "uint")]),
    24: ("symbolDefault",    [(7, "symbolValue", "uint")]),
    25: ("symbolDouble",     []),
    26: ("upDown",           []),
    27: ("dimmerRgb",        [(1, "R", "uint"), (2, "G", "uint"), (3, "B", "uint"), (4, "on", "bool")]),
    28: ("dimmerHsv",        [(1, "H", "uint"), (2, "S", "uint"), (3, "V", "uint"), (4, "on", "bool")]),
    29: ("inputValue",       [(1, "uint", "uint"), (2, "int", "int"), (3, "float", "float"), (4, "str", "string")]),
    30: ("inputFixed",       []),
    31: ("inputColourFixed", []),
    32: ("inputColour",      [(1, "R", "uint"), (2, "G", "uint"), (3, "B", "uint")]),
    33: ("scene",            []),
    34: ("multimedia",       []),
    35: ("statusDefault",    [(1, "onOff", "bool")]),
    36: ("statusValue",      [(1, "uint", "uint"), (2, "int", "int"), (3, "float", "float"), (4, "str", "string")]),
    37: ("statusColour",     [(1, "R", "uint"), (2, "G", "uint"), (3, "B", "uint")]),
    38: ("roomTemperature",  [(1, "actual", "float"), (2, "setpoint", "float"), (5, "mode", "uint")]),
    39: ("weather",          [(1, "temp", "float"), (2, "wind", "float"), (3, "lux", "float")]),
    40: ("timeSwitch",       []),
    41: ("graph",            []),
    42: ("tunableWhite",     [(1, "on", "bool"), (3, "temp%", "uint"), (4, "bright%", "uint")]),
    43: ("statusMultiple",   [(1, "value", "uint")]),
}


def _extract_label(fields, field_number, entry=None):
    """Extract a string label from decoded protobuf fields, handling misparse as message."""
    val, vtype = extract_field(fields, field_number)
    if isinstance(val, str):
        return val
    if vtype == "bytes" and isinstance(val, bytes):
        try:
            return val.decode("utf-8")
        except UnicodeDecodeError:
            return val.hex()
    if vtype == "message" and entry is not None and len(entry) > 3 and entry[3]:
        try:
            return entry[3].decode("utf-8")
        except (UnicodeDecodeError, AttributeError):
            pass
    return None


def _summarize_dpts_value(dpts_fields, dpts_field_num):
    """Extract a human-readable value summary from a Dpts sub-message."""
    if dpts_field_num not in DPTS_VALUE_SUMMARY:
        return ""
    type_name, summary_fields = DPTS_VALUE_SUMMARY[dpts_field_num]
    if not summary_fields:
        return ""

    parts = []
    for fn, display_name, fmt in summary_fields:
        val, vtype = extract_field(dpts_fields, fn)
        if val is None:
            continue
        if fmt == "bool":
            parts.append(f"{display_name}={'ON' if val else 'OFF'}")
        elif fmt == "float" and vtype == "fixed32":
            fval = struct.unpack("<f", struct.pack("<I", val))[0]
            parts.append(f"{display_name}={fval:.1f}")
        elif fmt == "string":
            if isinstance(val, bytes):
                try:
                    val = val.decode("utf-8")
                except UnicodeDecodeError:
                    val = val.hex()
            parts.append(f"{display_name}={val}")
        else:
            parts.append(f"{display_name}={val}")
    return ", ".join(parts)


def fetch_unified_view(client):
    """Fetch and display a unified view: rooms → functions → current values."""
    print("  Fetching rooms...")
    rooms = {}  # {id: label}
    for pt in fetch_all_pages(client, "rooms"):
        resp_fields = decode_protobuf(pt)
        rooms_resp, _ = extract_field(resp_fields, 3)
        if rooms_resp is None:
            continue
        for entry in rooms_resp:
            fn, value, vtype = entry[0], entry[1], entry[2]
            if fn == 1 and vtype == "message":
                rid, _ = extract_field(value, 1)
                label = _extract_label(value, 2, entry)
                if rid is not None:
                    rooms[rid] = label or f"Room {rid}"

    print("  Fetching function types...")
    func_types = {}  # {id: label}
    for pt in fetch_all_pages(client, "functiontypes"):
        resp_fields = decode_protobuf(pt)
        ft_resp, _ = extract_field(resp_fields, 4)
        if ft_resp is None:
            continue
        for entry in ft_resp:
            fn, value, vtype = entry[0], entry[1], entry[2]
            if fn == 1 and vtype == "message":
                ftid, _ = extract_field(value, 1)
                label = _extract_label(value, 2, entry)
                if ftid is not None:
                    func_types[ftid] = label or f"Type {ftid}"

    print("  Fetching functions...")
    functions = {}  # {id: {label, roomId, functionTypeId, dpts_field}}
    for pt in fetch_all_pages(client, "functions"):
        resp_fields = decode_protobuf(pt)
        func_resp, _ = extract_field(resp_fields, 6)
        if func_resp is None:
            continue
        for entry in func_resp:
            fn, value, vtype = entry[0], entry[1], entry[2]
            if fn == 1 and vtype == "message":
                fid, _ = extract_field(value, 1)
                label = _extract_label(value, 2, entry)
                room_id, _ = extract_field(value, 3)
                ft_id, _ = extract_field(value, 4)
                if fid is not None:
                    functions[fid] = {
                        "label": label or f"Function {fid}",
                        "roomId": room_id,
                        "functionTypeId": ft_id,
                    }

    print("  Fetching current values (getdpts)...")
    client.drain()
    payload = b"\x3a\x00"  # GetDatapoints
    client.send(payload)
    dpt_responses = client.recv_all()

    # Parse current values per function
    current_values = {}  # {func_id: (dpts_field, dpts_type_name, value_summary)}
    for pt in dpt_responses:
        resp_fields = decode_protobuf(pt)
        update_dpts, _ = extract_field(resp_fields, 1)
        if update_dpts is None:
            continue
        for entry in update_dpts:
            fn, value, vtype = entry[0], entry[1], entry[2]
            if fn == 1 and vtype == "message":
                fid, _ = extract_field(value, 1)
                if fid is None:
                    continue
                # Find which Dpts field (20-43) is present
                for sub_entry in value:
                    sfn = sub_entry[0]
                    if 20 <= sfn <= 43 and sfn in DPTS_VALUE_SUMMARY:
                        type_name = DPTS_VALUE_SUMMARY[sfn][0]
                        dpts_fields = sub_entry[1] if sub_entry[2] == "message" else []
                        summary = _summarize_dpts_value(
                            dpts_fields if isinstance(dpts_fields, list) else [], sfn)
                        current_values[fid] = (sfn, type_name, summary)
                        break

    # Group functions by room
    by_room = {}  # {room_id: [func_id, ...]}
    no_room = []
    for fid, finfo in functions.items():
        rid = finfo.get("roomId")
        if rid is not None and rid in rooms:
            by_room.setdefault(rid, []).append(fid)
        else:
            no_room.append(fid)

    # Print
    print()
    print("=" * 80)
    print(f"  UNIFIED VIEW — {len(rooms)} rooms, {len(functions)} functions, "
          f"{len(current_values)} with values")
    print("=" * 80)

    for rid in sorted(by_room.keys()):
        room_label = rooms[rid]
        func_ids = sorted(by_room[rid])
        print(f"\n  [{rid}] {room_label} ({len(func_ids)} functions)")
        print(f"  {'─' * 76}")
        for fid in func_ids:
            finfo = functions[fid]
            ft_label = func_types.get(finfo.get("functionTypeId"), "?")
            cv = current_values.get(fid)
            if cv:
                _, type_name, summary = cv
                val_str = f" = {summary}" if summary else ""
                print(f"    {fid:4d}  {finfo['label']:30s} [{type_name:18s}] ({ft_label}){val_str}")
            else:
                print(f"    {fid:4d}  {finfo['label']:30s} {'':20s} ({ft_label})")

    if no_room:
        print(f"\n  [?] No room ({len(no_room)} functions)")
        print(f"  {'─' * 76}")
        for fid in sorted(no_room):
            finfo = functions[fid]
            ft_label = func_types.get(finfo.get("functionTypeId"), "?")
            cv = current_values.get(fid)
            if cv:
                _, type_name, summary = cv
                val_str = f" = {summary}" if summary else ""
                print(f"    {fid:4d}  {finfo['label']:30s} [{type_name:18s}] ({ft_label}){val_str}")
            else:
                print(f"    {fid:4d}  {finfo['label']:30s} {'':20s} ({ft_label})")

    print()
    return rooms, functions, func_types, current_values


# Known single-shot request patterns
KNOWN_REQUESTS = {
    "keepalive": (b"\x0a\x00", "KeepAlive (MDTRequest field 1, empty)"),
    "webcams": (b"\x2a\x00", "GetWebcams (MDTRequest field 5, empty)"),
    "getdpts": (b"\x3a\x00", "GetDatapoints (MDTRequest field 7, empty)"),
}


def print_help():
    print("\n=== Commands ===")
    print("  Paginated (auto-fetches all pages):")
    for name in sorted(PAGINATED):
        print(f"    {name:20s} - Fetch all {name}")
    print("  Single-shot:")
    for name, (_, desc) in sorted(KNOWN_REQUESTS.items()):
        print(f"    {name:20s} - {desc}")
    print("  Set datapoints:")
    print(f"    {'set <id> <field> <val>':20s} - Set a datapoint value on a function")
    print(f"    {'set list':20s} - List all settable functions and fields")
    print(f"    {'':20s}   Examples: set 5 onOff true, set 10 sliderValue 128")
    print("  TimeSwitch:")
    print(f"    {'ts <func_id>':20s} - Show time switch channels for a function")
    print(f"    {'ts <func_id> <ch>':20s} - Show full channel config with slots")
    print("  Graph:")
    print(f"    {'graphs [range]':20s} - Fetch all graph data")
    print(f"    {'graph <id> [range]':20s} - Fetch graph for function ID")
    print(f"    {'':20s}   Ranges: day, week, month, year")
    print("  Overview:")
    print(f"    {'view':20s} - Unified view: rooms → functions → current values")
    print("  Local:")
    print(f"    {'info':20s} - Show cached InformationResponse")
    print("  Other:")
    print(f"    {'hex <data>':20s} - Send raw hex bytes as encrypted message")
    print(f"    {'recv':20s} - Receive and decode next message")
    print(f"    {'listen [n]':20s} - Listen for n messages (default 5)")
    print(f"    {'help':20s} - Show this help")
    print(f"    {'quit':20s} - Disconnect and exit")
    print()


def recv_and_print(client, label=None):
    """Receive one message, decode and print it."""
    try:
        plaintext = client.recv()
        decode_and_print(plaintext, message_type="MDTResponse", label=label or "Response")
        return plaintext
    except MDTError as e:
        print(f"  Recv error: {e}")
        return None


def recv_all_and_print(client, label="Response"):
    """Receive all pending messages until timeout, decode and print each."""
    responses = client.recv_all()
    for i, pt in enumerate(responses, 1):
        decode_and_print(pt, message_type="MDTResponse",
                         label=f"{label} {i}/{len(responses)}" if len(responses) > 1
                         else label)
    if not responses:
        print("  No response received (timeout)")
    return responses


def main():
    parser = argparse.ArgumentParser(description="MDT VisuControl Object Server client")
    parser.add_argument("host", help="Server IP address")
    parser.add_argument("port", nargs="?", type=int, default=12005, help="Server port (default: 12005)")
    parser.add_argument("password", nargs="?", default="Admin4KNX", help="Password (default: Admin4KNX)")
    parser.add_argument("--timeout", type=float, default=5.0, help="Socket timeout in seconds")
    parser.add_argument("--no-interactive", action="store_true", help="Exit after handshake")
    args = parser.parse_args()

    client = MDTClient(timeout=args.timeout)

    # Connect and authenticate
    print(f"Connecting to {args.host}:{args.port}...")
    try:
        client.connect(args.host, args.port, args.password)
    except MDTAuthError as e:
        print(f"Authentication failed: {e}")
        sys.exit(1)
    except MDTError as e:
        print(f"Connection error: {e}")
        sys.exit(1)

    print("Connected and authenticated!")
    client.print_info()

    if args.no_interactive:
        # Just send getdpts and print responses
        print("Sending GetDatapoints request...")
        payload, desc = KNOWN_REQUESTS["getdpts"]
        client.send(payload)
        print(f"  Sent: {desc}")

        # Receive all responses until timeout
        print("\nListening for responses...")
        recv_all_and_print(client, label="updateDpts")

        client.close()
        return

    # Interactive loop
    print_help()

    try:
        while True:
            try:
                line = input("mdt> ").strip()
            except EOFError:
                break

            if not line:
                continue

            parts = line.split(None, 1)
            cmd = parts[0].lower()

            if cmd in ("quit", "exit", "q"):
                break
            elif cmd == "help":
                print_help()
            elif cmd == "recv":
                recv_and_print(client)
            elif cmd == "listen":
                n = int(parts[1]) if len(parts) > 1 else 5
                print(f"Listening for up to {n} messages...")
                for i in range(n):
                    result = recv_and_print(client, label=f"Message {i+1}/{n}")
                    if result is None:
                        break
            elif cmd == "hex":
                if len(parts) < 2:
                    print("Usage: hex <hex_data>")
                    continue
                try:
                    data = bytes.fromhex(parts[1].replace(" ", ""))
                    client.send(data)
                    print(f"  Sent {len(data)}B: {data.hex()}")
                    recv_and_print(client)
                except ValueError:
                    print("Invalid hex data")
            elif cmd == "info":
                client.print_info()
            elif cmd == "view":
                try:
                    fetch_unified_view(client)
                except MDTError as e:
                    print(f"  Error: {e}")
            elif cmd == "set":
                if len(parts) < 2:
                    print("Usage: set <function_id> <field_name> <value>")
                    print("       set list    — list all settable functions")
                    continue
                args_str = parts[1].strip()
                if args_str.lower() == "list":
                    if not FUNCTION_REGISTRY:
                        print("  Discovering function types...")
                        discover_function_types(client)
                    print_function_list()
                    continue
                set_args = args_str.split()
                if len(set_args) < 3:
                    print("Usage: set <function_id> <field_name> <value>")
                    print("       set list    — list all settable functions")
                    continue
                try:
                    func_id = int(set_args[0])
                    field_name = set_args[1]
                    value_str = set_args[2]
                    set_datapoint(client, func_id, field_name, value_str)
                except ValueError:
                    print("Invalid function ID (must be integer)")
                except MDTError as e:
                    print(f"  Error: {e}")
            elif cmd == "ts":
                if len(parts) < 2:
                    print("Usage: ts <function_id> [channel_no]")
                    print("  ts <id>       — show time switch channel overview")
                    print("  ts <id> <ch>  — show full channel configuration")
                    continue
                try:
                    ts_args = parts[1].split()
                    func_id = int(ts_args[0])
                    if len(ts_args) >= 2:
                        channel_no = int(ts_args[1])
                        fetch_timeswitch_channel(client, func_id, channel_no)
                    else:
                        fetch_timeswitch_overview(client, func_id)
                except ValueError:
                    print("Invalid argument (must be integer)")
                except MDTError as e:
                    print(f"  Error: {e}")
            elif cmd == "graphs":
                time_range = None
                if len(parts) > 1 and parts[1].lower() in GRAPH_RANGES:
                    time_range = GRAPH_RANGES[parts[1].lower()]
                fetch_all_graphs(client, time_range=time_range)
            elif cmd == "graph":
                if len(parts) < 2:
                    print("Usage: graph <function_id> [range]")
                    print("  Ranges: day, week, month, year")
                    discover_graph_functions(client)
                    print("  Known graph functions:")
                    for fid, fname in sorted(GRAPH_FUNCTIONS.items()):
                        print(f"    {fid}: {fname}")
                    continue
                try:
                    args_list = parts[1].split()
                    func_id = int(args_list[0])
                    time_range = None
                    if len(args_list) > 1 and args_list[1].lower() in GRAPH_RANGES:
                        time_range = GRAPH_RANGES[args_list[1].lower()]
                    client.drain()
                    if not GRAPH_FUNCTIONS:
                        discover_graph_functions(client)
                    fetch_graph(client, func_id, time_range=time_range)
                except ValueError:
                    print("Invalid function ID")
                except MDTError as e:
                    print(f"  Error: {e}")
            elif cmd in PAGINATED:
                drained = client.drain()
                if drained:
                    print(f"  (drained {drained} stale frames)")
                fetch_all_pages(client, cmd)
            elif cmd == "getdpts":
                drained = client.drain()
                if drained:
                    print(f"  (drained {drained} stale frames)")
                payload, desc = KNOWN_REQUESTS[cmd]
                client.send(payload)
                print(f"  Sent: {desc}")
                recv_all_and_print(client, label="updateDpts")
            elif cmd in KNOWN_REQUESTS:
                drained = client.drain()
                if drained:
                    print(f"  (drained {drained} stale frames)")
                payload, desc = KNOWN_REQUESTS[cmd]
                client.send(payload)
                print(f"  Sent: {desc}")
                recv_and_print(client)
            else:
                print(f"Unknown command: {cmd}")
                print_help()

    except KeyboardInterrupt:
        print()
    finally:
        print("Disconnecting...")
        client.close()


if __name__ == "__main__":
    main()
