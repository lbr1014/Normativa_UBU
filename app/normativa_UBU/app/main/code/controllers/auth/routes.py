"""
Autora: Lydia Blanco Ruiz
Script para las rutas de autenticación, registro, cierre de sesión.
"""

from flask import redirect, render_template, url_for
from flask.typing import ResponseReturnValue
from flask_login import login_required, login_user, logout_user

from app.main.code.countries import normalize_country_code
from app.main.code.extensions import db
from app.main.code.forms import (
    EmptyForm,
    LoginForm,
    SignupForm,
)
from app.main.code.inetrnacionalizacion.tarduccion import t

from ...model.user import User
from . import auth_bp

MAIN_PAGE_ENDPOINT = "main.pag_principal"


@auth_bp.get("/login")
@auth_bp.post("/login")
def login() -> ResponseReturnValue:
    """
    Muestra y procesa el formulario de inicio de sesión.

    Returns:
        Respuesta HTML del formulario o redirección al área principal.
    """
    form = LoginForm()

    if form.validate_on_submit():
        email = form.email.data.lower().strip()
        password = form.password.data

        user = User.get_by_email(email)

        if user and user.check_password(password):
            user.update_last_login()
            db.session.commit()
            login_user(user)
            return redirect(url_for(MAIN_PAGE_ENDPOINT))

        form.password.errors.append(t("auth.invalid_credentials"))

    return render_template("login.html", form=form)

@auth_bp.post("/logout")
@login_required
def logout() -> ResponseReturnValue:
    """
    Cierra la sesión del usuario autenticado mediante POST con CSRF.

    Returns:
        Redirección a la página de inicio o al área principal si el CSRF no es
        válido.
    """
    form = EmptyForm()
    if not form.validate_on_submit():
        return redirect(url_for(MAIN_PAGE_ENDPOINT))
    logout_user()
    return redirect(url_for("main.inicio"))

@auth_bp.get("/signup")
@auth_bp.post("/signup")
def singup() -> ResponseReturnValue:
    """
    Muestra y procesa el formulario de registro.

    Returns:
        Respuesta HTML del formulario o redirección al área principal.
    """
    form = SignupForm()

    if form.validate_on_submit():
        nombre = form.nombre.data.strip()
        email = form.email.data.lower().strip()
        country_code = normalize_country_code(form.country_code.data)
        password = form.password.data

        if User.get_by_email(email):
            form.email.errors.append(t("auth.email_exists"))
            return render_template("singup.html", form=form)

        user = User(nombre=nombre, email=email, country_code=country_code)
        user.set_password(password)
        user.update_last_login()

        db.session.add(user)
        db.session.commit()

        login_user(user)
        return redirect(url_for(MAIN_PAGE_ENDPOINT))

    return render_template("singup.html", form=form)
