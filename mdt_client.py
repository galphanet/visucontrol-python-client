#!/usr/bin/env python3
"""MDT VisuControl Object Server client library.

Protocol: ChaCha20-Poly1305 AEAD over TCP frames.
Frame format: [2B total_len BE][2B seq BE][payload]
Key: SHA-256(UTF-8(password))
Nonce: salt[8B] + counter_LE32[4B]  (per-direction)
AAD: 4-byte frame header
"""

import hashlib
import os
import socket
import struct
import threading

from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from protobuf_decoder import decode_protobuf, pretty_print, MDT_FIELD_NAMES


class MDTError(Exception):
    pass


class MDTAuthError(MDTError):
    pass


class MDTClient:
    DEFAULT_PORT = 12005
    POLY1305_TAG_SIZE = 16
    KEY_HANDSHAKE_C2S = b"\x0a\x00"
    KEY_HANDSHAKE_S2C = b"\x4a\x00"

    KEEPALIVE_INTERVAL = 3.0  # seconds between keepalives

    def __init__(self, timeout=5.0):
        self.timeout = timeout
        self.sock = None
        self.key = None
        self.cipher = None
        self.client_nonce = None  # 8-byte salt
        self.server_nonce = None  # 8-byte salt
        self.c2s_counter = 0
        self.s2c_counter = 0
        self.seq = 0
        self.info_response = None  # Raw decoded protobuf fields
        self._lock = threading.Lock()
        self._keepalive_timer = None

    # -- Connection lifecycle --

    def connect(self, host, port=None, password="Admin4KNX"):
        """Full session setup: TCP connect, info exchange, key handshake."""
        if port is None:
            port = self.DEFAULT_PORT

        self.key = hashlib.sha256(password.encode("utf-8")).digest()
        self.cipher = ChaCha20Poly1305(self.key)
        self.client_nonce = os.urandom(8)
        self.c2s_counter = 0
        self.s2c_counter = 0
        self.seq = 0

        # TCP connect
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        try:
            self.sock.connect((host, port))
        except (socket.timeout, OSError) as e:
            raise MDTError(f"TCP connect failed: {e}") from e

        # Info exchange
        self._send_info_request()
        self._recv_info_response()

        # Key handshake (this is authentication)
        self._key_handshake()

        # Start keepalive timer to prevent server idle timeout
        self._start_keepalive()

    def close(self):
        """Close the connection."""
        self._stop_keepalive()
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    # -- Public send/recv --

    def send(self, plaintext):
        """Encrypt and send a message. Auto-increments seq and c2s counter."""
        with self._lock:
            self._reset_keepalive()
            self.seq += 1
            # total_len = 4 (header) + plaintext_len + 16 (Poly1305 tag)
            total_len = 4 + len(plaintext) + self.POLY1305_TAG_SIZE
            header = struct.pack(">HH", total_len, self.seq)
            nonce = self._c2s_nonce()
            ciphertext = self.cipher.encrypt(nonce, plaintext, header)
            self._send_raw(header + ciphertext)

    def recv(self, skip_keepalive=True):
        """Receive and decrypt a message. Returns plaintext bytes.

        If skip_keepalive is True, silently consumes keepalive responses
        (from our background keepalive timer) and returns the next real message.
        """
        while True:
            with self._lock:
                pass  # ensure no concurrent send
            frame = self._recv_frame()
            if frame is None:
                raise MDTError("Connection closed by server")

            header = frame[:4]
            ciphertext = frame[4:]
            with self._lock:
                nonce = self._s2c_nonce()

            try:
                plaintext = self.cipher.decrypt(nonce, ciphertext, header)
            except Exception as e:
                raise MDTError(f"Decryption failed: {e}") from e

            # Skip keepalive responses (MDTResponse field 9 = tag 0x4a, empty)
            if skip_keepalive and plaintext == b"\x4a\x00":
                continue

            return plaintext

    def recv_all(self, read_timeout=1.0):
        """Receive and decrypt messages until timeout. Returns list of plaintexts.

        Pauses keepalives during the read to avoid infinite loops, and uses a
        shorter timeout to detect end of response stream.
        """
        self._stop_keepalive()
        old_timeout = self.sock.gettimeout()
        self.sock.settimeout(read_timeout)
        results = []
        try:
            while True:
                try:
                    pt = self.recv(skip_keepalive=True)
                    results.append(pt)
                except MDTError:
                    break
        finally:
            self.sock.settimeout(old_timeout)
            self._start_keepalive()
        return results

    def drain(self):
        """Drain any pending responses from the socket (non-blocking).

        Call this before sending a new request to clear stale responses.
        """
        old_timeout = self.sock.gettimeout()
        self.sock.settimeout(0.1)
        count = 0
        while True:
            try:
                frame = self._recv_frame()
                if frame is None:
                    break
                header = frame[:4]
                ciphertext = frame[4:]
                with self._lock:
                    nonce = self._s2c_nonce()
                try:
                    self.cipher.decrypt(nonce, ciphertext, header)
                except Exception:
                    pass
                count += 1
            except (MDTError, OSError):
                break
        self.sock.settimeout(old_timeout)
        return count

    # -- Info exchange --

    def _send_info_request(self):
        """Send InformationRequest wrapped in MDTRequest.

        Wire format from PCAP: MDTRequest { field2: InformationRequest { field1: salt, field2: 0 } }
        InformationRequest: 0a 08 <8B nonce> 10 00
        MDTRequest wrapper:  12 <len> <InformationRequest bytes>
        """
        # InformationRequest: field 1 (bytes) = client_nonce, field 2 (varint) = 0
        info_req = b"\x0a\x08" + self.client_nonce + b"\x10\x00"
        # Wrap in MDTRequest field 2 (tag 0x12, length-delimited)
        payload = b"\x12" + bytes([len(info_req)]) + info_req
        total_len = 4 + len(payload)
        frame = struct.pack(">HH", total_len, 0) + payload
        self._send_raw(frame)

    def _recv_info_response(self):
        """Receive and parse InformationResponse. Extracts server_nonce."""
        frame = self._recv_frame()
        if frame is None:
            raise MDTError("No InformationResponse received")

        payload = frame[4:]

        # The response may be wrapped: if first byte indicates an outer wrapper
        # (field 2, wire type 2 = tag 0x12), unwrap it
        inner = payload
        if len(payload) > 2 and payload[0] == 0x12:
            offset = 1
            length, offset = self._decode_varint(payload, offset)
            inner = payload[offset : offset + length]

        # Parse protobuf fields for display/info
        self.info_response = decode_protobuf(inner)

        # Extract server nonce (salt) from field 10 by manually scanning the raw bytes.
        # We can't rely on the generic decoder because it may misinterpret
        # 8 random bytes as a nested protobuf message.
        self.server_nonce = self._extract_bytes_field(inner, field_number=10)

        if self.server_nonce is None:
            # Debug: show what we got
            import sys
            print(f"DEBUG: raw payload ({len(payload)}B): {payload.hex()}", file=sys.stderr)
            print(f"DEBUG: inner ({len(inner)}B): {inner.hex()}", file=sys.stderr)
            print(f"DEBUG: decoded fields: {self.info_response}", file=sys.stderr)
            raise MDTError("Could not extract server nonce from InformationResponse")

    def parse_info_response(self):
        """Return a dict of parsed InformationResponse fields."""
        if not self.info_response:
            return {}
        result = {}
        names = MDT_FIELD_NAMES.get("InformationResponse", {})
        for entry in self.info_response:
            fn, value, vtype = entry[0], entry[1], entry[2]
            name = names.get(fn, f"field_{fn}")
            if vtype == "bytes":
                result[name] = value.hex()
            else:
                result[name] = value
        return result

    def print_info(self):
        """Pretty-print the InformationResponse."""
        print("=== InformationResponse ===")
        print(
            pretty_print(
                self.info_response,
                field_names=MDT_FIELD_NAMES.get("InformationResponse"),
            )
        )
        print()

    # -- Key handshake --

    def _key_handshake(self):
        """Perform key handshake (authentication). Counter 0 for both directions."""
        # Encrypt and send C2S handshake
        nonce = self._c2s_nonce()  # counter=0
        header = struct.pack(">HH", 0, 0)  # placeholder
        total_len = 4 + len(self.KEY_HANDSHAKE_C2S) + self.POLY1305_TAG_SIZE
        header = struct.pack(">HH", total_len, 0)
        ciphertext = self.cipher.encrypt(nonce, self.KEY_HANDSHAKE_C2S, header)
        self._send_raw(header + ciphertext)

        # Receive S2C handshake response
        try:
            frame = self._recv_frame()
        except ConnectionResetError:
            raise MDTAuthError("Authentication failed (wrong password — connection reset)")
        except socket.timeout:
            raise MDTAuthError("Authentication failed (no handshake response)")

        if frame is None:
            raise MDTAuthError("Authentication failed (connection closed)")

        s2c_header = frame[:4]
        s2c_ciphertext = frame[4:]
        s2c_nonce = self._s2c_nonce()  # counter=0

        try:
            plaintext = self.cipher.decrypt(s2c_nonce, s2c_ciphertext, s2c_header)
        except Exception:
            raise MDTAuthError("Authentication failed (could not decrypt handshake response)")

        if plaintext != self.KEY_HANDSHAKE_S2C:
            raise MDTAuthError(
                f"Unexpected handshake response: {plaintext.hex()} (expected {self.KEY_HANDSHAKE_S2C.hex()})"
            )

    # -- Keepalive --

    def _send_keepalive(self):
        """Send a keepalive message to prevent server idle timeout."""
        with self._lock:
            if self.sock is None:
                return
            try:
                self.seq += 1
                payload = b"\x0a\x00"  # MDTRequest field 1, empty (KeepAlive)
                total_len = 4 + len(payload) + self.POLY1305_TAG_SIZE
                header = struct.pack(">HH", total_len, self.seq)
                nonce = self._c2s_nonce()
                ciphertext = self.cipher.encrypt(nonce, payload, header)
                self._send_raw(header + ciphertext)
            except MDTError:
                return  # Connection dead, don't reschedule
            self._schedule_keepalive()

    def _schedule_keepalive(self):
        """Schedule the next keepalive (must be called with _lock held or from timer)."""
        self._keepalive_timer = threading.Timer(self.KEEPALIVE_INTERVAL, self._send_keepalive)
        self._keepalive_timer.daemon = True
        self._keepalive_timer.start()

    def _start_keepalive(self):
        """Start the keepalive timer."""
        self._schedule_keepalive()

    def _stop_keepalive(self):
        """Stop the keepalive timer."""
        if self._keepalive_timer:
            self._keepalive_timer.cancel()
            self._keepalive_timer = None

    def _reset_keepalive(self):
        """Reset the keepalive timer (called when sending a real message)."""
        self._stop_keepalive()
        self._schedule_keepalive()

    # -- Nonce management --

    def _c2s_nonce(self):
        """Build 12-byte C→S nonce and increment counter."""
        nonce = self.client_nonce + struct.pack("<I", self.c2s_counter)
        self.c2s_counter += 1
        return nonce

    def _s2c_nonce(self):
        """Build 12-byte S→C nonce and increment counter."""
        nonce = self.server_nonce + struct.pack("<I", self.s2c_counter)
        self.s2c_counter += 1
        return nonce

    # -- Low-level I/O --

    def _send_raw(self, data):
        """Send raw bytes over the socket."""
        try:
            self.sock.sendall(data)
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            raise MDTError(f"Send failed: {e}") from e

    def _recv_exact(self, n):
        """Receive exactly n bytes."""
        data = b""
        while len(data) < n:
            try:
                chunk = self.sock.recv(n - len(data))
            except socket.timeout:
                return None
            except ConnectionResetError:
                raise
            if not chunk:
                return None
            data += chunk
        return data

    def _recv_frame(self):
        """Receive one framed message. Returns full frame (header + payload)."""
        header = self._recv_exact(4)
        if header is None:
            return None
        total_len = struct.unpack(">H", header[:2])[0]
        if total_len < 4:
            raise MDTError(f"Invalid frame: total_len={total_len}")
        remaining = total_len - 4
        if remaining == 0:
            return header
        payload = self._recv_exact(remaining)
        if payload is None:
            raise MDTError("Truncated frame payload")
        return header + payload

    @staticmethod
    def _extract_bytes_field(data, field_number):
        """Extract a length-delimited field from raw protobuf bytes.

        Manually walks the wire format to find the field, avoiding the
        heuristic-based generic decoder which can misinterpret random bytes
        as nested messages.
        """
        offset = 0
        while offset < len(data):
            # Decode tag
            tag_start = offset
            tag = 0
            shift = 0
            while offset < len(data):
                b = data[offset]
                offset += 1
                tag |= (b & 0x7F) << shift
                shift += 7
                if not (b & 0x80):
                    break
            else:
                return None

            fn = tag >> 3
            wt = tag & 0x7

            if wt == 0:  # varint - skip
                while offset < len(data) and data[offset] & 0x80:
                    offset += 1
                offset += 1  # final byte
            elif wt == 1:  # 64-bit fixed
                offset += 8
            elif wt == 2:  # length-delimited
                length = 0
                shift = 0
                while offset < len(data):
                    b = data[offset]
                    offset += 1
                    length |= (b & 0x7F) << shift
                    shift += 7
                    if not (b & 0x80):
                        break
                if fn == field_number:
                    return data[offset : offset + length]
                offset += length
            elif wt == 5:  # 32-bit fixed
                offset += 4
            else:
                return None  # unknown wire type
        return None

    @staticmethod
    def _decode_varint(data, offset):
        """Decode a protobuf varint."""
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

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
