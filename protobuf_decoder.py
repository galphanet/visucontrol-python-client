#!/usr/bin/env python3
"""Generic protobuf wire format decoder with MDT field name mappings."""

import struct

# Known MDT field name mappings (extracted from decompiled Dart protobuf BuilderInfo)
# Values can be:
#   "name"                  - just a display name
#   ("name", "ChildType")   - display name + child message type for nested fields
MDT_FIELD_NAMES = {
    # ── Top-level request/response wrappers ──────────────────────────
    "MDTRequest": {
        1: ("keepAlive", "KeepAlive"),
        2: ("info", "InformationRequest"),
        3: ("rooms", "RoomsRequest"),
        4: ("functionTypes", "FunctionTypesRequest"),
        5: ("webcams", "WebcamsRequest"),
        6: ("functions", "FunctionsRequest"),
        7: ("getDpts", "GetDatapointsRequest"),
        8: ("setDpts", "SetDatapointsRequest"),
        9: ("timeSwitchOverview", "TimeSwitchOverviewReq"),
        10: ("timeSwitch", "TimeSwitchRequest"),
        11: ("graph", "GraphRequest"),
    },
    "MDTResponse": {
        1: ("updateDpts", "UpdateDatapoints"),
        2: ("info", "InformationResponse"),
        3: ("rooms", "RoomsResponse"),
        4: ("functionTypes", "FunctionTypesResponse"),
        5: ("webcams", "WebcamsResponse"),
        6: ("functions", "FunctionsResponse"),
        7: ("timeSwitchOverview", "TimeSwitchOverviewRes"),
        8: ("timeSwitch", "TimeSwitchResponse"),
        9: ("keepAliveResponse", "KeepAliveResponse"),
        10: ("graph", "GraphResponse"),
        15: "result",
    },

    # ── KeepAlive ────────────────────────────────────────────────────
    "KeepAlive": {
        1: "ping",
    },
    "KeepAliveResponse": {
        1: "pong",
    },

    # ── Information ──────────────────────────────────────────────────
    "InformationRequest": {
        1: "salt",
        2: "role",
        3: "protocolVersion",
    },
    "InformationResponse": {
        1: "serialNumber",
        2: "timeSinceReset",
        3: "firmwareVersion",
        4: "hardwareVersion",
        5: "busConnected",
        6: "programmingMode",
        7: "protocolVersion",
        8: "checksum",
        9: "passwordType",
        10: "salt",
        11: "logoId",
    },

    # ── Rooms ────────────────────────────────────────────────────────
    "RoomsResponse": {
        1: ("rooms", "RoomsResponse_Room"),
        2: "nextRoomId",
    },
    "RoomsResponse_Room": {
        1: "id",
        2: "label",
    },

    # ── Function Types ───────────────────────────────────────────────
    "FunctionTypesResponse": {
        1: ("functionTypes", "FunctionTypesResponse_FunctionType"),
    },
    "FunctionTypesResponse_FunctionType": {
        1: "id",
        2: "label",
        3: "symbolId",
    },

    # ── Rooms ── (request)
    "RoomsRequest": {
        1: "firstRoomId",
    },

    # ── Function Types ── (request)
    "FunctionTypesRequest": {
        1: "firstFunctionTypeId",
    },

    # ── Functions ────────────────────────────────────────────────────
    "FunctionsRequest": {
        1: "firstFunctionId",
    },
    "FunctionsResponse": {
        1: ("functions", "Function"),
        2: "nextFunctionId",
    },
    "Function": {
        1: "id",
        2: "label",
        3: "roomId",
        4: "functionTypeId",
        5: "startpage",
        6: "userAllowed",
        20: ("switchDouble", "PropertiesSwitchDouble"),
        21: ("switchSingle", "PropertiesSwitchSingle"),
        22: ("sliderDefault", "PropertiesSliderDefault"),
        23: ("sliderDouble", "PropertiesSliderDouble"),
        24: ("symbolDefault", "PropertiesSymbolDefault"),
        25: ("symbolDouble", "PropertiesSymbolDouble"),
        26: ("upDown", "PropertiesUpDown"),
        27: ("dimmerRgb", "PropertiesDimmerRgb"),
        28: ("dimmerHsv", "PropertiesDimmerHsv"),
        29: ("inputValue", "PropertiesInputValue"),
        30: ("inputFixed", "PropertiesInputFixed"),
        31: ("inputColourFixed", "PropertiesInputColourFixed"),
        32: ("inputColour", "PropertiesInputColour"),
        33: ("scene", "PropertiesScene"),
        34: ("multimedia", "PropertiesMultimedia"),
        35: ("statusDefault", "PropertiesStatusDefault"),
        36: ("statusValue", "PropertiesStatusValue"),
        37: ("statusColour", "PropertiesStatusColour"),
        38: ("roomTemperature", "PropertiesRoomTemperature"),
        39: ("weather", "PropertiesWeather"),
        40: ("timeSwitch", "PropertiesTimeSwitch"),
        41: ("graph", "PropertiesGraph"),
        42: ("tunableWhite", "PropertiesTunableWhite"),
        43: ("statusMultiple", "PropertiesStatusMultiple"),
    },

    # ── Datapoints (get/update) ──────────────────────────────────────
    "GetDatapointsRequest": {
        1: "functionIds",
    },
    "UpdateDatapoints": {
        1: ("functions", "UpdateDatapoints_Function"),
    },
    "UpdateDatapoints_Function": {
        1: "id",
        20: ("switchDouble", "DptsSwitchDouble"),
        21: ("switchSingle", "DptsSwitchSingle"),
        22: ("sliderDefault", "DptsSliderDefault"),
        23: ("sliderDouble", "DptsSliderDouble"),
        24: ("symbolDefault", "DptsSymbolDefault"),
        25: ("symbolDouble", "DptsSymbolDouble"),
        26: ("upDown", "DptsUpDown"),
        27: ("dimmerRgb", "DptsDimmerRgb"),
        28: ("dimmerHsv", "DptsDimmerHsv"),
        29: ("inputValue", "DptsInputValue"),
        30: ("inputFixed", "DptsInputFixed"),
        31: ("inputColourFixed", "DptsInputColourFixed"),
        32: ("inputColour", "DptsInputColour"),
        33: ("scene", "DptsScene"),
        34: ("multimedia", "DptsMultimedia"),
        35: ("statusDefault", "DptsStatusDefault"),
        36: ("statusValue", "DptsStatusValue"),
        37: ("statusColour", "DptsStatusColour"),
        38: ("roomTemperature", "DptsRoomTemperature"),
        39: ("weather", "DptsWeather"),
        40: ("timeSwitch", "DptsTimeSwitch"),
        41: ("graph", "DptsGraph"),
        42: ("tunableWhite", "DptsTunableWhite"),
        43: ("statusMultiple", "DptsStatusMultiple"),
    },

    # ── SetDatapointsRequest ─────────────────────────────────────────
    "SetDatapointsRequest": {
        1: "functionId",
        20: ("switchDouble", "DptsSwitchDouble"),
        21: ("switchSingle", "DptsSwitchSingle"),
        22: ("sliderDefault", "DptsSliderDefault"),
        23: ("sliderDouble", "DptsSliderDouble"),
        24: ("symbolDefault", "DptsSymbolDefault"),
        25: ("symbolDouble", "DptsSymbolDouble"),
        26: ("upDown", "DptsUpDown"),
        27: ("dimmerRgb", "DptsDimmerRgb"),
        28: ("dimmerHsv", "DptsDimmerHsv"),
        29: ("inputValue", "DptsInputValue"),
        30: ("inputFixed", "DptsInputFixed"),
        31: ("inputColourFixed", "DptsInputColourFixed"),
        32: ("inputColour", "DptsInputColour"),
        33: ("scene", "DptsScene"),
        34: ("multimedia", "DptsMultimedia"),
        35: ("statusDefault", "DptsStatusDefault"),
        36: ("statusValue", "DptsStatusValue"),
        37: ("statusColour", "DptsStatusColour"),
        38: ("roomTemperature", "DptsRoomTemperature"),
        39: ("weather", "DptsWeather"),
        40: ("timeSwitch", "DptsTimeSwitch"),
        41: ("graph", "DptsGraph"),
        42: ("tunableWhite", "DptsTunableWhite"),
        43: ("statusMultiple", "DptsStatusMultiple"),
    },

    # ── Properties (static config per function type) ─────────────────
    "PropertiesSwitchDouble": {
        1: "iconOnId",
        2: "iconOffId",
        3: "textOnId",
        4: "textOffId",
    },
    "PropertiesSwitchSingle": {
        1: "iconOnId",
        2: "iconOffId",
        3: "textOnId",
        4: "textOffId",
        5: "toggle",
    },
    "PropertiesSliderDefault": {
        1: "iconLeftId",
        2: "iconRightId",
        3: "longKeypress",
        4: "longKeypressReleased",
    },
    "PropertiesSliderDouble": {
        1: "iconLeftId1",
        2: "iconRightId1",
        3: "longKeypress1",
        4: "iconLeftId2",
        5: "iconRightId2",
        6: "longKeypress2",
    },
    "PropertiesSymbolDefault": {
        1: "iconLeftId",
        2: "iconRightId",
        3: "longKeypress",
        4: "longKeypressReleased",
        5: "flashIconLongKeypress",
        6: "iconType",
        7: "iconProgress",
    },
    "PropertiesSymbolDouble": {
        1: ("prop1", "PropertiesSymbolDefault"),
        2: ("prop2", "PropertiesSymbolDefault"),
    },
    "PropertiesUpDown": {
        1: "iconLeftId",
        2: "iconRightId",
        3: "longKeypress",
        4: "longKeypressReleased",
    },
    "PropertiesDimmerRgb": {
        1: "iconOnId",
        2: "iconOffId",
    },
    "PropertiesDimmerHsv": {
        1: "iconOnId",
        2: "iconOffId",
    },
    "PropertiesInputValue": {
        1: "inputType",
        2: "iconSubmitId",
        3: "minUint",
        4: "minInt",
        5: "minFloating",
        6: "minString",
        7: "maxUint",
        8: "maxInt",
        9: "maxFloating",
    },
    "PropertiesInputFixed": {
        1: "iconSubmitId",
    },
    "PropertiesInputColourFixed": {
        1: "iconSubmitId",
        2: "red",
        3: "green",
        4: "blue",
    },
    "PropertiesInputColour": {},
    "PropertiesScene": {
        1: "iconId",
        2: "buttonTextId",
        3: "longKeypress",
    },
    "PropertiesMultimedia": {
        1: "multimediaType",
    },
    "PropertiesStatusDefault": {
        1: "iconOnId",
        2: "iconOffId",
        3: "textOnId",
        4: "textOffId",
    },
    "PropertiesStatusValue": {
        1: "statusType",
        2: "unit",
        3: "decimalPlaces",
    },
    "PropertiesStatusColour": {},
    "PropertiesStatusMultiple": {
        1: "status",
    },
    "PropertiesRoomTemperature": {
        1: "heatingType",
    },
    "PropertiesWeather": {
        1: "unitTemperature",
        2: "unitWindSpeed",
        3: "unitBrightness",
    },
    "PropertiesTunableWhite": {},
    "PropertiesGraph": {
        1: "style",
        2: "unit",
        3: "decimalPlaces",
        4: "minUint",
        5: "minInt",
        6: "minFloating",
        7: "maxUint",
        8: "maxInt",
        9: "maxFloating",
    },
    "PropertiesTimeSwitch": {},

    # ── Datapoint values (runtime state) ─────────────────────────────
    "DptsSwitchDouble": {
        1: "onOff",
    },
    "DptsSwitchSingle": {
        1: "onOff",
        2: "button",
    },
    "DptsSliderDefault": {
        1: "pressedLeftShort",
        2: "pressedRightShort",
        3: "pressedLeftLong",
        4: "pressedRightLong",
        5: "releasedLeftLong",
        6: "releasedRightLong",
        7: "sliderValue",
    },
    "DptsSliderDouble": {
        1: "pressedLeftShort1",
        2: "pressedRightShort1",
        3: "pressedLeftLong1",
        4: "pressedRightLong1",
        5: "sliderValue1",
        6: "pressedLeftShort2",
        7: "pressedRightShort2",
        8: "pressedLeftLong2",
        9: "pressedRightLong2",
        10: "sliderValue2",
    },
    "DptsSymbolDefault": {
        1: "pressedLeftShort",
        2: "pressedRightShort",
        3: "pressedLeftLong",
        4: "pressedRightLong",
        5: "releasedLeftLong",
        6: "releasedRightLong",
        7: "symbolValue",
    },
    "DptsSymbolDouble": {
        1: ("dpts1", "DptsSymbolDefault"),
        2: ("dpts2", "DptsSymbolDefault"),
    },
    "DptsUpDown": {
        1: "pressedLeftShort",
        2: "pressedRightShort",
        3: "pressedLeftLong",
        4: "pressedRightLong",
        5: "releasedLeftLong",
        6: "releasedRightLong",
    },
    "DptsDimmerRgb": {
        1: "red",
        2: "green",
        3: "blue",
        4: "onOffStatus",
        5: "onOffToggle",
    },
    "DptsDimmerHsv": {
        1: "hue",
        2: "saturation",
        3: "value",
        4: "onOffStatus",
        5: "onOffToggle",
    },
    "DptsInputValue": {
        1: "inputUint",
        2: "inputInt",
        3: "inputFloating",
        4: "inputString",
    },
    "DptsInputFixed": {
        1: "sendValue",
    },
    "DptsInputColourFixed": {
        1: "sendColour",
    },
    "DptsInputColour": {
        1: "red",
        2: "green",
        3: "blue",
    },
    "DptsScene": {
        1: "pressedShort",
        2: "pressedLong",
    },
    "DptsMultimedia": {
        1: "play",
        2: "pause",
        3: "stop",
        4: "titelNext",
        5: "titelPrev",
        6: "volumeUp",
        7: "volumeDown",
    },
    "DptsStatusDefault": {
        1: "onOff",
    },
    "DptsStatusValue": {
        1: "statusUint",
        2: "statusInt",
        3: "statusFloating",
        4: "statusString",
    },
    "DptsStatusColour": {
        1: "red",
        2: "green",
        3: "blue",
    },
    "DptsStatusMultiple": {
        1: "value",
    },
    "DptsRoomTemperature": {
        1: "actualTemperature",
        2: "setpointTemperature",
        3: "setpointTemperatureUp",
        4: "setpointTemperatureDown",
        5: "heatingMode",
        6: "cooling",
        7: "frostAlarm",
    },
    "DptsWeather": {
        1: "temperature",
        2: "windSpeed",
        3: "brightness",
        4: "rainAlarm",
        5: "windAlarm",
    },
    "DptsTunableWhite": {
        1: "onOffStatus",
        2: "onOffToggle",
        3: "percentageTemperature",
        4: "percentageBrightness",
    },
    "DptsGraph": {},
    "DptsTimeSwitch": {},

    # ── Webcams ───────────────────────────────────────────────────────
    "WebcamsResponse": {
        1: ("webcams", "WebcamsResponse_Webcam"),
    },
    "WebcamsResponse_Webcam": {
        1: "url",
        2: "refreshTime",
    },

    # ── TimeSwitch ────────────────────────────────────────────────────
    "TimeSwitchOverviewReq": {
        1: "functionId",
    },
    "TimeSwitchOverviewRes": {
        1: "functionId",
        2: ("channel", "TimeSwitchOverviewRes_Channel"),
        3: "nextChannel",
    },
    "TimeSwitchOverviewRes_Channel": {
        1: "channelNo",
        2: "label",
    },
    "TimeSwitchRequest": {
        1: ("getChannel", "TimeSwitchRequest_GetChannel"),
        2: ("setChannel", "TimeSwitchRequest_SetChannel"),
    },
    "TimeSwitchRequest_GetChannel": {
        1: "functionId",
        2: "channelNo",
    },
    "TimeSwitchRequest_SetChannel": {
        1: "functionId",
        2: "channelNo",
        3: "dpt",
        4: ("slots", "TimeSwitchSlot"),
    },
    "TimeSwitchResponse": {
        1: ("getChannel", "TimeSwitchResponse_GetChannel"),
        2: ("setChannel", "TimeSwitchResponse_SetChannel"),
    },
    "TimeSwitchResponse_GetChannel": {
        1: "functionId",
        2: "channelNo",
        3: "dpt",
        4: ("slots", "TimeSwitchSlot"),
    },
    "TimeSwitchResponse_SetChannel": {
        1: "functionId",
        2: "channelNo",
    },
    "TimeSwitchSlot": {
        1: "slotNo",
        2: "valueEditable",
        3: "weekdays",
        4: "hour",
        5: "minute",
        6: "timeMode",
        7: "astroMode",
        8: "rangeRnd",
        9: "offset",
        20: ("onOff", "TimeSwitchSlot_OnOff"),
        21: ("itemList", "TimeSwitchSlot_ItemList"),
        22: ("valueInt", "TimeSwitchSlot_ValueInt"),
        23: ("valueFloat", "TimeSwitchSlot_ValueFloat"),
        24: ("shutter", "TimeSwitchSlot_Shutter"),
        25: ("onOffPercentage", "TimeSwitchSlot_OnOffPercentage"),
    },
    "TimeSwitchSlot_OnOff": {
        1: "onOffStatus",
        2: "channelNo",
        3: "labelOn",
        4: "hour",
        5: "labelOff",
    },
    "TimeSwitchSlot_OnOffPercentage": {
        1: "onOffStatus",
        2: "channelNo",
        3: "labelOn",
        4: "labelOff",
        5: "percentage",
    },
    "TimeSwitchSlot_ItemList": {
        1: "item",
        2: "selectedItem",
    },
    "TimeSwitchSlot_ValueInt": {
        1: "valueUnsigned",
        2: "valueSigned",
        3: "minUnsigned",
        4: "minSigned",
        5: "maxUnsigned",
        6: "maxSigned",
        7: "unit",
    },
    "TimeSwitchSlot_ValueFloat": {
        1: "value",
        2: "min",
        3: "max",
        4: "unit",
        5: "decimalPlaces",
    },
    "TimeSwitchSlot_Shutter": {
        1: "type",
        2: "slats",
        3: "percentage",
        4: "open",
        5: "close",
    },

    # ── Graph ────────────────────────────────────────────────────────
    "GraphRequest": {
        1: "functionId",
        2: "page",
        3: "offsetFirst",
    },
    "GraphResponse": {
        1: ("values", "GraphValue"),
        2: "functionId",
        3: "page",
        4: "lastPage",
        5: "offsetNext",
        6: "scope",
        7: "barCount",
    },
    "GraphValue": {
        1: "timestamp",
        2: "valueUnsigned",
        3: "valueSigned",
        4: "valueFloating",
    },
}


def decode_varint(data, offset):
    """Decode a varint from data at offset. Returns (value, new_offset)."""
    value = 0
    shift = 0
    while offset < len(data):
        b = data[offset]
        offset += 1
        value |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            return value, offset
    raise ValueError("Truncated varint")


def decode_signed_varint(value):
    """Decode a zigzag-encoded signed varint."""
    return (value >> 1) ^ -(value & 1)


def decode_protobuf(data, depth=0, max_depth=8):
    """Decode protobuf wire format into a list of (field_number, wire_type, value) tuples.

    For wire type 2 (length-delimited), attempts recursive decoding as a nested message.
    Returns list of tuples: (field_number, value, value_type)
    where value_type is 'varint', 'fixed64', 'bytes', 'message', 'string', 'fixed32'.
    """
    fields = []
    offset = 0

    while offset < len(data):
        try:
            tag, offset = decode_varint(data, offset)
        except ValueError:
            break

        field_number = tag >> 3
        wire_type = tag & 0x7

        if field_number == 0:
            break

        if wire_type == 0:  # Varint
            try:
                value, offset = decode_varint(data, offset)
                fields.append((field_number, value, "varint"))
            except ValueError:
                break

        elif wire_type == 1:  # 64-bit fixed
            if offset + 8 > len(data):
                break
            value = struct.unpack_from("<Q", data, offset)[0]
            offset += 8
            fields.append((field_number, value, "fixed64"))

        elif wire_type == 2:  # Length-delimited
            try:
                length, offset = decode_varint(data, offset)
            except ValueError:
                break
            if offset + length > len(data):
                break
            chunk = data[offset : offset + length]
            offset += length

            # Try to decode as nested protobuf message
            nested = None
            if depth < max_depth and len(chunk) > 0:
                try:
                    nested = decode_protobuf(chunk, depth + 1, max_depth)
                    # Validate: nested decoding should consume all bytes and produce valid fields
                    if not nested or not _looks_like_protobuf(nested, chunk):
                        nested = None
                except Exception:
                    nested = None

            if nested is not None:
                # Store as message but keep raw bytes for schema-aware re-interpretation
                fields.append((field_number, nested, "message", chunk))
            else:
                # Try as UTF-8 string
                try:
                    text = chunk.decode("utf-8")
                    if all(c.isprintable() or c in "\n\r\t" for c in text):
                        fields.append((field_number, text, "string"))
                    else:
                        fields.append((field_number, chunk, "bytes"))
                except UnicodeDecodeError:
                    fields.append((field_number, chunk, "bytes"))

        elif wire_type == 5:  # 32-bit fixed
            if offset + 4 > len(data):
                break
            value = struct.unpack_from("<I", data, offset)[0]
            offset += 4
            fields.append((field_number, value, "fixed32"))

        else:
            # Unknown wire type (3, 4 are deprecated group start/end)
            break

    return fields


def _looks_like_protobuf(fields, raw_bytes):
    """Heuristic: does this look like a valid protobuf message?"""
    if not fields:
        return False
    # Check that field numbers are reasonable (1-536870911 per spec, but typically < 1000)
    for entry in fields:
        fn = entry[0]
        if fn < 1 or fn > 10000:
            return False
    # Re-encode to verify we consumed all bytes correctly
    # Simple heuristic: at least one field, no absurdly large field numbers
    return True


def format_value(value, vtype, indent=0):
    """Format a single protobuf value for display."""
    if vtype == "varint":
        if value > 0xFFFFFFFF:
            return f"{value} (0x{value:x})"
        return str(value)
    elif vtype == "fixed64":
        f64 = struct.unpack("<d", struct.pack("<Q", value))[0]
        return f"{value} (0x{value:016x}, float={f64:.6g})"
    elif vtype == "fixed32":
        f32 = struct.unpack("<f", struct.pack("<I", value))[0]
        # Show float prominently if it looks like a real value (not a huge int)
        if abs(f32) < 1e6 and f32 != 0:
            return f"{f32:.4g} (0x{value:08x})"
        return f"{value} (0x{value:08x}, float={f32:.6g})"
    elif vtype == "string":
        return repr(value)
    elif vtype == "bytes":
        if len(value) <= 32:
            return value.hex()
        return f"{value[:32].hex()}... ({len(value)}B)"
    elif vtype == "message":
        return None  # Handled separately in pretty_print
    return repr(value)


def _resolve_field_name(field_names, fn):
    """Resolve a field name entry. Returns (display_name, child_type).

    field_names entries can be:
      "name"               -> ("name", None)
      ("name", "ChildType") -> ("name", "ChildType")
    """
    if not field_names or fn not in field_names:
        return None, None
    entry = field_names[fn]
    if isinstance(entry, tuple):
        return entry[0], entry[1]
    return entry, None


def _re_encode_fields(fields):
    """Re-encode decoded protobuf fields back to raw bytes (best effort)."""
    parts = []
    for fn, value, vtype in fields:
        tag = (fn << 3)
        if vtype == "varint":
            parts.append(encode_varint(tag | 0) + encode_varint(value))
        elif vtype == "fixed64":
            parts.append(encode_varint(tag | 1) + struct.pack("<Q", value))
        elif vtype == "fixed32":
            parts.append(encode_varint(tag | 5) + struct.pack("<I", value))
        elif vtype == "string":
            raw = value.encode("utf-8")
            parts.append(encode_varint(tag | 2) + encode_varint(len(raw)) + raw)
        elif vtype == "bytes":
            parts.append(encode_varint(tag | 2) + encode_varint(len(value)) + value)
        elif vtype == "message":
            raw = _re_encode_fields(value)
            parts.append(encode_varint(tag | 2) + encode_varint(len(raw)) + raw)
    return b"".join(parts)


def encode_varint(value):
    """Encode an integer as a protobuf varint."""
    result = []
    while value > 0x7F:
        result.append((value & 0x7F) | 0x80)
        value >>= 7
    result.append(value & 0x7F)
    return bytes(result)


def pretty_print(fields, indent=0, field_names=None):
    """Pretty-print decoded protobuf fields with hierarchical name resolution.

    Schema-aware: if field_names indicates a field is a scalar (name only, no
    child type), but the generic decoder parsed it as a nested "message",
    re-interpret the raw bytes as a string or bytes value.
    """
    lines = []
    prefix = "  " * indent
    for entry in fields:
        # Entries are (fn, value, vtype) or (fn, value, "message", raw_bytes)
        fn = entry[0]
        value = entry[1]
        vtype = entry[2]
        raw_bytes = entry[3] if len(entry) > 3 else None

        display_name, child_type = _resolve_field_name(field_names, fn)
        name = f" ({display_name})" if display_name else ""

        # Schema correction: if we know this field is a scalar (no child type)
        # but the decoder guessed "message", use original raw bytes and
        # try string interpretation instead.
        if vtype == "message" and display_name and child_type is None and raw_bytes is not None:
            try:
                text = raw_bytes.decode("utf-8")
                if all(c.isprintable() or c in "\n\r\t" for c in text):
                    vtype = "string"
                    value = text
                else:
                    vtype = "bytes"
                    value = raw_bytes
            except UnicodeDecodeError:
                vtype = "bytes"
                value = raw_bytes

        if vtype == "message":
            child_names = MDT_FIELD_NAMES.get(child_type) if child_type else None
            lines.append(f"{prefix}field {fn}{name}: {{")
            lines.append(pretty_print(value, indent + 1, field_names=child_names))
            lines.append(f"{prefix}}}")
        else:
            formatted = format_value(value, vtype, indent)
            lines.append(f"{prefix}field {fn}{name}: {formatted}")

    return "\n".join(lines)


def decode_and_print(data, message_type=None, label=None):
    """Decode protobuf bytes and print with optional field name mapping."""
    if label:
        print(f"--- {label} ({len(data)}B) ---")
    else:
        print(f"--- Protobuf ({len(data)}B) ---")

    fields = decode_protobuf(data)
    field_names = MDT_FIELD_NAMES.get(message_type) if message_type else None
    print(pretty_print(fields, field_names=field_names))
    print()
    return fields


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: protobuf_decoder.py <hex_data> [message_type]")
        print("Message types: MDTRequest, MDTResponse, InformationRequest, InformationResponse")
        print()
        print("Example: protobuf_decoder.py 0803100052080102030405060708 InformationRequest")
        sys.exit(1)

    hex_data = sys.argv[1].replace(" ", "").replace(":", "")
    msg_type = sys.argv[2] if len(sys.argv) > 2 else None

    data = bytes.fromhex(hex_data)
    decode_and_print(data, message_type=msg_type)
