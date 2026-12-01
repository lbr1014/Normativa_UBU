"""
Autora: Lydia Blanco Ruiz
Script con pruebas unitarias de la aplicación, relacionadas con la gestión del historial de consultas RAG y la generación de estadísticas 
para la interfaz de administración. Las pruebas verifican la paginación de consultas, la construcción de métricas de uso, 
la comparación de actividad entre usuarios, la elaboración de mapas geográficos de usuarios y la recuperación de metadatos asociados 
a los fragmentos utilizados durante las consultas. Su objetivo es garantizar la correcta generación de información analítica y 
de seguimiento a partir de los datos almacenados por el sistema.
"""

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from flask_login import login_user

from app.main.code.controllers.main.routes import (
    paginate_consultas,
)
from app.main.code.model.consulta import Consulta
from app.test.support import BaseAppTestCase


class MainRoutesUnitTest(BaseAppTestCase):
    def test_paginate_consultas_normalizes_page_and_filters_regular_user(self):
        """
        Verifica que la paginación de consultas normaliza correctamente el número de página solicitado y limita los 
        resultados a las consultas del usuario autenticado cuando este no es administrador.
        """
        user = self.create_user(email="regular-page@example.com")
        other = self.create_user(email="other-page@example.com")
        own_consulta = self.create_consulta(user)
        self.create_consulta(other)

        with self.app.test_request_context("/history?page=-4"):
            login_user(user)
            items, page, total_pages, total_consultas = paginate_consultas(Consulta.query.order_by(Consulta.id.asc()))

        self.assertEqual(items, [own_consulta])
        self.assertEqual(page, 1)
        self.assertEqual(total_pages, 1)
        self.assertEqual(total_consultas, 1)

    def test_paginate_consultas_caps_page_and_keeps_admin_scope(self):
        """
        Comprueba que la paginación ajusta automáticamente páginas fuera de rango y permite a los administradores visualizar 
        consultas de todos los usuarios.
        """
        admin = self.create_user(email="admin-page@example.com", is_admin=True)
        user = self.create_user(email="regular-admin-page@example.com")
        self.create_consulta(admin)
        second = self.create_consulta(user)

        with self.app.test_request_context("/history?page=99"):
            login_user(admin)
            items, page, total_pages, total_consultas = paginate_consultas(
                Consulta.query.order_by(Consulta.id.asc()),
                per_page=1,
            )

        self.assertEqual(items, [second])
        self.assertEqual(page, 2)
        self.assertEqual(total_pages, 2)
        self.assertEqual(total_consultas, 2)
