"""Rutas de acceso al chat y al historial de Documentación UBU."""

from math import ceil

from flask import Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload, load_only

from app.main.code.extensions import db
from app.main.code.forms import RAGQueryForm
from app.main.code.model.rag_query_state import RAGQueryState
from app.main.code.inetrnacionalizacion import t
from app.main.code.model.consulta import Consulta
from app.main.code.model.user import User

from . import main_bp


@main_bp.post("/historial/<int:conversation_id>/borrar")
@login_required
def delete_conversation(conversation_id: int) -> Response:
    if not 1 <= conversation_id <= 2_147_483_647:
        abort(404)
    owner_id = int(current_user.id)
    owned = Consulta.query.filter_by(user_id=owner_id)
    root = owned.filter_by(id=conversation_id, conversation_id=None).with_for_update().first_or_404()
    turns = owned.filter(
        (Consulta.id == root.id) | (Consulta.conversation_id == root.id),
    ).all()
    jobs = RAGQueryState.query.filter_by(user_id=owner_id).filter(
        (RAGQueryState.conversation_id == root.id)
        | RAGQueryState.result_payload["consulta_id"].as_integer().in_([turn.id for turn in turns])
    )
    if jobs.filter(RAGQueryState.status.in_(["queued", "running"])).first():
        db.session.rollback()
        flash(t("chat.delete_busy"), "warning")
        selected_id = root.id
    else:
        jobs.delete(synchronize_session=False)
        for turn in turns:
            db.session.delete(turn)
        db.session.commit()
        flash(t("chat.deleted"), "success")
        selected_id = request.form.get("selected", type=int)
        if selected_id in {turn.id for turn in turns}:
            selected_id = None

    return redirect(url_for(
        "main.pag_principal",
        history_user=request.form.get("history_user") if current_user.is_admin else None,
        page=request.form.get("page", 1, type=int),
        consulta=selected_id,
    ), code=303)


def paginate_consultas(base_query, per_page=10) -> tuple:
    """
    Aplica pÃ¡ginaciÃ³n estÃ¡ndar a una query de consultas.

    Extrae del request.args el nÃºmero de pÃ¡ginas y aplica filtrado por usuario
    si el usuario actual no es administrador. Devuelve los elementos pÃ¡ginados
    con informaciÃ³n de pÃ¡ginass.

    Args:
        base_query (Query): Consulta SQLAlchemy base a pÃ¡ginar.
        per_page (int, optional): Elementos por pÃ¡ginas. Defaults to 10.

    Returns:
        tuple: Tupla con (items, page, total_pages, total_consultas).
    """
    page = request.args.get("page", 1, type=int)
    page = max(page, 1)

    # Si no es admin, filtrar por usuario
    if not getattr(current_user, "is_admin", False):
        base_query = base_query.filter(
            Consulta.user_id == int(current_user.id)
        )

    total_consultas = base_query.count()
    total_pages = max(1, ceil(total_consultas / per_page))

    page = min(page, total_pages)

    items = (
        base_query
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )

    return items, page, total_pages, total_consultas


@main_bp.route("/")
def inicio() -> Response:
    endpoint = "main.pag_principal" if current_user.is_authenticated else "auth.login"
    return redirect(url_for(endpoint))


@main_bp.route("/pagina_principal")
@login_required
def pag_principal() -> str:
    owner_id = int(current_user.id)
    history_user = str(owner_id)
    history_users = []
    history_query = Consulta.query

    if current_user.is_admin:
        history_users = User.query.order_by(User.nombre, User.id).all()
        requested_user = request.args.get("history_user", history_user)
        if requested_user == "all" or any(str(user.id) == requested_user for user in history_users):
            history_user = requested_user

    if history_user != "all":
        history_query = history_query.filter_by(user_id=int(history_user))

    selected = None
    if "consulta" in request.args:
        selected_id = request.args.get("consulta", type=int)
        if selected_id is None or not 1 <= selected_id <= 2_147_483_647:
            abort(404)
        selected = history_query.filter_by(id=selected_id).first_or_404()

    conversation = []
    if selected:
        root_id = selected.conversation_id or selected.id
        conversation = history_query.filter(
            Consulta.user_id == selected.user_id,
            (Consulta.id == root_id) | (Consulta.conversation_id == root_id),
        ).order_by(Consulta.id).all()
        selected = conversation[0]

    history, history_page, history_total_pages, _ = paginate_consultas(
        history_query.filter(Consulta.conversation_id.is_(None)).options(
            load_only(Consulta.id, Consulta.pregunta, Consulta.user_id),
            joinedload(Consulta.user).load_only(User.nombre),
        ).order_by(Consulta.created_at.desc(), Consulta.id.desc()),
        per_page=20,
    )
    return render_template(
        "rag.html",
        form=RAGQueryForm(),
        history=history,
        history_page=history_page,
        history_total_pages=history_total_pages,
        history_user=history_user if current_user.is_admin else None,
        history_users=history_users,
        selected=selected,
        conversation=conversation,
        history_includes_owner=history_user in {str(owner_id), "all"},
    )
