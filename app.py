import base64
import io
import os
import socket
import time
import uuid
from pathlib import Path
from typing import List

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
import qrcode
import uvicorn

PORT = 8000
CHUNK_SIZE = 1024 * 1024  # 1 MB chunks for large files
MAX_ITEMS = 30

# Anchored to the folder where app.py lives (never depends on terminal cwd)
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "shared_files"
INDEX_FILE = BASE_DIR / "index.html"
UPLOAD_DIR.mkdir(exist_ok=True)

CLIP_ITEMS: List[dict] = []

app = FastAPI(title="ClipDrop")


def get_local_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def make_qr_data_uri(url: str) -> str:
    qr = qrcode.QRCode(border=2, box_size=7)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def print_terminal_qr(url: str) -> None:
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    qr.print_ascii(invert=True)


def trim_history() -> None:
    while len(CLIP_ITEMS) > MAX_ITEMS:
        oldest = CLIP_ITEMS.pop()
        if oldest.get("stored_name"):
            old_path = UPLOAD_DIR / oldest["stored_name"]
            if old_path.exists():
                old_path.unlink(missing_ok=True)


def human_size(num_bytes: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024:
            return f"{num_bytes:.1f} {unit}" if unit != "B" else f"{num_bytes} B"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


@app.get("/", response_class=HTMLResponse)
def index():
    if not INDEX_FILE.exists():
        raise HTTPException(
            status_code=500,
            detail=f"Missing {INDEX_FILE.name} next to app.py",
        )
    return INDEX_FILE.read_text(encoding="utf-8")


@app.get("/api/qr")
def get_qr():
    url = f"http://{get_local_ip()}:{PORT}"
    return {"url": url, "qr_data_uri": make_qr_data_uri(url)}


@app.get("/api/items")
def list_items():
    return CLIP_ITEMS


@app.post("/api/text")
def add_text(text: str = Form(...)):
    cleaned = text.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Empty text")
    CLIP_ITEMS.insert(0, {
        "id": uuid.uuid4().hex[:10],
        "kind": "text",
        "text": cleaned,
        "time": time.strftime("%I:%M %p"),
    })
    trim_history()
    print(f"[TEXT] Added ({len(cleaned)} chars)")
    return {"ok": True}


@app.post("/api/file")
async def add_file(file: UploadFile = File(...)):
    original_name = os.path.basename(file.filename or "upload.bin")
    ext = Path(original_name).suffix.lower()
    stored_name = f"{uuid.uuid4().hex[:12]}{ext}"
    dest = UPLOAD_DIR / stored_name

    total_bytes = 0
    try:
        with dest.open("wb") as out_file:
            while True:
                chunk = await file.read(CHUNK_SIZE)
                if not chunk:
                    break
                out_file.write(chunk)
                total_bytes += len(chunk)
    except Exception as exc:
        dest.unlink(missing_ok=True)
        print(f"[UPLOAD ERROR] {original_name}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))

    is_image = (file.content_type or "").startswith("image/") or ext in {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"
    }

    item = {
        "id": uuid.uuid4().hex[:10],
        "kind": "image" if is_image else "file",
        "filename": original_name,
        "stored_name": stored_name,
        "size": human_size(total_bytes),
        "url": f"/files/{stored_name}/{original_name}",
        "time": time.strftime("%I:%M %p"),
    }
    CLIP_ITEMS.insert(0, item)
    trim_history()
    print(f"[UPLOAD] Saved {original_name} ({item['size']}) -> {dest}")
    return {"ok": True, "item": item}


@app.get("/files/{stored_name}/{download_name}")
def serve_file(stored_name: str, download_name: str):
    safe_name = os.path.basename(stored_name)
    path = UPLOAD_DIR / safe_name
    if not path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, filename=download_name)


@app.delete("/api/items/{item_id}")
def delete_item(item_id: str):
    for idx, item in enumerate(CLIP_ITEMS):
        if item["id"] == item_id:
            removed = CLIP_ITEMS.pop(idx)
            if removed.get("stored_name"):
                (UPLOAD_DIR / removed["stored_name"]).unlink(missing_ok=True)
            print(f"[DELETE] Removed {item_id}")
            return {"ok": True}
    raise HTTPException(status_code=404, detail="Item not found")


if __name__ == "__main__":
    ip = get_local_ip()
    phone_url = f"http://{ip}:{PORT}"
    print(f"\nClipDrop running!")
    print(f"Uploads folder: {UPLOAD_DIR}")
    print(f"Laptop: http://localhost:{PORT}")
    print(f"Phone (same Wi-Fi): {phone_url}\n")
    print_terminal_qr(phone_url)
    print()
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")