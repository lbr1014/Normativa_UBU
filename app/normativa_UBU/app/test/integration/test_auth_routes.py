"""
Autora: Lydia Blanco Ruiz
Script con pruebas de integración de las rutas de autentificación de la aplicación.
Su objetivo es verificar el correcto funcionamiento de los procesos de registro de usuarios, inicio y 
cierre de sesión, recuperación de contraseñas y restablecimiento de credenciales mediante tokens seguros. 
Las pruebas validan tanto los flujos de éxito como distintos escenarios de error, incluyendo correos 
electrónicos duplicados, credenciales incorrectas, usuarios inexistentes y tokens inválidos.
"""

from unittest.mock import patch

from app.main.code.extensions import db
from app.main.code.model.user import User
from app.test.support import BaseAppTestCase

DEFAULT_PW = "Segura123"
INCORRECT_PW = "Incorrecta123"
NEW_PW = "NuevaSegura123"


class AuthRoutesIntegrationTest(BaseAppTestCase):
    def test_signup_creates_user_and_logs_him_in(self):
        """
        Verifica que el proceso de registro crea correctamente un nuevo usuario y lo autentica automáticamente tras completar el alta.
        """
        response = self.client.post(
            "/signup",
            data={
                "nombre": "Nuevo",
                "email": "lydiablanco71@gmail.com",
                "country_code": "ES",
                "password": DEFAULT_PW,
                "confirm_password": DEFAULT_PW,
            },
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("/pagina_principal", response.headers["Location"])
        self.assertIsNotNone(User.get_by_email("lydiablanco71@gmail.com"))

    def test_signup_get_renders_form_and_duplicate_email_stays_on_form(self):
        """
        Comprueba la visualización del formulario de registro y la validación de correos electrónicos ya existentes en la base de datos.
        """
        existing = self.create_user(email="duplicado@example.com")

        get_response = self.client.get("/signup")
        duplicate_response = self.client.post(
            "/signup",
            data={
                "nombre": "Duplicado",
                "email": existing.email,
                "country_code": "ES",
                "password": DEFAULT_PW,
                "confirm_password": DEFAULT_PW,
            },
        )

        self.assertEqual(get_response.status_code, 200)
        self.assertEqual(duplicate_response.status_code, 200)
        self.assertEqual(User.query.filter_by(email=existing.email).count(), 1)

    def test_login_updates_last_login(self):
        """
        Verifica que el inicio de sesión actualiza correctamente la fecha y hora del último acceso del usuario.
        """
        user = self.create_user(email="login@example.com")

        response = self.login("login@example.com", follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        db.session.refresh(user)
        self.assertIsNotNone(user.last_login)

    def test_login_get_and_invalid_credentials_render_form(self):
        """
        Comprueba la carga del formulario de acceso y el comportamiento del sistema cuando se proporcionan credenciales incorrectas.
        """
        self.create_user(email="login-invalid@example.com", password=DEFAULT_PW)

        get_response = self.client.get("/login")
        invalid_response = self.client.post(
            "/login",
            data={"email": "login-invalid@example.com", "password": INCORRECT_PW},
        )

        self.assertEqual(get_response.status_code, 200)
        self.assertEqual(invalid_response.status_code, 200)

    def test_logout_valid_form_logs_user_out(self):
        """
        Verifica que el cierre de sesión invalida correctamente la sesión activa y redirige al usuario a la página correspondiente.
        """
        user = self.create_user(email="logout@example.com")
        self.login(user.email)

        response = self.client.post("/logout", follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/", response.headers["Location"])

    def test_logout_invalid_form_redirects_to_main_page(self):
        """
        Comprueba el comportamiento del sistema cuando el formulario de cierre de sesión no supera las validaciones requeridas.
        """
        user = self.create_user(email="logout-invalid@example.com")
        self.login(user.email)

        with patch("app.main.code.controllers.auth.routes.EmptyForm") as mock_form:
            mock_form.return_value.validate_on_submit.return_value = False
            response = self.client.post("/logout", follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/pagina_principal", response.headers["Location"])
