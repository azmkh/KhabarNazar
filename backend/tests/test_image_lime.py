"""LIME explanations of the image detector (image_module notebook 04), made on request.

Mocked tests replace the detector with stand-ins but run the real `lime` package, the real
rendering, persistence and API. The real_models test at the end runs LIME on the real ResNet18.
"""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

import app.ai.pipeline as pipeline
import app.services.submission_service as submission_service
from app.ai.image import ai_detector, lime_explain
from app.ai.image.explain import save_region_overlay
from app.config import settings
from tests.test_image_gradcam import Detector, _headers, _png, _upload, client


@pytest.fixture
def detector(monkeypatch):
    stand_in = Detector()
    monkeypatch.setattr(pipeline, "analyze_image", stand_in)
    return stand_in


def _fake_lime(regions=2, calls=None):
    """Stand-in for explain_with_lime: marks the top-left quarter of the image."""
    def explain(path, explained_class, num_samples, num_features):
        if calls is not None:
            calls.append((Path(path), explained_class, num_samples, num_features))
        with Image.open(path) as img:
            width, height = img.size
        mask = np.zeros((height, width), dtype=bool)
        if regions:
            mask[: height // 2, : width // 2] = True
        return {"mask": mask, "regions": regions, "superpixels": 30, "fit": 0.62, "num_samples": num_samples,
                "explained_class": explained_class, "analysed_region": (0.0, 0.0, 1.0, 1.0)}
    return explain


def _lime_file(data) -> Path:
    return Path(settings.UPLOAD_DIR).resolve() / data["explainability"]["lime_path"]


# ─── API ──────────────────────────────────────────────────────────────────────

def test_lime_is_offered_after_upload_and_made_once_on_request(monkeypatch, detector):
    calls = []
    monkeypatch.setattr(submission_service, "explain_with_lime", _fake_lime(calls=calls))
    headers = _headers("lime.once@example.com")
    data = _upload(headers).json()
    assert data["lime_status"] == "available" and data["explainability"]["lime_path"] is None
    assert not calls  # LIME never runs during the upload

    response = client.post(f"/submissions/{data['id']}/lime", headers=headers)
    assert response.status_code == 200, response.text
    explained = response.json()
    assert explained["lime_status"] == "completed"
    assert explained["explainability"]["lime_path"] == f"explanations/{data['id']}_lime.png"
    assert _lime_file(explained).is_file()
    assert "2 regions outlined in green" in explained["explainability"]["lime_summary"]
    # The detector said "Likely AI-generated" (p_ai 0.8), so LIME explains the fake class.
    assert calls[0][1] == "fake" and calls[0][2] == settings.LIME_NUM_SAMPLES

    served = client.get(f"/submissions/{data['id']}/lime", headers=headers)
    assert served.status_code == 200 and served.headers["content-type"] == "image/png"

    again = client.post(f"/submissions/{data['id']}/lime", headers=headers)
    assert again.status_code == 200 and len(calls) == 1  # stored, not recomputed
    detail = client.get(f"/submissions/{data['id']}", headers=headers).json()
    assert detail["lime_status"] == "completed"


def test_lime_explains_the_real_class_when_the_detector_said_real(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "analyze_image", Detector(p_ai=0.2))
    monkeypatch.setattr(submission_service, "explain_with_lime", _fake_lime(calls=calls))
    headers = _headers("lime.real@example.com")
    data = _upload(headers).json()
    assert client.post(f"/submissions/{data['id']}/lime", headers=headers).status_code == 200
    assert calls[0][1] == "real"


def test_lime_belongs_to_the_owner_and_admins_only(monkeypatch, detector):
    monkeypatch.setattr(submission_service, "explain_with_lime", _fake_lime())
    owner = _headers("lime.owner@example.com")
    data = _upload(owner).json()
    stranger = _headers("lime.stranger@example.com")
    assert client.post(f"/submissions/{data['id']}/lime", headers=stranger).status_code == 404
    assert client.post(f"/submissions/{data['id']}/lime", headers=owner).status_code == 200
    assert client.get(f"/submissions/{data['id']}/lime", headers=stranger).status_code == 404
    assert client.post(f"/submissions/{data['id']}/lime").status_code == 401


def test_lime_is_refused_for_text_checks_and_when_the_detector_did_not_run(monkeypatch):
    headers = _headers("lime.refused@example.com")
    text = client.post("/submissions/text", headers=headers, json={"text": "Hukumat ne elaan kiya hai ke kal chutti hai"}).json()
    assert text["lime_status"] is None
    assert client.post(f"/submissions/{text['id']}/lime", headers=headers).status_code == 400

    # No detector files in tests: the real analyze_image reports the detector unavailable.
    image = _upload(headers).json()
    assert image["lime_status"] == "not_run"
    response = client.post(f"/submissions/{image['id']}/lime", headers=headers)
    assert response.status_code == 409 and "nothing for LIME to explain" in response.json()["detail"]


def test_lime_with_no_supporting_region_stores_a_summary_but_no_image(monkeypatch, detector):
    monkeypatch.setattr(submission_service, "explain_with_lime", _fake_lime(regions=0))
    headers = _headers("lime.empty@example.com")
    data = _upload(headers).json()
    explained = client.post(f"/submissions/{data['id']}/lime", headers=headers).json()
    assert explained["lime_status"] == "no_regions" and explained["explainability"]["lime_path"] is None
    assert "found no region" in explained["explainability"]["lime_summary"]
    assert client.get(f"/submissions/{data['id']}/lime", headers=headers).status_code == 404


def test_lime_turned_off_or_failing_leaves_nothing_behind(monkeypatch, detector):
    headers = _headers("lime.off@example.com")
    data = _upload(headers).json()

    monkeypatch.setattr(settings, "LIME_NUM_SAMPLES", 0)
    assert client.get(f"/submissions/{data['id']}", headers=headers).json()["lime_status"] == "unavailable"
    assert client.post(f"/submissions/{data['id']}/lime", headers=headers).status_code == 503
    monkeypatch.setattr(settings, "LIME_NUM_SAMPLES", 1000)

    def broken(*args, **kwargs):
        raise RuntimeError("LIME crashed")

    monkeypatch.setattr(submission_service, "explain_with_lime", broken)
    response = client.post(f"/submissions/{data['id']}/lime", headers=headers)
    assert response.status_code == 500 and response.json()["detail"] == "LIME could not explain this image."
    assert not (Path(settings.UPLOAD_DIR).resolve() / f"explanations/{data['id']}_lime.png").exists()
    assert client.get(f"/submissions/{data['id']}", headers=headers).json()["lime_status"] == "available"

    def missing(*args, **kwargs):
        raise lime_explain.LimeUnavailable("LIME is not installed on the server (pip install lime).")

    monkeypatch.setattr(submission_service, "explain_with_lime", missing)
    response = client.post(f"/submissions/{data['id']}/lime", headers=headers)
    assert response.status_code == 503 and "not installed" in response.json()["detail"]


# ─── LIME itself, with a stand-in detector ───────────────────────────────────

class BrightnessDetector:
    """P(real) rises with the brightness of the crop's left half, so LIME must pick regions there."""

    def __init__(self):
        self.batches = 0

    def resnet_probabilities(self, images):
        self.batches += 1
        images = np.asarray(images, dtype=np.float32)
        p_real = images[:, :, :112].mean(axis=(1, 2, 3)) / 255.0
        return np.stack([1 - p_real, p_real], axis=1)


def _two_tone(path: Path) -> Path:
    img = Image.new("RGB", (320, 240), (40, 40, 40))
    draw = ImageDraw.Draw(img)
    for x in range(0, 160, 20):
        draw.rectangle((x, 0, x + 10, 240), fill=(240, 240, 240))
    img.save(path)
    return path


def test_explain_with_lime_finds_the_regions_the_detector_relies_on(monkeypatch, tmp_path):
    pytest.importorskip("lime")
    stand_in = BrightnessDetector()
    monkeypatch.setattr(ai_detector, "load_detector", lambda: (stand_in, None))
    result = lime_explain.explain_with_lime(_two_tone(tmp_path / "two_tone.png"), "real", num_samples=150, num_features=5)

    mask = result["mask"]
    standard_size = ai_detector.standardise(Image.open(tmp_path / "two_tone.png")).size
    assert mask.shape == (standard_size[1], standard_size[0]) and stand_in.batches >= 1
    assert 1 <= result["regions"] <= 5 and result["explained_class"] == "real" and result["num_samples"] == 150
    left, top, right, bottom = ai_detector.crop_box(standard_size)
    # Everything selected lies inside the analysed centre, and mostly in its left half.
    assert not mask[:, :left].any() and not mask[:, right:].any()
    centre = (left + right) // 2
    assert mask[:, left:centre].sum() > mask[:, centre:right].sum()
    # Same image, same settings: the same explanation (random_state=0).
    again = lime_explain.explain_with_lime(tmp_path / "two_tone.png", "real", num_samples=150, num_features=5)
    assert np.array_equal(again["mask"], mask)


def test_explain_with_lime_reports_a_missing_detector(monkeypatch, tmp_path):
    pytest.importorskip("lime")
    monkeypatch.setattr(ai_detector, "load_detector", lambda: (None, "The AI-generated image detector is not installed."))
    with pytest.raises(lime_explain.LimeUnavailable, match="not installed"):
        lime_explain.explain_with_lime(_two_tone(tmp_path / "x.png"), "fake", 50, 5)


def test_resnet_probabilities_batches_the_resnet_member():
    torch = pytest.importorskip("torch")
    from torchvision import models, transforms

    stand_in = ai_detector.AIImageDetector.__new__(ai_detector.AIImageDetector)
    stand_in.torch = torch
    stand_in.resnet = models.resnet18(weights=None, num_classes=2).eval()
    stand_in.imagenet_tf = transforms.Compose([
        transforms.CenterCrop(224), transforms.ToTensor(),
        transforms.Normalize(ai_detector.IMAGENET_MEAN, ai_detector.IMAGENET_STD),
    ])
    batch = np.random.default_rng(0).integers(0, 255, (3, 224, 224, 3)).astype(np.uint8)
    probabilities = stand_in.resnet_probabilities(batch)
    assert probabilities.shape == (3, 2) and np.allclose(probabilities.sum(axis=1), 1.0, atol=1e-5)


def test_lime_summary_flags_a_weak_fit():
    base = {"regions": 3, "superpixels": 40, "num_samples": 1000, "explained_class": "fake"}
    assert "weak" in lime_explain.lime_summary({**base, "fit": 0.1})
    strong = lime_explain.lime_summary({**base, "fit": 0.7})
    assert "weak" not in strong and "AI-generated" in strong and "ResNet18 only" in strong


# ─── Rendering ───────────────────────────────────────────────────────────────

def test_region_overlay_tints_only_the_selected_area(tmp_path):
    source = tmp_path / "plain.png"
    Image.new("RGB", (200, 100), (128, 128, 128)).save(source)
    mask = np.zeros((50, 100), dtype=bool)  # half scale, same aspect ratio
    mask[10:30, 10:40] = True
    output = save_region_overlay(source, mask, tmp_path / "out" / "lime.png")
    pixels = np.asarray(Image.open(output).convert("RGB")).astype(int)
    assert pixels.shape == (100, 200, 3)
    inside, outside = pixels[40, 50], pixels[90, 190]
    assert inside[1] > inside[0] and inside[1] > inside[2]       # green tint inside the regions
    assert tuple(outside) == (128, 128, 128)                     # untouched elsewhere

    with pytest.raises(ValueError):
        save_region_overlay(source, np.zeros((50, 100), dtype=bool), tmp_path / "empty.png")


# ─── Real model ──────────────────────────────────────────────────────────────

@pytest.mark.real_models
def test_real_lime_on_the_real_detector(monkeypatch):
    pytest.importorskip("lime")
    monkeypatch.setattr(settings, "LIME_NUM_SAMPLES", 300)
    headers = _headers("lime.real.models@example.com")
    data = _upload(headers, _png((400, 300), (30, 120, 60))).json()
    assert data["lime_status"] == "available"
    response = client.post(f"/submissions/{data['id']}/lime", headers=headers)
    assert response.status_code == 200, response.text
    explained = response.json()
    assert explained["lime_status"] in {"completed", "no_regions"}
    assert "LIME" in explained["explainability"]["lime_summary"]
    if explained["lime_status"] == "completed":
        assert _lime_file(explained).is_file()
