"""Direct loopback HTTP only. No redirect, proxy, pull or remote fallback."""
import http.client
import json
import socket
import time
from urllib.parse import urlsplit


class Client:
    def __init__(self, cfg):
        self.cfg = cfg
        self.url = urlsplit(cfg.endpoint)
        self.active = None

    def connection(self, timeout):
        return http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=timeout)

    def call(self, endpoint, payload=None, timeout=4):
        conn = self.connection(timeout)
        try:
            body = json.dumps(payload) if payload is not None else None
            conn.request("POST" if body else "GET", "/api/" + endpoint, body,
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            raw = response.read()
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status} {raw[:1024]!r}")
            obj = json.loads(raw)
            if obj.get("error"):
                raise RuntimeError(obj["error"])
            return obj
        finally:
            conn.close()

    def running(self, timeout=2):
        return self.call("ps", timeout=timeout)["models"]

    def unload(self):
        return self.call("generate", {"model": self.cfg.model, "keep_alive": 0,
                                      "stream": False}, timeout=8)

    def disconnect(self):
        sock = self.active
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def chat(self, payload, stats, cancelled):
        start = time.monotonic()
        conn = self.connection(self.cfg.request_seconds)
        try:
            conn.connect()
            self.active = conn.sock
            if cancelled.is_set():
                return
            conn.request("POST", "/api/chat", json.dumps(payload),
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            stats["http_status"] = response.status
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status} {response.read(2048).decode(errors='replace')}")
            stats.update(reasoning_chars=0, final_chars=0, answer="")
            for line in response:
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise RuntimeError(chunk["error"])
                message = chunk.get("message", {})
                for field, key in [("thinking", "reasoning"), ("content", "final")]:
                    part = message.get(field)
                    if part:
                        stats.setdefault("first_" + key + "_s", time.monotonic() - start)
                        stats[key + "_chars"] += len(part)
                        if field == "content":
                            stats["answer"] += part
                if chunk.get("done"):
                    stats.update({k: chunk.get(k) for k in (
                        "prompt_eval_count", "prompt_eval_cached_count", "eval_count",
                        "prompt_eval_duration", "eval_duration", "total_duration",
                        "load_duration", "done_reason")})
                    return
            raise RuntimeError("Stream ended without done")
        finally:
            self.active = None
            conn.close()


def canonical(name):
    return name if ":" in name.split("/")[-1] else name + ":latest"


def matches(row, model):
    return canonical(row.get("model") or row.get("name", "")) == canonical(model)


def placement(row):
    size, vram = row.get("size"), row.get("size_vram")
    if size and vram is not None and 0 <= vram <= size:
        return "gpu" if vram == size else ("mixed" if vram else "cpu")
    return None


def discover(client):
    model = client.cfg.model
    version = client.call("version")["version"]
    tags = client.call("tags")["models"]
    tag = next((r for r in tags if matches(r, model)), None)
    if not tag:
        raise ValueError(f"{model} is not installed locally")
    show = client.call("show", {"model": model})
    for item in (tag, show):
        if any(item.get(k) for k in ("remote_host", "remote_model", "remote", "cloud")):
            raise ValueError("Remote model refused")
    info = show.get("model_info", {})
    arch = info.get("general.architecture")
    limit = info.get(f"{arch}.context_length")
    if not limit:
        lengths = [v for k, v in info.items() if k.endswith(".context_length")]
        limit = min(lengths, default=None)
    values = (show.get("thinking") or {}).get("values", [])
    modes = [x for x in (False, "low", "medium", "high", "xhigh", True)
             if any(type(x) is type(v) and x == v for v in values)]
    return dict(version=version, tag=tag, show=show, limit=limit, modes=modes,
                quantization=show.get("details", {}).get("quantization_level"),
                loaded=client.running())
