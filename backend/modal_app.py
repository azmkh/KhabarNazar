"""KhabarNazar backend on Modal (CPU only). See DEPLOYMENT.md at the repository root.

    modal run backend/modal_app.py::setup_models   # once: fill the models Volume (safe to rerun)
    modal run backend/modal_app.py::migrate        # after every new Alembic migration
    modal deploy backend/modal_app.py              # serve the API (scale to zero)
    $env:KN_MIN_CONTAINERS="1"; modal deploy backend/modal_app.py   # demo day: keep one warm

Layout inside the container mirrors the repository, so the backend's default paths still work:
    /root/project/backend/...                                  backend code (no .env, caches, uploads)
    /root/project/text_module/urdu/models/tfidf_long_articles.joblib   long-article model (in git)
    /root/project/image_module/models/{3 detector files}       image heads (in git)

Two Volumes:
- khabarnazar-models: XLM-R checkpoints, Hugging Face cache (CLIP, DINOv2) and EasyOCR weights.
  Filled by setup_models and mounted read-only by the web server, so a cold start downloads nothing.
- khabarnazar-data: UPLOAD_DIR (uploads and heatmaps). Kept apart because Volume.reload(), which
  app/utils/storage.py calls when a file written by another container is missing, fails while any
  file on that Volume is open, and the loaded model weights would keep files open.

Secrets (Modal Secret "khabarnazar-env"): DATABASE_URL, MIGRATION_DATABASE_URL, JWT_SECRET,
CORS_ORIGINS, CORS_ORIGIN_REGEX.
"""

from __future__ import annotations

import os
from pathlib import Path

import modal

APP_NAME = "khabarnazar"
BACKEND = Path(__file__).resolve().parent
ROOT = BACKEND.parent
REMOTE_ROOT = "/root/project"
REMOTE_BACKEND = f"{REMOTE_ROOT}/backend"

MODELS_MOUNT = "/models"
DATA_MOUNT = "/data"
XLMR_DIRS = {"urdu": f"{MODELS_MOUNT}/xlmr/urdu", "roman_urdu": f"{MODELS_MOUNT}/xlmr/roman_urdu"}
# Release tag of each XLM-R checkpoint (the same ones text_module/download_models.py fetches).
XLMR_RELEASES = {"urdu": "urdu-xlmr-v1", "roman_urdu": "roman-urdu-xlmr-v1"}
XLMR_FILES = ("config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors")
GITHUB_REPO = "azmkh/KhabarNazar"
DETECTOR_FILES = ("clip_vitl14_head.joblib", "dinov2_l_head.joblib", "resnet18_robust.pth")

CPU_CORES = 4
MEMORY_MIB = 8192
# Scale to zero by default. Demo day: deploy with KN_MIN_CONTAINERS=1 (read when deploying).
MIN_CONTAINERS = int(os.environ.get("KN_MIN_CONTAINERS", "0"))

# Settings shared by every function; secrets come from the Modal Secret.
RUNTIME_ENV = {
    "ENVIRONMENT": "production",
    "DEBUG": "false",
    "PRELOAD_MODELS": "true",
    "TRUST_PROXY_HEADERS": "true",
    "UPLOAD_DIR": f"{DATA_MOUNT}/uploads",
    "KHABARNAZAR_URDU_XLMR_DIR": XLMR_DIRS["urdu"],
    "KHABARNAZAR_ROMAN_XLMR_DIR": XLMR_DIRS["roman_urdu"],
    "KHABARNAZAR_IMAGE_MODEL_DIR": f"{REMOTE_ROOT}/image_module/models",
    "KHABARNAZAR_OCR_MODEL_DIR": f"{MODELS_MOUNT}/easyocr",
    "HF_HOME": f"{MODELS_MOUNT}/hf",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    # Match PyTorch's threads to the cores this container is given (it would otherwise size its
    # pool from the host machine's cores and oversubscribe them).
    "OMP_NUM_THREADS": str(CPU_CORES),
    "MKL_NUM_THREADS": str(CPU_CORES),
    "PYTHONUNBUFFERED": "1",
}


# Top-level folders of backend/ that stay local. backend/models is an empty placeholder; the
# SQLAlchemy package app/models is code and is kept.
_LOCAL_ONLY = {".venv", "venv", ".cache", ".pytest_cache", "uploads", "tests", "models", "docs"}


def _skip_backend_file(path: Path) -> bool:
    """Keep secrets, local data, caches and the virtual environment out of the image.

    `path` is relative to backend/ (Modal passes relative paths to this predicate).
    """
    if (path.parts and path.parts[0] in _LOCAL_ONLY) or "__pycache__" in path.parts:
        return True
    name = path.name
    return (name.startswith(".env") and name != ".env.example") or name.endswith((".db", ".log", ".pyc"))


image = (
    modal.Image.debian_slim(python_version="3.13")
    # OpenCV (EasyOCR, Grad-CAM overlays) needs these shared libraries even in its headless build.
    .apt_install("libgl1", "libglib2.0-0")
    # CPU-only PyTorch, pinned to the versions the local results were measured with.
    .pip_install("torch==2.14.1", "torchvision==0.29.1", index_url="https://download.pytorch.org/whl/cpu")
    # Same versions as the PC the results were measured on; requirements.txt only sets ranges.
    .pip_install("transformers==5.20.2", "numpy==2.5.4", "scikit-image")  # scikit-image: LIME's quickshift
    .pip_install_from_requirements(str(BACKEND / "requirements.txt"))
    .run_commands("pip install --no-deps urduhack==1.1.1")
    .env(RUNTIME_ENV)
    .add_local_file(
        ROOT / "text_module" / "urdu" / "models" / "tfidf_long_articles.joblib",
        f"{REMOTE_ROOT}/text_module/urdu/models/tfidf_long_articles.joblib",
    )
)
for _name in DETECTOR_FILES:
    image = image.add_local_file(ROOT / "image_module" / "models" / _name, f"{REMOTE_ROOT}/image_module/models/{_name}")
# Code last, so a code change does not rebuild the layers above.
image = image.add_local_dir(BACKEND, REMOTE_BACKEND, ignore=_skip_backend_file)

app = modal.App(APP_NAME, image=image)
models_volume = modal.Volume.from_name("khabarnazar-models", create_if_missing=True)
data_volume = modal.Volume.from_name("khabarnazar-data", create_if_missing=True)
secret = modal.Secret.from_name("khabarnazar-env")


def _in_backend() -> None:
    import sys

    os.chdir(REMOTE_BACKEND)
    if REMOTE_BACKEND not in sys.path:
        sys.path.insert(0, REMOTE_BACKEND)


@app.function(
    secrets=[secret],
    volumes={MODELS_MOUNT: models_volume.read_only(), DATA_MOUNT: data_volume},
    cpu=CPU_CORES,
    memory=MEMORY_MIB,
    min_containers=MIN_CONTAINERS,
    max_containers=1,  # one container serves everything; also caps the cost
    scaledown_window=15 * 60,  # stay up 15 min after the last request
    timeout=15 * 60,  # per request: covers a cold start followed by LIME (~30 s) with room to spare
    # Everything is on the models Volume; do not ask the Hugging Face Hub for updates on each load.
    env={"HF_HUB_OFFLINE": "1"},
)
@modal.concurrent(max_inputs=8)
@modal.asgi_app()
def web():
    import logging

    # INFO for the app's loggers, so the Modal log shows model warm-up times (cold-start cost).
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    _in_backend()
    Path(RUNTIME_ENV["UPLOAD_DIR"]).mkdir(parents=True, exist_ok=True)
    from app.utils.storage import use_volume

    use_volume(data_volume)
    from app.main import app as fastapi_app  # starts model loading in the background (PRELOAD_MODELS)

    return fastapi_app


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _release_digests(tag: str) -> dict[str, tuple[int, str]]:
    """{file name: (size, sha256)} published by GitHub for a release's assets."""
    import json
    import urllib.request

    request = urllib.request.Request(
        f"https://api.github.com/repos/{GITHUB_REPO}/releases/tags/{tag}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "khabarnazar-setup"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        release = json.load(response)
    digests = {}
    for asset in release["assets"]:
        digest = asset.get("digest") or ""
        if not digest.startswith("sha256:"):
            raise RuntimeError(f"GitHub gave no SHA-256 for {tag}/{asset['name']}")
        digests[asset["name"]] = (int(asset["size"]), digest.removeprefix("sha256:"))
    return digests


def _download_checkpoint(name: str) -> None:
    import shutil
    import urllib.request

    tag, folder = XLMR_RELEASES[name], Path(XLMR_DIRS[name])
    folder.mkdir(parents=True, exist_ok=True)
    expected = _release_digests(tag)
    for file in XLMR_FILES:
        size, sha = expected[file]
        target = folder / file
        if target.is_file() and target.stat().st_size == size and _sha256(target) == sha:
            print(f"  {name}/{file}: present and verified")
            continue
        url = f"https://github.com/{GITHUB_REPO}/releases/download/{tag}/{file}"
        partial = target.with_name(target.name + ".part")
        print(f"  {name}/{file}: downloading {size / 1e6:.1f} MB")
        with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as output:
            shutil.copyfileobj(response, output, length=8 * 1024 * 1024)
        actual = _sha256(partial)
        if partial.stat().st_size != size or actual != sha:
            partial.unlink()
            raise RuntimeError(f"{name}/{file}: SHA-256 {actual} does not match GitHub's {sha}")
        partial.replace(target)
        print(f"  {name}/{file}: verified")


@app.function(secrets=[], volumes={MODELS_MOUNT: models_volume}, cpu=2, memory=6144, timeout=60 * 60)
def setup_models() -> None:
    """Fill the models Volume: XLM-R checkpoints (SHA-256 checked), CLIP, DINOv2 and EasyOCR.

    Safe to run again: verified files are skipped, and the Hugging Face / EasyOCR loaders reuse
    what is already cached. Ends by loading every model the way the server does.
    """
    import time

    _in_backend()
    for name in XLMR_RELEASES:
        _download_checkpoint(name)

    # The server's own loaders download exactly the files they use into HF_HOME and the EasyOCR
    # folder. DATABASE_URL/JWT_SECRET are only placeholders here: settings require them, but
    # nothing below touches the database.
    os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/setup.db")
    os.environ.setdefault("JWT_SECRET", "setup-only-" + "x" * 32)
    from app.ai.image import ai_detector, ocr
    from app.ai.text import xlmr

    for label, load in (
        ("image detector (CLIP ViT-L/14, DINOv2-L, ResNet18)", ai_detector.load_detector),
        ("EasyOCR (ur, en)", ocr.load_ocr_reader),
    ):
        started = time.perf_counter()
        result = load()
        if isinstance(result, tuple) and result[0] is None:
            raise RuntimeError(f"{label} did not load: {result[1]}")
        print(f"  {label}: ready in {time.perf_counter() - started:.0f} s")
    for script in ("urdu", "roman"):
        classifier, reason = xlmr.get_classifier(script)
        if classifier is None:
            raise RuntimeError(f"{script} XLM-R did not load: {reason}")
        print(f"  {script} XLM-R: loads ({classifier.model_version})")
    models_volume.commit()
    print("Models Volume ready.")


@app.function(secrets=[secret], timeout=10 * 60)
def migrate() -> None:
    """Run `alembic upgrade head` against MIGRATION_DATABASE_URL (Neon's direct host)."""
    import subprocess
    import sys

    _in_backend()
    for command in (["upgrade", "head"], ["current"]):
        subprocess.run([sys.executable, "-m", "alembic", *command], cwd=REMOTE_BACKEND, check=True)
