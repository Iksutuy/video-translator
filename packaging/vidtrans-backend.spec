# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Video Translator backend sidecar.

The Electron shell starts this executable and points it at the bundled
``web/dist`` and ffmpeg/ffprobe resources.  Build with:
``uv run pyinstaller --clean --noconfirm packaging/vidtrans-backend.spec``.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent

# Heavy optional providers are imported lazily at runtime; collect their data,
# binaries and submodules explicitly so frozen builds retain full feature
# parity (cloud-first with local faster-whisper fallback).
PACKAGES = [
    "vidtrans",
    "yt_dlp",
    "webdav4",
    "faster_whisper",
    "sherpa_onnx",
    "filelock",
    "ctranslate2",
    "tokenizers",
    "huggingface_hub",
    "hf_xet",
    "av",
    "onnxruntime",
    "boto3",
    "botocore",
    "s3transfer",
    "openai",
    "jiter",
    "httpx",
    "httpcore",
    "h11",
    "uvicorn",
    "alembic",
    "sqlalchemy",
    "pydantic",
    "pydantic_settings",
    "fastapi",
    "starlette",
    "sse_starlette",
    "argon2",
    "multipart",
    "psutil",
    "cryptography",
    "cffi",
    "numpy",
    "mako",
    "markupsafe",
]

datas = [(str(ROOT / "src" / "vidtrans" / "infra" / "migrations"), "vidtrans/infra/migrations")]
binaries = []
hiddenimports = [
    "vidtrans.worker",
    "vidtrans.api.app",
    "alembic.runtime.migration",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
]

for package in PACKAGES:
    collected = collect_all(package)
    datas.extend(collected[0])
    binaries.extend(collected[1])
    hiddenimports.extend(collected[2])

a = Analysis(
    [str(ROOT / "packaging" / "backend_entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "mypy", "ruff"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="vidtrans-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="vidtrans-backend",
)
