"""Language-aware routing to the separately trained text models.

Every text with words is classified; nothing is refused because of its language or its words.
Links and email addresses are not words: a text that is only links gets an explicit Uncertain.

| Input                                          | Model                                         |
|------------------------------------------------|-----------------------------------------------|
| Urdu script, up to LONG_TEXT_WORDS words       | Urdu XLM-R (Hook and Bait)                    |
| Urdu script, longer (full articles)            | TF-IDF + Logistic Regression (FIRE 2021)      |
| Mixed script, mostly Urdu letters              | the Urdu models, as above                     |
| Roman Urdu, English, other or unclear Latin    | Roman Urdu XLM-R (512-token limit)            |
| No words (only links, digits or symbols)       | none: an explicit Uncertain result            |
| Mostly another script (Hindi, Chinese, ...)    | none: an explicit Uncertain result            |

English has no model of its own. It goes to the Roman Urdu XLM-R (a multilingual XLM-R large,
fine-tuned on Roman Urdu news only), and the result says so: it is less reliable than Roman Urdu.
Long Urdu text falls back to the XLM-R model (truncated) when the TF-IDF file is missing.
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from app.ai.text import long_articles, xlmr
from app.ai.text.language_detection import detect_language
from app.config import settings

logger = logging.getLogger(__name__)
UNAVAILABLE_MODEL_VERSION = "text-model-unavailable"
# Word count above which Urdu text goes to the long-article model (KHABARNAZAR_LONG_TEXT_WORDS).
LONG_TEXT_WORDS = settings.LONG_TEXT_WORDS
SUPPORTED_TEXT_LANGUAGES = {"urdu", "roman_urdu"}
ARABIC_SCRIPT = ("\u0600", "\u06ff")
# Web links and email addresses carry letters but no claim to check ("https://example.com/news/1").
_LINKS = re.compile(r"(?:https?://|www\.)\S+|\S+@\S+\.\S+", re.IGNORECASE)


def without_links(text: str) -> str:
    return _LINKS.sub(" ", text)


# Letters the models were trained on: Arabic script (Urdu) and Latin (Roman Urdu; English goes to
# the same model). Both blocks include their presentation forms / accented letters.
_ARABIC_BLOCKS = (("؀", "ۿ"), ("ݐ", "ݿ"), ("ﭐ", "﷿"), ("ﹰ", "﻿"))


def _readable_letter(character: str) -> bool:
    return character < "ɐ" or any(low <= character <= high for low, high in _ARABIC_BLOCKS)


def unsupported_script(text: str) -> bool:
    """True when most letters are in a script no model was trained on (Devanagari, Chinese, ...).

    Such text used to go to the Roman Urdu model, which then returned a confident but meaningless
    Real/Fake; it now gets an explicit Uncertain instead.
    """
    letters = [character for character in without_links(text) if character.isalpha()]
    return bool(letters) and sum(map(_readable_letter, letters)) / len(letters) < 0.5

# Shown with results when the text is not plain Urdu or Roman Urdu, so the reader knows how it
# was read (English has no checker of its own and goes to the Roman Urdu one).
ROUTING_NOTES = {
    "english": " KhabarNazar is built for Urdu and Roman Urdu, so results for English text are less reliable.",
    "unknown": " The language was not clear, so the text was checked as Roman Urdu.",
}
REMINDER = " This is an AI estimate, not a fact-check: confirm important news with trusted sources."
LONG_ARTICLE_NOTE = " Long articles are checked as a whole."


def is_uncertain(prediction: dict) -> bool:
    """True when a Real/Fake result is too close to a coin flip to report (UNCERTAIN_BELOW)."""
    confidence = prediction.get("confidence")
    return confidence is not None and float(confidence) < settings.UNCERTAIN_BELOW


def verdict_summary(prediction: dict, truncated: bool = False, words: bool = False) -> str:
    """Plain-language explanation of a Real/Fake result: what it means and how sure the AI is."""
    confidence = float(prediction["confidence"])
    # One decimal, like the Score shown beside this text in the app (99.7%, not a rounded 100%).
    percent = f"{confidence * 100:.1f}"
    if is_uncertain(prediction):
        lean = "fake" if prediction["prediction"] == "Fake" else "genuine"
        summary = (
            f"The AI could not decide: it leaned only slightly towards {lean} news ({percent}%), "
            "so the result is Uncertain."
        )
        if truncated:
            summary += " The text is long, so only its first part was checked."
        if words:
            summary += " The highlighted words below had the biggest effect on its lean."
        return summary
    lead = "This looks like fake or misleading news." if prediction["prediction"] == "Fake" else "This looks like genuine news."
    if confidence >= 0.9:
        certainty = f" The AI is highly confident ({percent}%)."
    elif confidence >= 0.7:
        certainty = f" The AI is fairly confident ({percent}%)."
    else:
        certainty = f" The AI is unsure ({percent}%), so treat this result with caution."
    summary = lead + certainty
    if truncated:
        summary += " The text is long, so only its first part was checked."
    if words:
        summary += " The highlighted words below had the biggest effect on this result."
    return summary


def model_language(text: str, detected: str) -> Optional[str]:
    """Which trained model reads this text: "urdu" or "roman_urdu". None only with no letters.

    Detection only labels the text; it never stops it from being classified.
    """
    letters = [character for character in without_links(text) if character.isalpha()]
    if not letters:
        return None
    if detected in SUPPORTED_TEXT_LANGUAGES:
        return detected
    urdu_letters = sum(ARABIC_SCRIPT[0] <= character <= ARABIC_SCRIPT[1] for character in letters)
    return "urdu" if urdu_letters / len(letters) >= 0.5 else "roman_urdu"


def routing_note(detected: str, route: str) -> str:
    """A sentence saying which model read the text when it is not plain Urdu or Roman Urdu."""
    if detected == "mixed":
        name = "Urdu" if route == "urdu" else "Roman Urdu"
        return f" The text mixes Urdu and English script, so it was checked as {name}."
    return ROUTING_NOTES.get(detected, "")


def _unavailable(language: str, reason: str) -> dict:
    return {
        "prediction": "Uncertain",
        "confidence": None,
        "fake_probability": None,
        "summary": reason,
        "model_version": UNAVAILABLE_MODEL_VERSION,
        "detected_language": language,
        "is_stub": True,
        "status": "unavailable",
        "input_truncated": False,
    }


def classifier_for_language(language: str):
    """Return the classifier for a model language ("urdu" or "roman_urdu"; see model_language)."""
    script = xlmr.LANGUAGE_TO_MODEL.get(language)
    if script is None:
        return None, None, None
    try:
        classifier, reason = xlmr.get_classifier(script)
    except Exception:
        logger.exception("Could not initialize %s XLM-R classifier", script)
        return script, None, "The text classifier could not be started. Check backend logs."
    return script, classifier, reason


def long_article_model(text: str, language: str):
    """The long-article TF-IDF pipeline when it should handle this text, else None."""
    if language != "urdu" or not long_articles.is_long(text):
        return None
    pipeline, reason = long_articles.get_model()
    if pipeline is None:
        logger.info("Long Urdu text goes to the XLM-R model: %s", reason)
    return pipeline


def predict_text(text: str, language: Optional[str] = None, detected_language: Optional[str] = None) -> dict:
    """Classify any text that has letters with the trained model for its script.

    `language` is accepted for existing callers, but the text itself decides the model, so OCR
    tags such as `en`/`ur` cannot route text to the wrong checkpoint. `detected_language` is
    detect_language(text) when the caller already computed it (saves a second detection).
    """
    if not isinstance(text, str) or not text.strip():
        return _unavailable("unknown", "Enter some text before submitting it for analysis.")

    resolved_language = detected_language or detect_language(text)
    route = model_language(text, resolved_language)
    if route is None:
        return _unavailable(resolved_language, "The text has no words to classify (only links, numbers or symbols).")
    if unsupported_script(text):
        return _unavailable(
            resolved_language,
            "The text is mostly in a script KhabarNazar cannot read. It checks Urdu and Roman Urdu "
            "(and, less reliably, English), so no result was given.",
        )
    note = routing_note(resolved_language, route)
    script, classifier, reason = classifier_for_language(route)
    pipeline = long_article_model(text, route)
    if pipeline is not None:
        try:
            result = long_articles.predict(pipeline, text)
            return {
                **result,
                "detected_language": resolved_language,
                "summary": verdict_summary(result) + LONG_ARTICLE_NOTE + note + REMINDER,
                "model_language": route,
            }
        except Exception:
            logger.exception("Long-article Urdu model inference failed; using the Urdu XLM-R model")
    if classifier is None:
        language_name = "Urdu" if script == "urdu" else "Roman Urdu"
        return _unavailable(resolved_language, reason or f"The trained {language_name} classifier is unavailable.")

    try:
        result = classifier.predict(text)
        if result.get("prediction") not in {"Real", "Fake"}:
            raise ValueError("XLM-R returned a label outside its verified label mapping")
        if result.get("confidence") is None or result.get("fake_probability") is None:
            raise ValueError("XLM-R returned no score")
        return {
            **result,
            "detected_language": resolved_language,
            "summary": verdict_summary(result, truncated=bool(result.get("input_truncated"))) + note + REMINDER,
            "model_language": route,
            "is_stub": False,
            "status": "completed",
        }
    except Exception:
        logger.exception("%s XLM-R inference failed", script)
        return _unavailable(resolved_language, f"The trained {script.replace('_', ' ')} classifier could not complete the check.")
