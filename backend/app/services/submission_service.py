from pathlib import Path
import json
import logging
from typing import List, Optional

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload, selectinload

from app.ai.image import lime_explain
from app.ai.image.ai_detector import LABEL_REAL
from app.ai.image.explain import explain_image, save_region_overlay
from app.ai.image.lime_explain import LimeUnavailable, explain_with_lime, lime_summary
from app.ai.pipeline import (
    BRANCH_IMAGE_PAIR,
    evaluate,
    ocr_summary,
    run_image_pipeline,
    run_text_pipeline,
)
from app.ai.text.language_detection import detect_language
from app.config import settings
from app.models.dispute import Dispute
from app.models.explainability import Explainability
from app.models.image_submission import ImageSubmission
from app.models.submission import Submission
from app.models.text_submission import TextSubmission
from app.models.user import User
from app.utils.storage import ensure_visible, persist

logger = logging.getLogger(__name__)


def _highlighted_words_json(explanation: Optional[dict]) -> Optional[str]:
    if explanation and explanation["highlighted_words"]:
        return json.dumps(explanation["highlighted_words"], ensure_ascii=False)
    return None


def create_text_submission(db: Session, user_id: int, input_text: str) -> Submission:
    """
    Creates a text submission record, runs the text pipeline and the evaluation
    step, and stores all results to the database.
    """
    text = run_text_pipeline(input_text)
    ai_result, text_explanation = text["classification"], text["explanation"]
    language = ai_result.get("detected_language") or detect_language(input_text)
    evaluation = evaluate("text", text)

    submission = Submission(
        user_id=user_id,
        submission_type="text",
        detected_language=language,
        combined_risk_score=evaluation["combined_risk_score"],
        final_label=evaluation["final_label"],
        final_label_source="AI",
    )
    db.add(submission)
    db.flush()  # Get submission.id before committing

    db.add(TextSubmission(
        submission_id=submission.id,
        input_text=input_text,
        detected_language=language,
        text_prediction=ai_result.get("prediction"),
        text_confidence=ai_result.get("confidence"),
    ))
    db.add(Explainability(
        submission_id=submission.id,
        highlighted_words=_highlighted_words_json(text_explanation),
        explanation_summary=(text_explanation["summary"] if text_explanation else ai_result.get("summary")),
        model_version=ai_result["model_version"],
    ))

    db.commit()
    return get_submission_by_id(db, submission_id=submission.id, user_id=user_id)


def create_image_submission(
    db: Session,
    user_id: int,
    image_path: str,
    original_filename: str,
    mime_type: str,
    file_size_bytes: int,
) -> Submission:
    """
    Runs the image pipeline on the stored upload: OCR (and, with usable text, the text
    classifier) AND the AI-or-real detector with its Grad-CAM heatmap. Every part is stored
    separately; only the text classification sets the verdict and risk.
    """
    abs_image_path = str(Path(settings.UPLOAD_DIR).resolve() / image_path)
    result = run_image_pipeline(abs_image_path)
    branch, ocr_result, img_result = result["branch"], result["ocr"], result["image"]
    text_ai = result["text"]["classification"] if result["text"] else None
    text_explanation = result["text"]["explanation"] if result["text"] else None
    evaluation = evaluate(branch, result["text"])

    submission = Submission(
        user_id=user_id,
        submission_type="image",
        detected_language=ocr_result.get("language"),
        combined_risk_score=evaluation["combined_risk_score"],
        final_label=evaluation["final_label"],
        final_label_source="AI",
    )
    db.add(submission)
    db.flush()

    db.add(ImageSubmission(
        submission_id=submission.id,
        image_path=image_path,
        original_filename=original_filename,
        mime_type=mime_type,
        file_size_bytes=file_size_bytes,
        ocr_text=ocr_result.get("text"),
        ocr_confidence=ocr_result.get("confidence"),
        ocr_status=ocr_result.get("status"),
        detected_language=ocr_result.get("language"),
        text_prediction=(text_ai.get("prediction") if text_ai else None),
        text_confidence=(text_ai.get("confidence") if text_ai else None),
        image_score=img_result.get("image_score"),
        manipulation_prediction=img_result.get("manipulation_prediction"),
    ))

    # The heatmap is rendered from the detector's Grad-CAM map over the original upload.
    # A rendering failure is reported, never replaced by a placeholder image.
    gradcam_error = img_result.get("gradcam_error")
    heatmap_relative_path = None
    heatmap_file = None  # set once a heatmap may exist on disk, so a later failure can remove it
    if img_result.get("attribution_map") is not None:
        candidate = f"explanations/{submission.id}_heatmap.png"
        heatmap_file = Path(settings.UPLOAD_DIR).resolve() / candidate
        try:
            visual = explain_image(
                abs_image_path,
                attribution_map=img_result["attribution_map"],
                output_path=heatmap_file,
                region=img_result.get("analysed_region"),
            )
            if visual.get("heatmap_path"):
                heatmap_relative_path = candidate
        except Exception:
            logger.exception("Could not render the Grad-CAM heatmap for submission %s", submission.id)
            gradcam_error = "the heatmap image could not be rendered"

    try:
        # Summarize each part; nothing is inferred beyond what a model returned.
        explanation_parts = [ocr_summary(ocr_result, branch)]
        if branch == BRANCH_IMAGE_PAIR:
            if text_ai and not text_ai.get("is_stub"):
                explanation_parts.append(text_explanation["summary"] if text_explanation else text_ai["summary"])
            else:
                explanation_parts.append(f"The extracted text could not be classified: {text_ai['summary']}")
        if img_result.get("summary"):
            explanation_parts.append(img_result["summary"])
        if heatmap_relative_path:
            explanation_parts.append(
                "The Grad-CAM heatmap shows what the detector's ResNet18 model saw as evidence for the "
                "image-authenticity answer above (it does not cover the detector's other two models); it does "
                "not show edits and does not say whether a claim is true."
            )
        elif not img_result.get("is_stub"):
            explanation_parts.append(f"Grad-CAM heatmap unavailable: {gradcam_error or 'no map was produced'}.")
        if branch != BRANCH_IMAGE_PAIR:
            explanation_parts.append("No news claim was checked, so there is no fake-news verdict for this image.")

        if branch == BRANCH_IMAGE_PAIR:
            model_version = f"img-pair:{text_ai['model_version']}" if text_ai else "img-pair"
        else:
            model_version = img_result.get("model_version") or "image-model-unavailable"
        db.add(Explainability(
            submission_id=submission.id,
            highlighted_words=_highlighted_words_json(text_explanation),
            heatmap_path=heatmap_relative_path,
            explanation_summary=" ".join(explanation_parts),
            model_version=model_version[:50],
        ))

        db.commit()
    except Exception:
        # Nothing of a failed submission may stay behind: its rows are rolled back and its heatmap
        # file removed here, whichever step failed; the router then deletes the upload.
        db.rollback()
        if heatmap_file is not None:
            heatmap_file.unlink(missing_ok=True)
        raise
    return get_submission_by_id(db, submission_id=submission.id, user_id=user_id)


def create_lime_explanation(db: Session, submission_id: int, user: User) -> Submission:
    """Explain an image check's authenticity answer with LIME, once; later calls return the stored result.

    Owners and administrators may ask. LIME explains the class the detector showed, so it needs a
    completed detector run. A result with no supporting region is stored too (summary, no image).
    """
    owner_filter = None if user.role == "admin" else user.id
    submission = get_submission_by_id(db, submission_id=submission_id, user_id=owner_filter)
    image = submission.image_submission
    if image is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="LIME explains image checks only.")
    explanation = submission.explainability
    if explanation is not None and (explanation.lime_path or explanation.lime_summary):
        return submission
    if image.image_score is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The image detector did not analyse this picture, so there is nothing for LIME to explain.",
        )
    if settings.LIME_NUM_SAMPLES == 0:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="LIME is turned off on this server.")

    upload_root = Path(settings.UPLOAD_DIR).resolve()
    source = (upload_root / image.image_path).resolve()
    if not source.is_relative_to(upload_root) or not ensure_visible(source):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The uploaded image is no longer available.")
    explained_class = "real" if image.manipulation_prediction == LABEL_REAL else "fake"
    try:
        result = explain_with_lime(
            source, explained_class, num_samples=settings.LIME_NUM_SAMPLES, num_features=settings.LIME_NUM_FEATURES,
        )
    except LimeUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except Exception:
        logger.exception("LIME failed for submission %s", submission.id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="LIME could not explain this image.")

    relative = f"explanations/{submission.id}_lime.png" if result["regions"] else None
    output = upload_root / relative if relative else None
    try:
        if output is not None:
            save_region_overlay(source, result["mask"], output, region=result["analysed_region"])
        if explanation is None:  # rows saved by very old versions may have none
            explanation = Explainability(submission_id=submission.id, model_version=lime_explain.METHOD_VERSION)
            db.add(explanation)
        explanation.lime_path = relative
        explanation.lime_summary = lime_summary(result)
        db.commit()
    except Exception:
        db.rollback()
        if output is not None:
            output.unlink(missing_ok=True)
        logger.exception("Could not save the LIME result for submission %s", submission.id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="LIME could not explain this image.")
    persist()
    return get_submission_by_id(db, submission_id=submission.id, user_id=owner_filter)


def get_submission_by_id(db: Session, submission_id: int, user_id: Optional[int]) -> Submission:
    """Fetches a single submission by ID. Pass user_id to enforce ownership,
    or None for administrator access."""
    query = (
        db.query(Submission)
        .options(
            joinedload(Submission.text_submission),
            joinedload(Submission.image_submission),
            joinedload(Submission.explainability),
        )
        .filter(Submission.id == submission_id)
    )
    if user_id is not None:
        query = query.filter(Submission.user_id == user_id)
    sub = query.first()
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Submission {submission_id} not found.",
        )
    return sub


def get_user_submissions(
    db: Session,
    user_id: int,
    skip: int = 0,
    limit: int = 50,
) -> List[Submission]:
    """Returns a paginated list of submissions for the given user, newest first."""
    return (
        db.query(Submission)
        .options(
            joinedload(Submission.text_submission),
            joinedload(Submission.image_submission),
            selectinload(Submission.disputes),
        )
        .filter(Submission.user_id == user_id)
        # id breaks ties between rows saved in the same instant, so pages never overlap or skip.
        .order_by(Submission.created_at.desc(), Submission.id.desc())
        .offset(skip)
        .limit(min(limit, 100))
        .all()
    )


def count_user_submissions(db: Session, user_id: int) -> int:
    return db.query(func.count(Submission.id)).filter(Submission.user_id == user_id).scalar() or 0


def _admin_query(db: Session, filters: Optional[dict] = None):
    """Submissions for the admin console, narrowed by the optional filters:
    final_label (Fake/Real/Uncertain), submission_type (text/image), disputed (bool) and
    user_email (case-insensitive part of the submitter's email)."""
    filters = filters or {}
    query = db.query(Submission)
    if filters.get("final_label"):
        query = query.filter(Submission.final_label == filters["final_label"])
    if filters.get("submission_type"):
        query = query.filter(Submission.submission_type == filters["submission_type"])
    if filters.get("disputed") is not None:
        has_dispute = Submission.disputes.any()
        query = query.filter(has_dispute if filters["disputed"] else ~has_dispute)
    if filters.get("user_email"):
        # The search text is matched literally: LIKE wildcards in it are escaped with "!".
        needle = filters["user_email"].strip().lower()
        needle = needle.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        query = query.filter(Submission.user.has(func.lower(User.email).like(f"%{needle}%", escape="!")))
    return query


def get_all_submissions(db: Session, skip: int = 0, limit: int = 50, filters: Optional[dict] = None) -> List[Submission]:
    """Return paginated (optionally filtered) submissions for the protected administrator console."""
    return (
        _admin_query(db, filters)
        .options(
            joinedload(Submission.user),
            joinedload(Submission.text_submission),
            joinedload(Submission.image_submission),
            joinedload(Submission.explainability),
            selectinload(Submission.disputes),
        )
        .order_by(Submission.created_at.desc(), Submission.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def count_all_submissions(db: Session, filters: Optional[dict] = None) -> int:
    return _admin_query(db, filters).with_entities(func.count(Submission.id)).scalar() or 0


def get_admin_stats(db: Session) -> dict:
    """Totals for the admin dashboard, counted in the database (not from one page of rows)."""
    by_label = dict(db.query(Submission.final_label, func.count(Submission.id)).group_by(Submission.final_label).all())
    by_type = dict(db.query(Submission.submission_type, func.count(Submission.id)).group_by(Submission.submission_type).all())
    dispute_status = dict(db.query(Dispute.status, func.count(Dispute.id)).group_by(Dispute.status).all())
    return {
        "users": db.query(func.count(User.id)).scalar() or 0,
        "submissions": sum(by_label.values()),
        "submissions_by_label": by_label,
        "submissions_by_type": by_type,
        "admin_overrides": db.query(func.count(Submission.id)).filter(Submission.final_label_source == "Admin").scalar() or 0,
        "disputes": {
            "total": sum(dispute_status.values()),
            "pending": dispute_status.get("pending", 0),
            "reviewed": sum(count for status, count in dispute_status.items() if status != "pending"),
        },
    }
