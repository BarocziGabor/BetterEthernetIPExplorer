"""FastAPI layer: JSON endpoints over ExplorerService + the static web UI. Writes need an explicit opt-in."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .cipdata import DEFAULT_CLASS_PROBE
from .service import DEFAULT_ATTRIBUTES, DEFAULT_INSTANCES, ExplorerService, ServiceError


class ConnectBody(BaseModel):
    host: str
    port: int = 44818
    timeout: float = 3.0


class HostBody(BaseModel):
    host: str


class DiscoverBody(BaseModel):
    target: str = "255.255.255.255"
    timeout: float = 1.0


class SafeBody(BaseModel):
    enabled: bool


class WritesBody(BaseModel):
    host: str
    enabled: bool


class PlanBody(BaseModel):
    host: str
    class_id: int
    instance: int
    attribute: int
    decoder: str | None = None
    edits: dict[str, str]


class WriteBody(BaseModel):
    host: str
    class_id: int
    instance: int
    attribute: int
    data: str                       # hex bytes


class DecodeBody(BaseModel):
    decoder: str
    data: str


class EncodeBody(BaseModel):
    decoder: str
    base: str
    edits: dict[str, str]


class RangesBody(BaseModel):
    host: str
    classes: str
    instances: str
    attributes: str


class RenameDecoderBody(BaseModel):
    old: str
    new: str


class NameBody(BaseModel):
    host: str
    key: str
    name: str | None = None         # empty/None removes the name


class AssignBody(BaseModel):
    host: str
    key: str
    decoder: str | None = None      # None removes the assignment


class PreviewBody(BaseModel):
    spec: dict
    data: str


class DecoderFileBody(BaseModel):
    text: str


def create_app(service: ExplorerService, web_dir: Path) -> FastAPI:
    app = FastAPI(title="EtherNet/IP Explorer")

    @app.exception_handler(ServiceError)
    async def _service_error(_, exc: ServiceError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.get("/api/state")
    def state():
        return service.state()

    @app.post("/api/connect")
    def connect(b: ConnectBody):
        return service.connect(b.host, b.port, b.timeout)

    @app.post("/api/safe")
    def safe(b: SafeBody):
        return service.set_safe(b.enabled)

    @app.post("/api/disconnect")
    def disconnect(b: HostBody):
        return service.disconnect(b.host)

    @app.post("/api/discover")
    def discover(b: DiscoverBody):
        return {"devices": service.find_devices(b.target, b.timeout)}

    @app.get("/api/classes")
    def classes(host: str, probe: str = DEFAULT_CLASS_PROBE):
        return service.classes(host, probe)

    @app.get("/api/classes/{class_id}/instances")
    def instances(class_id: int, host: str, ranges: str = DEFAULT_INSTANCES):
        return service.instances(host, class_id, ranges)

    @app.get("/api/classes/{class_id}/instances/{instance}/attributes")
    def attributes(class_id: int, instance: int, host: str, ranges: str = DEFAULT_ATTRIBUTES):
        return service.attributes(host, class_id, instance, ranges)

    @app.get("/api/read")
    def read(host: str, class_id: int, instance: int, attribute: int | None = None, decoder: str | None = None):
        return service.read(host, class_id, instance, attribute, decoder)

    @app.post("/api/writes")
    def writes(b: WritesBody):
        return service.set_writes(b.host, b.enabled)

    @app.post("/api/write/plan")
    def write_plan(b: PlanBody):
        return service.plan_write(b.host, b.class_id, b.instance, b.attribute, b.decoder, b.edits)

    @app.post("/api/decode")
    def decode(b: DecodeBody):
        return service.decode_bytes(b.decoder, b.data)

    @app.post("/api/encode")
    def encode(b: EncodeBody):
        return service.encode_edits(b.decoder, b.base, b.edits)

    @app.post("/api/write")
    def write(b: WriteBody):
        return service.write(b.host, b.class_id, b.instance, b.attribute, b.data)

    @app.post("/api/ranges")
    def ranges(b: RangesBody):
        return service.set_ranges(b.host, b.classes, b.instances, b.attributes)

    @app.post("/api/profile/name")
    def profile_name(b: NameBody):
        return service.set_name(b.host, b.key, b.name)

    @app.post("/api/profile/assign")
    def profile_assign(b: AssignBody):
        return service.set_assignment(b.host, b.key, b.decoder)

    @app.get("/api/profile")
    def profile(host: str):
        return service.profile_entries(host)

    @app.delete("/api/profile")
    def profile_remove(host: str, key: str):
        return service.remove_profile_entry(host, key)

    @app.get("/api/decoders")
    def decoders():
        return service.decoder_list()

    @app.get("/api/decoders/usage")
    def decoder_usage(name: str):
        return service.decoder_usage(name)

    @app.post("/api/decoders/rename")
    def decoder_rename(b: RenameDecoderBody):
        return service.rename_decoder(b.old, b.new)

    @app.post("/api/decoders/reload")
    def decoders_reload():
        return service.reload_decoders()

    @app.post("/api/decoders/preview")
    def decoder_preview(b: PreviewBody):
        return service.preview_decoder(b.spec, b.data)

    @app.get("/api/decoders/files/{name}")
    def decoder_file(name: str):
        return {"name": name, "text": service.decoder_file(name)}

    @app.put("/api/decoders/files/{name}")
    def decoder_file_save(name: str, b: DecoderFileBody):
        return service.save_decoder_file(name, b.text)

    @app.get("/api/log")
    def log(since: int = 0):
        return {"items": service.log.since(since)}

    @app.get("/")
    def index():
        return FileResponse(web_dir / "index.html")

    if not web_dir.is_dir():
        raise RuntimeError(f"web folder missing: {web_dir}")
    app.mount("/static", StaticFiles(directory=web_dir), name="static")
    return app
