"""
Autora: Lydia Blanco Ruiz
Script para las rutas de consulta RAG, seguimiento de estado y cancelaciÃ³n de consultas.
"""

import asyncio

from flask import (
    abort,
    current_app,
    jsonify,
    redirect,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue
from flask_login import current_user, login_required

from app.main.code.extensions import db
from app.main.code.forms import EmptyForm, RAGQueryForm
from app.main.code.inetrnacionalizacion.tarduccion import (
    get_locale,
    localize_runtime_message,
    t,
    translate_for,
)
from app.main.code.model.consulta import Consulta
from app.main.code.model.rag_query_state import RAGQueryState
from app.main.code.services.async_tasks import cancel_tracked, executor, submit_tracked
from app.main.code.services.rag.PrototipoRAG import (
    QueryCancelledError,
    resolve_rag_llm_model,
)
from app.main.code.services.rag.service import rag_answer, validate_question

from . import rag_bp


@rag_bp.get("/")
@login_required
def rag_page() -> ResponseReturnValue:
    return redirect(url_for("main.pag_principal"))


def get_user_job_or_404(job_id: int) -> RAGQueryState:
    """
    Obtiene una consulta asÃ­ncrona del usuario actual o aborta.

    Args:
        job_id: Identificador de la consulta asÃ­ncrona.

    Returns:
        Estado de la consulta RAG perteneciente al usuario autenticado.

    Raises:
        werkzeug.exceptions.NotFound: Si no existe o no pertenece al usuario.
    """
    job = RAGQueryState.query.filter_by(id=job_id, user_id=int(current_user.id)).first()
    if not job:
        abort(404)
    return job


def _get_active_job(user_id: int) -> RAGQueryState | None:
    """
    Obtiene la consulta RAG activa (en estado "queued" o "running") para un usuario dado, si existe.

    Args:
        user_id (int): Identificador del usuario para el cual se busca una consulta RAG activa.

    Returns:
        RAGQueryState | None: La consulta RAG activa para el usuario dado, o None si no existe.
    """
    return (
        RAGQueryState.query.filter(
            RAGQueryState.user_id == int(user_id),
            RAGQueryState.status.in_(["queued", "running"]),
            RAGQueryState.cancel_requested.is_(False),
        )
        .order_by(RAGQueryState.created_at.desc())
        .first()
    )


@rag_bp.post("/ask")
@login_required
def rag_ask() -> ResponseReturnValue:
    """
    Crea o reutiliza una consulta RAG asÃ­ncrona.

    Returns:
        Respuesta JSON con el identificador del trabajo creado o reutilizado.
    """
    form = RAGQueryForm()
    if not form.validate_on_submit():
        return jsonify({"error": t("rag.invalid_question")}), 400

    question = (form.question.data or "").strip()
    model_name = resolve_rag_llm_model(form.model.data)
    current_lang = get_locale()
    invalid = validate_question(question, lang=current_lang)
    if invalid:
        return jsonify({"error": invalid.get("answer") or t("rag.invalid_question")}), 400

    conversation = None
    if "conversation_id" in request.form:
        conversation_id = request.form.get("conversation_id", type=int)
        if conversation_id is None or not 1 <= conversation_id <= 2_147_483_647:
            abort(404)
        conversation = Consulta.query.filter_by(
            id=conversation_id, user_id=int(current_user.id), conversation_id=None,
        ).with_for_update().first_or_404()

    active_job = _get_active_job(int(current_user.id))

    if active_job:
        requested = conversation.id if conversation else None
        if active_job.conversation_id != requested:
            return jsonify({"error": t("chat.other_query_running")}), 409
        return jsonify({"job_id": active_job.id, "reused": True}), 202

    job = RAGQueryState(
        user_id=int(current_user.id),
        question=question,
        conversation_id=conversation.id if conversation else None,
        model_name=model_name,
        status="queued",
        message=t("rag.queued"),
        result_payload=None,
        error=None,
        cancel_requested=False,
    )
    db.session.add(job)
    db.session.commit()

    app_obj = current_app._get_current_object()
    submit_tracked(
        executor,
        "rag",
        job.id,
        run_rag_query_async,
        app_obj,
        job.id,
        int(current_user.id),
        current_lang,
    )

    return jsonify({"job_id": job.id}), 202


@rag_bp.get("/status/<int:job_id>")
@login_required
def rag_status(job_id: int) -> ResponseReturnValue:
    """
    Devuelve el estado de una consulta RAG.

    Args:
        job_id: Identificador de la consulta asÃ­ncrona.

    Returns:
        Respuesta JSON con estado, mensaje, error y resultado.
    """
    job = get_user_job_or_404(job_id)
    return jsonify(
        {
            "status": job.status,
            "message": localize_runtime_message(job.message),
            "error": job.error,
            "result": job.result_payload,
            "cancel_requested": bool(job.cancel_requested),
        }
    )

@rag_bp.get("/active")
@login_required
def rag_active() -> ResponseReturnValue:
    """
    Devuelve el job RAG activo del usuario autenticado (si existe).
    Se usa para reanudar el polling de la UI tras recargar la pÃ¡gina.

    Returns:
        Respuesta JSON con el identificador y estado del job activo, o null si no hay
    """
    active_job = (
        RAGQueryState.query.filter(
            RAGQueryState.user_id == int(current_user.id),
            RAGQueryState.status.in_(["queued", "running"]),
            RAGQueryState.cancel_requested.is_(False),
        )
        .order_by(RAGQueryState.created_at.desc())
        .first()
    )

    if "conversation_id" in request.args and active_job:
        requested = request.args.get("conversation_id", 0, type=int) or None
        if active_job.conversation_id != requested:
            active_job = None

    if not active_job:
        return jsonify({"job_id": None}), 200

    return jsonify({"job_id": active_job.id, "status": active_job.status}), 200

@rag_bp.post("/cancel/<int:job_id>")
@login_required
def rag_cancel(job_id: int) -> ResponseReturnValue:
    """
    Solicita la cancelaciÃ³n de una consulta RAG.

    Args:
        job_id: Identificador de la consulta asÃ­ncrona.

    Returns:
        Respuesta JSON con el estado actualizado.
    """
    form = EmptyForm()
    if not form.validate_on_submit():
        return jsonify({"error": t("errors.bad_request_message")}), 400

    job = get_user_job_or_404(job_id)

    if job.status in {"done", "failed", "cancelled"}:
        return jsonify({"status": job.status, "message": localize_runtime_message(job.message)}), 200

    job.mark_cancel_requested(t("rag.cancelling"))

    if job.status == "queued":
        cancel_tracked(job_type="rag", tracked_job_id=job.id)
        job.mark_cancelled()

    db.session.commit()

    return jsonify({"status": job.status, "message": localize_runtime_message(job.message)}), 202

def run_rag_query_async(app, job_id: int, user_id: int, lang: str = "es") -> None:
    """
    Ejecuta una consulta RAG dentro de un contexto de aplicaciÃ³n.

    Args:
        app: AplicaciÃ³n Flask usada para abrir el contexto.
        job_id: Identificador de la consulta asÃ­ncrona.
        user_id: Identificador del usuario propietario.
        lang: Idioma usado para mensajes de estado.
    """
    with app.app_context():
        job = db.session.get(RAGQueryState, job_id)
        if not job or job.user_id != user_id:
            return

        try:
            if job.cancel_requested:
                job.mark_cancelled(message=translate_for(lang, "rag.cancelled"))
                db.session.commit()
                return

            job.mark_running(message=translate_for(lang, "rag.starting"))
            job.result_payload = None
            db.session.commit()

            def should_cancel() -> bool:
                db.session.refresh(job)
                return job.should_cancel()

            def on_status(message: str) -> None:
                db.session.refresh(job)
                if job.status in {"done", "failed", "cancelled"}:
                    return

                job.set_message(message)
                db.session.commit()

            result = asyncio.run(
                rag_answer(
                    job.question,
                    model=job.model_name,
                    should_cancel=should_cancel,
                    on_status=on_status,
                    user_id=user_id,
                    lang=lang,
                    **({"conversation_id": job.conversation_id} if job.conversation_id else {}),
                )
            )

            db.session.refresh(job)

            if job.cancel_requested:
                job.mark_cancelled(message=localize_runtime_message("Consulta cancelada.", lang))
                db.session.commit()
                return
            if result.get("consulta_id") and not job.conversation_id:
                root = Consulta.query.filter_by(
                    id=result["consulta_id"], user_id=user_id, conversation_id=None,
                ).with_for_update().first()
                if root is None:
                    db.session.delete(job)
                    db.session.commit()
                    return
            job.mark_result(result, message=localize_runtime_message("Consulta finalizada.", lang))
            db.session.commit()
        except QueryCancelledError:
            db.session.rollback()
            job = db.session.get(RAGQueryState, job_id)
            if job:
                job.mark_cancelled(message=localize_runtime_message("Consulta cancelada.", lang))
                db.session.commit()
        except Exception as exc:
            db.session.rollback()
            job = db.session.get(RAGQueryState, job_id)
            if job:
                job.mark_failed(exc, message=localize_runtime_message("La consulta ha fallado.", lang))
                db.session.commit()
            app.logger.exception("Error en run_rag_query_async")
        finally:
            db.session.remove()
