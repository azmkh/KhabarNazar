"""LIME for the AI-generated vs real image detector (image_module notebook 04, section 3).

LIME treats a network as a black box: it splits the analysed picture into superpixels, hides
random groups of them many times, and fits a simple weighted linear model to see which regions
change the prediction most. Grad-CAM looks inside the network instead, so the two are independent
views of the same decision; where they agree, the explanation is more trustworthy.

What is explained, and why:
- The 224x224 centre crop, the only part of the picture the detector analyses (as for Grad-CAM).
- The ResNet18 member's probability for the class the ENSEMBLE shows, the same target Grad-CAM
  uses. LIME would work on the whole ensemble, but CLIP ViT-L/14 and DINOv2-L take ~2 s per image
  on a CPU, so the notebook's 1000 samples would take about half an hour per picture. ResNet18
  takes ~0.03 s, so the notebook's setting finishes in about half a minute.
- The notebook's settings: lime_image with quickshift superpixels, hide_color=0, top regions with
  positive weight only, random_state=0 (the same image always gives the same explanation).

It runs only when a user asks for it (POST /submissions/{id}/lime), never during the upload.
"""

from __future__ import annotations

import importlib.util
import logging
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.ai.image import ai_detector
from app.ai.image.preprocess import upright_image

logger = logging.getLogger(__name__)

METHOD_VERSION = "lime-image-r18"
CLASS_NAMES = {"fake": "AI-generated", "real": "real photo"}
WEAK_FIT = 0.3  # below this R^2 the linear stand-in matches the detector poorly


class LimeUnavailable(RuntimeError):
    """LIME cannot run here (package or detector missing); the message is safe to show."""


@lru_cache(maxsize=1)
def lime_installed() -> bool:
    return importlib.util.find_spec("lime") is not None


def explain_with_lime(image_path: str | Path, explained_class: str, num_samples: int, num_features: int) -> dict:
    """Run LIME on the detector's centre crop for `explained_class` ("fake" or "real").

    Returns the selected regions as a boolean mask over the standardised (upright) image, the
    analysed region as fractions of the image, and LIME's fit quality (R^2 of its linear stand-in).
    """
    if explained_class not in CLASS_NAMES:
        raise ValueError("explained_class must be 'fake' or 'real'")
    try:
        from lime import lime_image
    except ImportError as exc:
        raise LimeUnavailable("LIME is not installed on the server (pip install lime).") from exc
    # lime 0.2.0.1 always draws a tqdm progress bar over its samples, which would fill the server
    # log; it has no option to turn it off, so its module-level tqdm is replaced by a pass-through.
    lime_image.tqdm = lambda iterable, *args, **kwargs: iterable
    detector, reason = ai_detector.load_detector()
    if detector is None:
        raise LimeUnavailable(reason or "The image detector is not available.")

    from PIL import Image

    with upright_image(image_path) as upright_path, Image.open(upright_path) as img:
        standard = ai_detector.standardise(img)
    width, height = standard.size
    left, top, right, bottom = ai_detector.crop_box(standard.size)
    crop = np.asarray(standard.crop((left, top, right, bottom)), dtype=np.uint8)

    label = ai_detector.CLASSES.index(explained_class)
    explanation = lime_image.LimeImageExplainer(random_state=0).explain_instance(
        crop, detector.resnet_probabilities, labels=(label,), top_labels=None, hide_color=0,
        num_samples=num_samples, batch_size=64,
    )
    weights = sorted(explanation.local_exp[label], key=lambda item: item[1], reverse=True)
    chosen = [segment for segment, weight in weights if weight > 0][:num_features]
    crop_mask = np.isin(explanation.segments, chosen)

    # Put the crop's mask back at its place in the standardised image (the crop may stick out by a
    # pixel on an image whose short side is exactly 224, so both sides are clipped).
    mask = np.zeros((height, width), dtype=bool)
    src_left, src_top = max(0, -left), max(0, -top)
    left, top, right, bottom = max(0, left), max(0, top), min(width, right), min(height, bottom)
    mask[top:bottom, left:right] = crop_mask[src_top:src_top + bottom - top, src_left:src_left + right - left]

    return {
        "mask": mask,
        "regions": len(chosen),
        "superpixels": int(len(np.unique(explanation.segments))),
        "fit": float(explanation.score),
        "num_samples": num_samples,
        "explained_class": explained_class,
        "analysed_region": ai_detector.AIImageDetector.analysed_region((width, height)),
    }


def lime_summary(result: dict) -> str:
    """Plain-language description of a LIME result for the result screen."""
    answer = CLASS_NAMES[result["explained_class"]]
    if not result["regions"]:
        return (
            f"LIME found no region that supported the answer \"{answer}\": hiding any part of the "
            "analysed centre did not move the detector's ResNet18 model towards it. This usually "
            "means ResNet18 leaned the other way."
        )
    summary = (
        f"LIME split the analysed centre into {result['superpixels']} regions, hid random groups of them "
        f"{result['num_samples']} times and watched how the detector's ResNet18 model responded. The "
        f"{result['regions']} regions outlined in green supported the answer \"{answer}\" most."
    )
    if result["fit"] < WEAK_FIT:
        summary += f" LIME's fit was weak ({result['fit']:.2f} out of 1), so treat these regions as rough hints."
    else:
        summary += f" LIME's fit was {result['fit']:.2f} out of 1."
    return summary + (
        " Like the heatmap, this explains ResNet18 only (one of the detector's three models), and it "
        "is not evidence about any news claim."
    )
