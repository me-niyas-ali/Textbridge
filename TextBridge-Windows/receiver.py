"""WebSocket receiver for TextBridge (no GUI code here)."""

import asyncio
import hmac
import ipaddress
import json
import secrets
import socket
import threading
import time
from collections import OrderedDict

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

PORT = 8765
MAX_TEXT_BYTES = 100 * 1024
# JSON escaping can make a frame up to 6x larger than the text it carries.
MAX_FRAME_BYTES = MAX_TEXT_BYTES * 6 + 1024
AUTH_TIMEOUT = 10
MAX_PIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 60


def generate_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def local_ip() -> str:
    """IPv4 address of the adapter that holds the default route."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # UDP connect sends no packets
            ip = s.getsockname()[0]
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127.") and ipaddress.ip_address(ip).is_private:
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def is_local_peer(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


class Receiver:
    """Runs the server on its own thread.

    paste(text) -> (success, message) is called on a worker thread.
    on_event(name, value) is called from non-GUI threads; names are
    "started", "stopped", "error", "connected", "disconnected",
    "activity" and "received".
    """

    def __init__(self, pin, paste, on_event, port=PORT):
        self.pin = pin
        self.port = port
        self._paste = paste
        self._emit = on_event
        self._thread = None
        self._loop = None
        self._stop = None
        self._phone = None  # (websocket, host) of the authenticated phone
        self._failures = {}  # host -> (count, locked_until)
        self._results = OrderedDict()  # message_id -> successful send_result
        self._paste_lock = threading.Lock()
        self._pending = 0  # connections that have not authenticated yet

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.running:
            return
        self._loop = asyncio.new_event_loop()
        self._stop = asyncio.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        if not self.running:
            return
        try:
            self._loop.call_soon_threadsafe(self._stop.set)
        except RuntimeError:
            pass  # loop already closed
        self._thread.join(timeout=5)

    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except OSError as error:
            self._emit("error", f"Cannot open port {self.port}: {error.strerror or error}")
        finally:
            self._phone = None
            self._loop.close()
            self._emit("stopped", None)

    async def _serve(self):
        async with serve(
            self._handle,
            "0.0.0.0",
            self.port,
            max_size=MAX_FRAME_BYTES,
            origins=[None],  # refuse web pages: browsers always send Origin
            ping_interval=10,
            ping_timeout=10,
            close_timeout=2,
        ):
            self._emit("started", None)
            await self._stop.wait()

    async def _handle(self, ws):
        host = ws.remote_address[0]
        if not is_local_peer(host) or self._pending >= 8:
            await ws.close(1008, "not allowed")
            return
        try:
            self._pending += 1
            try:
                name = await self._authenticate(ws, host)
            finally:
                self._pending -= 1
            if name is None:
                return
            self._emit("connected", name)
            async for raw in ws:
                await self._on_message(ws, raw)
        except ConnectionClosed:
            pass
        finally:
            if self._phone and self._phone[0] is ws:
                self._phone = None
                self._emit("disconnected", None)

    async def _authenticate(self, ws, host):
        try:
            data = self._parse(await asyncio.wait_for(ws.recv(), AUTH_TIMEOUT))
        except asyncio.TimeoutError:
            await ws.close(1008, "authentication timeout")
            return None

        count, locked_until = self._failures.get(host, (0, 0.0))
        if time.monotonic() < locked_until:
            return await self._reject(ws, "locked")

        pin = data.get("pin") if data and data.get("type") == "auth" else None
        if not isinstance(pin, str) or not hmac.compare_digest(pin.encode(), self.pin.encode()):
            count += 1
            if count >= MAX_PIN_ATTEMPTS:
                self._failures[host] = (0, time.monotonic() + LOCKOUT_SECONDS)
            else:
                self._failures[host] = (count, 0.0)
            self._emit("activity", "Rejected a connection: wrong PIN")
            return await self._reject(ws, "bad_pin")
        self._failures.pop(host, None)

        if self._phone:
            old_ws, old_host = self._phone
            if old_host != host:
                return await self._reject(ws, "busy")
            # Same phone reconnecting before the old socket timed out.
            self._phone = None
            asyncio.ensure_future(old_ws.close(1000, "replaced"))

        self._phone = (ws, host)
        name = data.get("device_name")
        name = name.strip()[:40] if isinstance(name, str) else ""
        await ws.send(json.dumps({"type": "auth_ok"}))
        return name or "Android Phone"

    async def _reject(self, ws, reason):
        await ws.send(json.dumps({"type": "auth_failed", "reason": reason}))
        await ws.close(1008, reason)
        return None

    @staticmethod
    def _parse(raw):
        if not isinstance(raw, str):
            return None
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return None
        return data if isinstance(data, dict) else None

    async def _on_message(self, ws, raw):
        data = self._parse(raw)
        if not data or data.get("type") != "send_text":
            return
        message_id = data.get("message_id")
        if not isinstance(message_id, str) or not 0 < len(message_id) <= 64:
            return
        text = data.get("text")
        error = None
        if not isinstance(text, str) or not text:
            error = "Message is empty or invalid"
        else:
            text = text.replace("\x00", "")
            try:
                if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
                    error = "Message is larger than 100 KB"
            except UnicodeEncodeError:
                error = "Message contains invalid characters"

        if error:
            result = self._result(message_id, False, error)
        else:
            self._emit("received", None)
            result = await asyncio.to_thread(self._deliver, message_id, text)
        self._emit("activity", result["message"])
        await ws.send(json.dumps(result))

    def _deliver(self, message_id, text):
        with self._paste_lock:
            # A retry of a message already pasted must not paste it twice.
            if message_id in self._results:
                return self._results[message_id]
            try:
                success, message = self._paste(text)
            except Exception as error:  # report every failure to the phone
                success, message = False, f"Paste failed: {error}"
            result = self._result(message_id, success, message)
            if success:
                self._results[message_id] = result
                while len(self._results) > 500:
                    self._results.popitem(last=False)
            return result

    @staticmethod
    def _result(message_id, success, message):
        return {"type": "send_result", "message_id": message_id,
                "success": success, "message": message}
