"""
Autora: Lydia Blanco Ruiz
Script con pruebas de integracion adicionales para cubrir la evaluación del sistema y la gestión de consultas activas. Su objetivo es 
verificar el funcionamiento de los endpoints encargados de recuperar evaluaciones recientes, consultar resultados detallados de 
evaluaciones finalizadas y detectar consultas RAG actualmente en ejecución. Las pruebas cubren distintos escenarios de éxito y error,
incluyendo ficheros inexistentes, rutas inválidas, resultados corruptos y evaluaciones incompletas.
"""

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from app.main.code.extensions import db
from app.main.code.model.rag_query_state import RAGQueryState
from app.test.support import BaseAppTestCase


class RAGRoutesEvaluationAdditionalCoverageIntegrationTest(BaseAppTestCase):
    def setUp(self):
        """
        Inicializa el entorno de pruebas creando un usuario autenticado que será utilizado durante las pruebas de los endpoints 
        de evaluación RAG.
        """
        super().setUp()
        self.user = self.create_user(email="rag-eval@example.com")
        self.login(self.user.email)

    def test_rag_active_returns_none_and_active_job(self):
        """
        Verifica la consulta de trabajos RAG activos, comprobando tanto el caso en el que no existen tareas en ejecución como la 
        recuperación correcta de una consulta activa.
        """
        none = self.client.get("/rag/active", headers={"Accept": "application/json"})
        self.assertEqual(none.status_code, 200)
        self.assertEqual(none.get_json(), {"job_id": None})

        job = RAGQueryState(user_id=self.user.id, question="q", status="running", cancel_requested=False)
        db.session.add(job)
        db.session.commit()
        active = self.client.get("/rag/active", headers={"Accept": "application/json"})
        self.assertEqual(active.status_code, 200)
        self.assertEqual(active.get_json()["job_id"], job.id)
