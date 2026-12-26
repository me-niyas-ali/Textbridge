"""Encrypted WebSocket server for TextBridge (no GUI code here)."""

import asyncio
import datetime
import hashlib
import hmac
import ipaddress
import json
import secrets
import shutil
import socket
import ssl
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

PORT = 8765
MAX_PHONES = 5
MAX_TEXT_BYTES = 100 * 1024
MAX_FILE_BYTES = 4 * 1024 ** 3
CHUNK_BYTES = 64 * 1024
ID_BYTES = 36  # every binary frame starts with the transfer id (a UUID)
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


def load_certificate(folder: Path):
    """Create (once) and load this PC's self-signed certificate.

    Returns (ssl_context, sha256_fingerprint_hex). The phone pins the
    fingerprint, so the certificate is kept between runs.
    """
    folder.mkdir(parents=True, exist_ok=True)
    cert_file, key_file = folder / "cert.pem", folder / "key.pem"
    if not (cert_file.exists() and key_file.exists()):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TextBridge")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder()
                .subject_name(name).issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=3650))
                .sign(key, hashes.SHA256()))
        key_file.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_file, key_file)
    der = ssl.PEM_cert_to_DER_cert(cert_file.read_text())
    return context, hashlib.sha256(der).hexdigest()


def safe_name(name: str) -> str:
    """Turn a name from the network into a harmless Windows file name."""
    name = name.replace("\\", "/").split("/")[-1]
    name = "".join("_" if c in '<>:"|?*' or ord(c) < 32 else c for c in name)
    name = name.encode("utf-8", "replace").decode().strip().strip(".").strip()
    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""
    reserved = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{n}" for p in ("COM", "LPT") for n in range(10)}
    if stem.split(".")[0].strip().upper() in reserved:
        stem = "_" + stem
    return (stem[:120] + dot + extension[:20]) or "file"


def unique_path(folder: Path, name: str) -> Path:
    path, number = folder / name, 1
    while path.exists():
        number += 1
        path = folder / f"{Path(name).stem} ({number}){Path(name).suffix}"
    return path


class Incoming:
    def __init__(self, transfer_id, name, size, folder):
        self.id, self.name, self.size, self.done = transfer_id, name, size, 0
        self.part = folder / f".{uuid.uuid4().hex}.part"
        self.file = open(self.part, "wb")

    def discard(self):
        self.file.close()
        self.part.unlink(missing_ok=True)


class Phone:
    def __init__(self, ws, device_id, name):
        self.ws, self.id, self.name = ws, device_id, name
        self.enabled = True
        self.incoming = None
        self.send_lock = asyncio.Lock()  # one outgoing file at a time
        self.replies = {}  # transfer_id -> queue of replies from the phone


class Receiver:
    """Runs the server on its own thread.

    paste(text) -> (success, message) is called on a worker thread.
    on_event(name, value) is called from non-GUI threads. Names: "started",
    "stopped", "error", "activity", "received", "connected", "disconnected",
    "progress" and "finished".
    """

    def __init__(self, pin, paste, on_event, save_dir, cert_dir, port=PORT):
        self.pin, self.port = pin, port
        self.save_dir = Path(save_dir)
        self._ssl, self.fingerprint = load_certificate(Path(cert_dir))
        self._paste, self._emit = paste, on_event
        self._thread = self._loop = self._stop = None
        self._phones = {}  # device_id -> Phone
        self._failures = {}  # host -> (count, locked_until)
        self._results = OrderedDict()  # (device, message_id) -> successful result
        self._paste_lock = threading.Lock()
        self._blocked = set()  # phones switched off on the PC
        self._tasks = set()
        self._pending = 0

    # ----- called from the GUI thread -------------------------------------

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
        if self.running:
            self._call(self._stop.set)
            self._thread.join(timeout=5)

    def send_file(self, device_id, path):
        self._call(self._start_send, device_id, Path(path))

    def set_enabled(self, device_id, enabled):
        self._call(self._set_enabled, device_id, enabled)

    def _call(self, function, *args):
        if self._loop:
            try:
                self._loop.call_soon_threadsafe(function, *args)
            except RuntimeError:
                pass  # the loop has already closed

    # ----- server thread ----------------------------------------------------

    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except OSError as error:
            self._emit("error", f"Cannot open port {self.port}: {error.strerror or error}")
        finally:
            self._phones.clear()
            self._loop.close()
            self._emit("stopped", None)

    async def _serve(self):
        async with serve(
            self._handle, "0.0.0.0", self.port, ssl=self._ssl,
            max_size=MAX_FRAME_BYTES,
            origins=[None],  # refuse web pages: browsers always send Origin
            ping_interval=20, ping_timeout=30, close_timeout=2,
        ):
            self._emit("started", None)
            await self._stop.wait()

    async def _handle(self, ws):
        host = ws.remote_address[0]
        if not is_local_peer(host) or self._pending >= 10:
            await ws.close(1008, "not allowed")
            return
        phone = None
        try:
            self._pending += 1
            try:
                phone = await self._authenticate(ws, host)
            finally:
                self._pending -= 1
            if phone is None:
                return
            async for raw in ws:
                if isinstance(raw, bytes):
                    await self._on_chunk(phone, raw)
                else:
                    await self._on_message(phone, raw)
        except ConnectionClosed:
            pass
        finally:
            if phone:
                self._drop(phone)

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
            locked = count >= MAX_PIN_ATTEMPTS
            self._failures[host] = (
                (0, time.monotonic() + LOCKOUT_SECONDS) if locked else (count, 0.0))
            self._emit("activity", "Rejected a connection: wrong PIN")
            return await self._reject(ws, "bad_pin")
        self._failures.pop(host, None)

        device_id, name = data.get("device_id"), data.get("device_name")
        if not isinstance(device_id, str) or not 0 < len(device_id) <= 64:
            return await self._reject(ws, "bad_request")
        old = self._phones.get(device_id)
        if old is None and len(self._phones) >= MAX_PHONES:
            return await self._reject(ws, "busy")
        if old:  # same phone reconnecting before the old socket timed out
            self._drop(old)
            self._spawn(old.ws.close(1000, "replaced"))

        name = name.strip()[:40] if isinstance(name, str) else ""
        phone = Phone(ws, device_id, name or "Android Phone")
        phone.enabled = device_id not in self._blocked
        self._phones[device_id] = phone
        await ws.send(json.dumps({"type": "auth_ok", "pc_name": socket.gethostname()}))
        self._emit("connected", {"id": phone.id, "name": phone.name,
                                 "enabled": phone.enabled})
        return phone

    def _drop(self, phone):
        if phone.incoming:
            self._finish_incoming(phone, False, "Connection lost", notify=False)
        for queue in phone.replies.values():
            queue.put_nowait(None)
        if self._phones.get(phone.id) is phone:
            del self._phones[phone.id]
            self._emit("disconnected", phone.id)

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

    async def _on_message(self, phone, raw):
        data = self._parse(raw)
        if not data:
            return
        kind = data.get("type")
        if kind == "send_text":
            await self._on_text(phone, data)
            return
        transfer_id = data.get("transfer_id")
        if not isinstance(transfer_id, str) or len(transfer_id) != ID_BYTES:
            return
        if kind == "file_offer":
            await self._on_offer(phone, transfer_id, data)
        elif kind in ("file_accept", "file_result"):
            if transfer_id in phone.replies:
                phone.replies[transfer_id].put_nowait(data)
        elif kind == "file_cancel":
            if transfer_id in phone.replies:
                phone.replies[transfer_id].put_nowait(None)
            elif phone.incoming and phone.incoming.id == transfer_id:
                self._finish_incoming(phone, False, "Cancelled by the phone", notify=False)
        elif kind == "file_end" and phone.incoming and phone.incoming.id == transfer_id:
            complete = phone.incoming.done == phone.incoming.size
            message = "Saved on the PC" if complete else "File arrived incomplete"
            await phone.ws.send(json.dumps(self._finish_incoming(phone, complete, message)))

    # ----- text ---------------------------------------------------------------

    async def _on_text(self, phone, data):
        message_id = data.get("message_id")
        if not isinstance(message_id, str) or not 0 < len(message_id) <= 64:
            return
        text = data.get("text")
        error = None
        if not phone.enabled:
            error = "Receiving from this phone is switched off on the PC"
        elif not isinstance(text, str) or not text:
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
            result = await asyncio.to_thread(self._deliver, phone.id, message_id, text)
        self._emit("activity", f"{phone.name}: {result['message']}")
        await phone.ws.send(json.dumps(result))

    def _deliver(self, device_id, message_id, text):
        with self._paste_lock:  # one paste at a time across all phones
            key = (device_id, message_id)
            if key in self._results:  # a retry must not paste twice
                return self._results[key]
            try:
                success, message = self._paste(text)
            except Exception as error:  # report every failure to the phone
                success, message = False, f"Paste failed: {error}"
            result = self._result(message_id, success, message)
            if success:
                self._results[key] = result
                while len(self._results) > 500:
                    self._results.popitem(last=False)
            return result

    @staticmethod
    def _result(message_id, success, message):
        return {"type": "send_result", "message_id": message_id,
                "success": success, "message": message}

    # ----- files: phone to PC ---------------------------------------------

    async def _on_offer(self, phone, transfer_id, data):
        name, size = data.get("name"), data.get("size")
        error = None
        if not phone.enabled:
            error = "Receiving from this phone is switched off on the PC"
        elif not isinstance(name, str) or type(size) is not int or size < 0:
            error = "Invalid file"
        elif size > MAX_FILE_BYTES:
            error = "File is larger than 4 GB"
        elif phone.incoming:
            error = "Another file is still arriving"
        else:
            try:
                self.save_dir.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(self.save_dir).free < size + 100 * 1024 ** 2:
                    error = "Not enough disk space on the PC"
                else:
                    phone.incoming = Incoming(transfer_id, safe_name(name), size, self.save_dir)
            except OSError as problem:
                error = f"Cannot save on the PC: {problem.strerror or problem}"
        if error:
            reply = {"type": "file_result", "transfer_id": transfer_id,
                     "success": False, "message": error}
        else:
            reply = {"type": "file_accept", "transfer_id": transfer_id}
            self._progress(phone, phone.incoming, True)
        await phone.ws.send(json.dumps(reply))

    async def _on_chunk(self, phone, raw):
        incoming = phone.incoming
        if not incoming or raw[:ID_BYTES] != incoming.id.encode():
            return  # leftover of a cancelled transfer
        chunk = raw[ID_BYTES:]
        error = None
        if not phone.enabled:
            error = "Switched off on the PC"
        elif incoming.done + len(chunk) > incoming.size:
            error = "File is larger than announced"
        else:
            try:
                incoming.file.write(chunk)
                incoming.done += len(chunk)
            except OSError:
                error = "The PC could not write the file"
        if error:
            await phone.ws.send(json.dumps(self._finish_incoming(phone, False, error)))
        else:
            self._progress(phone, incoming, True)

    def _finish_incoming(self, phone, success, message, notify=True):
        incoming, phone.incoming = phone.incoming, None
        if success:
            try:
                incoming.file.close()
                incoming.part.rename(unique_path(self.save_dir, incoming.name))
            except OSError:
                success, message = False, "The PC could not save the file"
        if not success:
            incoming.discard()
        self._finished(phone, incoming.id, incoming.name, success, message, True)
        return {"type": "file_result", "transfer_id": incoming.id,
                "success": success, "message": message}

    # ----- files: PC to phone -----------------------------------------------

    def _spawn(self, coroutine):
        task = self._loop.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _set_enabled(self, device_id, enabled):
        (self._blocked.discard if enabled else self._blocked.add)(device_id)
        if device_id in self._phones:
            self._phones[device_id].enabled = enabled

    def _start_send(self, device_id, path):
        phone = self._phones.get(device_id)
        if phone:
            self._spawn(self._send_file(phone, path))

    async def _send_file(self, phone, path):
        transfer_id = str(uuid.uuid4())
        queue = phone.replies[transfer_id] = asyncio.Queue()
        success, message = False, "Connection lost"

        async def reply(expected, timeout):
            data = await asyncio.wait_for(queue.get(), timeout)
            if data is None:
                raise InterruptedError("Cancelled or disconnected")
            if data.get("type") != expected:
                raise InterruptedError(str(data.get("message") or "Refused by the phone"))
            return data

        try:
            async with phone.send_lock:
                if self._phones.get(phone.id) is not phone:
                    raise InterruptedError("Connection lost")
                if not phone.enabled:
                    raise InterruptedError("This phone is switched off")
                size = path.stat().st_size
                if not path.is_file() or size > MAX_FILE_BYTES:
                    raise InterruptedError("Only files up to 4 GB can be sent")
                state = Outgoing(transfer_id, path.name, size)
                await phone.ws.send(json.dumps({
                    "type": "file_offer", "transfer_id": transfer_id,
                    "name": path.name, "size": size}))
                await reply("file_accept", 30)
                with open(path, "rb") as file:
                    while state.done < size:
                        if not queue.empty() or not phone.enabled:
                            if not queue.empty():
                                await reply("file_accept", 1)  # raises with the reason
                            await phone.ws.send(json.dumps(
                                {"type": "file_cancel", "transfer_id": transfer_id}))
                            raise InterruptedError("Cancelled on the PC")
                        chunk = await asyncio.to_thread(
                            file.read, min(CHUNK_BYTES, size - state.done))
                        if not chunk:
                            await phone.ws.send(json.dumps(
                                {"type": "file_cancel", "transfer_id": transfer_id}))
                            raise InterruptedError("The file changed while sending")
                        await phone.ws.send(transfer_id.encode() + chunk)
                        state.done += len(chunk)
                        self._progress(phone, state, False)
                await phone.ws.send(json.dumps(
                    {"type": "file_end", "transfer_id": transfer_id}))
                data = await reply("file_result", 120)
                success = data.get("success") is True
                message = str(data.get("message", ""))[:200]
        except InterruptedError as problem:
            message = str(problem)
        except asyncio.TimeoutError:
            message = "The phone did not respond"
        except ConnectionClosed:
            pass
        except OSError as problem:
            message = f"Cannot read the file: {problem.strerror or problem}"
        finally:
            phone.replies.pop(transfer_id, None)
        self._finished(phone, transfer_id, path.name, success, message, False)

    # ----- events ---------------------------------------------------------------

    def _progress(self, phone, transfer, incoming):
        percent = int(transfer.done * 100 / transfer.size) if transfer.size else 100
        if percent != getattr(transfer, "percent", None):
            transfer.percent = percent
            self._emit("progress", {"id": phone.id, "name": transfer.name,
                                    "percent": percent, "incoming": incoming})

    def _finished(self, phone, transfer_id, name, success, message, incoming):
        self._emit("finished", {"id": phone.id, "name": name, "success": success,
                                "message": message, "incoming": incoming})


class Outgoing:
    def __init__(self, transfer_id, name, size):
        self.id, self.name, self.size, self.done = transfer_id, name, size, 0
