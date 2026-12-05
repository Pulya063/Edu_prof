from flask import Blueprint, Response, jsonify, request

from app.core.database import db
from app.core.dependencies import admin_required, get_current_user
from app.core.rate_limit import rate_limit
from app.models import User
from app.schemas import (
    RoadmapPreviewRequest,
    RoadmapTaskUpdate,
    WorkspaceCourseResponse,
    WorkspacePreferences,
    WorkspaceProfileUpdate,
    WorkspaceResourceResponse,
    WorkspaceStateResponse,
    WorkspaceUniversityDetailsResponse,
    WorkspaceUniversityResponse,
)
from app.services.workspace_service import WorkspaceService, preview_roadmap

blueprint = Blueprint("workspace", __name__)


@blueprint.get("")
@get_current_user
def get_workspace(user: User) -> Response:
    response = WorkspaceStateResponse.model_validate(WorkspaceService(db.session).state_for_user(user))
    return jsonify(response.model_dump(mode="json"))


@blueprint.patch("/profile")
@get_current_user
def update_profile(user: User) -> Response:
    payload = WorkspaceProfileUpdate.model_validate(request.get_json(silent=True) or {})
    response = WorkspaceStateResponse.model_validate(WorkspaceService(db.session).update_profile(user, payload.username, payload.profile))
    return jsonify(response.model_dump(mode="json"))


@blueprint.patch("/preferences")
@get_current_user
def update_preferences(user: User) -> Response:
    payload = WorkspacePreferences.model_validate(request.get_json(silent=True) or {})
    response = WorkspaceStateResponse.model_validate(WorkspaceService(db.session).update_preferences(user, payload))
    return jsonify(response.model_dump(mode="json"))


@blueprint.get("/universities")
@get_current_user
def list_universities(user: User) -> Response:
    args = request.args
    sort = (args.get("sort") or "relevance").strip()
    results = WorkspaceService(db.session).universities(
        (args.get("country") or "").strip(), (args.get("faculty") or "").strip(), (args.get("q") or "").strip(),
        limit=min(max(int(args.get("limit") or 24) if (args.get("limit") or "24").isdigit() else 24, 1), 60),
        # Several ?programme= values match universities offering any of them.
        programme=[value.strip()[:120] for value in args.getlist("programme") if value.strip()][:10], city=(args.get("city") or "").strip()[:120],
        has_fees=args.get("has_fees") == "1", sort=sort if sort in {"relevance", "name", "fee_low", "fee_high", "programmes"} else "relevance",
    )
    response = [WorkspaceUniversityResponse.model_validate(item).model_dump(mode="json") for item in results]
    return jsonify(response)


@blueprint.get("/universities/suggest")
@get_current_user
def suggest_universities(user: User) -> Response:
    """Type-ahead for the university search: names, cities or programmes matching what was typed."""
    from app.schemas import UniversitySuggestionsResponse

    field = (request.args.get("field") or "name").strip()
    if field not in {"name", "city", "programme"}:
        field = "name"
    items = WorkspaceService(db.session).university_suggestions(
        field, (request.args.get("q") or "").strip()[:120], (request.args.get("country") or "").strip()[:120]
    )
    return jsonify(UniversitySuggestionsResponse.model_validate({"field": field, "items": items}).model_dump(mode="json"))


@blueprint.post("/universities/lookup")
@rate_limit(10, 60, "university-lookup")
@get_current_user
def lookup_university(user: User) -> Response:
    """Look a university up in the official register (RAD-on / EDEBO) when the catalogue does not know it."""
    from app.schemas import UniversityLookupRequest, UniversityLookupResponse
    from app.services.register_facts_service import known_by_name

    payload = UniversityLookupRequest.model_validate(request.get_json(silent=True) or {})
    if known_by_name(db.session, payload.q, payload.country):
        return jsonify(UniversityLookupResponse(status="known").model_dump(mode="json"))
    from app.tasks.university_tasks import lookup_register_university

    try:
        task = lookup_register_university.apply_async((payload.q, payload.country), retry=False)
        return jsonify(UniversityLookupResponse(status="queued", task_id=task.id).model_dump(mode="json")), 202
    except Exception as error:  # No queue reachable (e.g. local run without Redis): look it up now.
        import logging

        logging.getLogger(__name__).warning("Lookup queue unavailable, running inline: %s", error)
        from app.services.register_facts_service import lookup

        try:
            found = lookup(db.session, payload.q, payload.country)
        except Exception as inline_error:
            logging.getLogger(__name__).warning("Register lookup failed: %s", inline_error)
            return jsonify(UniversityLookupResponse(status="unavailable", detail="The official register could not be reached. Try again later.").model_dump(mode="json")), 503
        return jsonify(UniversityLookupResponse(status="done", found=[{"id": f"db-{row.id}", "name": row.name} for row in found]).model_dump(mode="json"))


@blueprint.get("/universities/lookup/<string:task_id>")
@get_current_user
def lookup_university_status(task_id: str, user: User) -> Response:
    from app.core.celery_app import celery_app
    from app.schemas import UniversityLookupResponse

    result = celery_app.AsyncResult(task_id[:64])
    if result.state == "SUCCESS":
        value = result.result or {}
        response = UniversityLookupResponse(status="done", task_id=task_id, found=value.get("found", []))
    elif result.state in ("FAILURE", "REVOKED"):
        response = UniversityLookupResponse(status="failed", task_id=task_id, detail="The official register could not be reached. Try again later.")
    else:
        response = UniversityLookupResponse(status="running" if result.state in ("STARTED", "RETRY") else "queued", task_id=task_id)
    return jsonify(response.model_dump(mode="json"))


@blueprint.post("/resume/review")
@get_current_user
def review_resume(user: User) -> Response:
    """Check an uploaded CV against Dream Study's rubric. The file is read in memory and not stored."""
    from app.core.exceptions import AppError
    from app.services.resume_service import MAX_BYTES, evaluate, extract_text

    upload = request.files.get("file")
    if upload is None or not upload.filename:
        raise AppError("Choose a CV file to upload", status_code=400)
    content = upload.stream.read(MAX_BYTES + 1)
    state = WorkspaceService(db.session).state_for_user(user)
    target = (state.get("roadmap") or {}).get("target_job") or state["profile"].get("career_target")
    result = evaluate(extract_text(upload.filename, content), target, state["profile"].get("country"))
    return jsonify(result)


def _resume_context(user: User) -> tuple[str | None, str | None]:
    state = WorkspaceService(db.session).state_for_user(user)
    target = (state.get("roadmap") or {}).get("target_job") or state["profile"].get("career_target")
    return target, state["profile"].get("country")


@blueprint.get("/resume/saved")
@get_current_user
def get_saved_resume(user: User) -> Response:
    """What the user kept in memory: file name, date and last score. The text itself stays on the server."""
    return jsonify({"saved": WorkspaceService.saved_resume_summary(WorkspaceService.saved_resume(user))})


@blueprint.post("/resume/saved")
@get_current_user
def save_resume(user: User) -> Response:
    """Keep an uploaded CV for later: its extracted text is stored (not the file) and checked straight away."""
    from app.core.exceptions import AppError
    from app.services.resume_service import MAX_BYTES, evaluate, extract_text

    upload = request.files.get("file")
    if upload is None or not upload.filename:
        raise AppError("Choose a CV file to upload", status_code=400)
    text = extract_text(upload.filename, upload.stream.read(MAX_BYTES + 1))
    target, country = _resume_context(user)
    # The CV was just checked on screen with any AI suggestions; saving only needs the rubric score.
    review = evaluate(text, target, country, with_ai=False)
    service = WorkspaceService(db.session)
    saved = service.save_resume(user, upload.filename, text, review)
    return jsonify({"saved": service.saved_resume_summary(saved), "review": review})


@blueprint.post("/resume/saved/review")
@get_current_user
def review_saved_resume(user: User) -> Response:
    """Check the kept CV again, for example after the career target changed."""
    from app.core.exceptions import AppError
    from app.services.resume_service import evaluate

    saved = WorkspaceService.saved_resume(user)
    if not saved or not saved.get("text"):
        raise AppError("No CV is saved yet", status_code=404)
    target, country = _resume_context(user)
    return jsonify({"saved": WorkspaceService.saved_resume_summary(saved), "review": evaluate(saved["text"], target, country)})


@blueprint.delete("/resume/saved")
@get_current_user
def forget_resume(user: User) -> Response:
    WorkspaceService(db.session).forget_resume(user)
    return jsonify({"saved": None})


@blueprint.get("/specializations")
@get_current_user
def list_specializations(user: User) -> Response:
    """Programmes to pick from: of one university with its fees, or of a whole country."""
    from app.schemas import SpecializationsResponse
    from app.services.university_facts_service import specializations

    result = specializations(db.session, (request.args.get("country") or "").strip(), (request.args.get("university") or "").strip(), (request.args.get("q") or "").strip())
    return jsonify(SpecializationsResponse.model_validate(result).model_dump(mode="json"))


@blueprint.get("/universities/<string:university_id>")
@get_current_user
def get_university(university_id: str, user: User) -> Response:
    refresh = request.args.get("refresh") == "1" and user.is_admin
    result = WorkspaceService(db.session).university_details(university_id, refresh=refresh)
    response = WorkspaceUniversityDetailsResponse.model_validate(result)
    return jsonify(response.model_dump(mode="json"))


@blueprint.get("/courses")
@get_current_user
def list_courses(user: User) -> Response:
    results = WorkspaceService(db.session).courses(user, request.args.get("q") or "", request.args.get("level") or "", request.args.get("language") or "", request.args.get("format") or "")
    response = [WorkspaceCourseResponse.model_validate(item).model_dump(mode="json") for item in results]
    return jsonify(response)


@blueprint.get("/resources")
@get_current_user
def list_resources(user: User) -> Response:
    results = WorkspaceService(db.session).resources(request.args.get("q") or "", request.args.get("source") or "")
    response = [WorkspaceResourceResponse.model_validate(item).model_dump(mode="json") for item in results]
    return jsonify(response)


@blueprint.post("/courses/<string:course_id>/save")
@get_current_user
def save_course(course_id: str, user: User) -> Response:
    response = WorkspaceCourseResponse.model_validate(WorkspaceService(db.session).set_course_saved(user, course_id, True))
    return jsonify(response.model_dump(mode="json"))


@blueprint.delete("/courses/<string:course_id>/save")
@get_current_user
def unsave_course(course_id: str, user: User) -> Response:
    response = WorkspaceCourseResponse.model_validate(WorkspaceService(db.session).set_course_saved(user, course_id, False))
    return jsonify(response.model_dump(mode="json"))


@blueprint.post("/roadmap/preview")
@get_current_user
@admin_required
def roadmap_preview(user: User) -> Response:
    payload = RoadmapPreviewRequest.model_validate(request.get_json(silent=True) or {})
    return jsonify(preview_roadmap(payload))


@blueprint.patch("/roadmaps/<int:roadmap_id>/tasks/<string:task_id>")
@get_current_user
@admin_required
def update_roadmap_task(roadmap_id: int, task_id: str, user: User) -> Response:
    payload = RoadmapTaskUpdate.model_validate(request.get_json(silent=True) or {})
    return jsonify(WorkspaceService(db.session).update_roadmap_task(user, roadmap_id, task_id, payload.completed))
