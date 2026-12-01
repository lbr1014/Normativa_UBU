from time import sleep
from unittest.mock import AsyncMock, patch

from app.main.code.extensions import db
from app.main.code.model.rag_query_state import RAGQueryState
from app.test.support import BaseAppTestCase


class ChatHistoryTest(BaseAppTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.create_user(email="historial@example.com")
        self.other = self.create_user(email="otra-persona@example.com")
        self.admin = self.create_user(email="admin-historial@example.com", is_admin=True)
        self.own_consultation = self.create_consulta(
            user=self.owner, pregunta="Pregunta propia", respuesta="Respuesta propia"
        )
        self.other_consultation = self.create_consulta(
            user=self.other, pregunta="Pregunta ajena", respuesta="Respuesta ajena"
        )
        self.create_consulta(user=self.admin, pregunta="Pregunta del administrador")

    def test_owner_can_delete_all_turns_and_their_completed_jobs(self):
        self.login(self.owner.email)
        root_id = self.own_consultation.id
        turn = self.create_consulta(user=self.owner, pregunta="Seguimiento")
        turn.conversation_id = root_id
        job = RAGQueryState(user_id=self.owner.id, question="Pregunta propia", status="done",
                            result_payload={"consulta_id": root_id})
        db.session.add(job)
        db.session.commit()
        turn_id, job_id = turn.id, job.id
        delete_url = f"/historial/{root_id}/borrar"

        page = self.client.get(f"/pagina_principal?consulta={root_id}")
        self.assertIn(delete_url.encode(), page.data)
        self.assertIn(b"ubu-chat-message ubu-chat-question", page.data)
        self.assertIn(b"ubu-chat-message ubu-chat-answer", page.data)
        self.assertEqual(self.client.get(delete_url).status_code, 405)
        response = self.client.post(delete_url, data={"selected": root_id}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Chat borrado", response.data)
        self.assertNotIn(b"Pregunta propia", response.data)
        for consultation_id in (root_id, turn_id):
            self.assertEqual(self.client.get(f"/pagina_principal?consulta={consultation_id}").status_code, 404)
        self.assertEqual(self.client.get(f"/rag/status/{job_id}").status_code, 404)

    def test_other_users_and_admin_cannot_delete_a_chat_they_do_not_own(self):
        delete_url = f"/historial/{self.own_consultation.id}/borrar"
        for user in (self.other, self.admin):
            with self.subTest(user=user.email):
                self.login(user.email)
                self.assertEqual(self.client.post(delete_url).status_code, 404)
                self.assertNotIn(delete_url.encode(), self.client.get("/pagina_principal?history_user=all").data)

    def test_chat_with_pending_follow_up_cannot_be_deleted(self):
        self.login(self.owner.email)
        root_id = self.own_consultation.id
        db.session.add(RAGQueryState(user_id=self.owner.id, conversation_id=root_id,
                                    question="Seguimiento", status="queued"))
        db.session.commit()
        response = self.client.post(f"/historial/{root_id}/borrar", follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Espera a que termine", response.data)
        self.assertIn(b"Respuesta propia", response.data)

    def test_user_cannot_expand_scope_or_open_another_users_answer(self):
        page = "/pagina_principal"
        self.assertEqual(self.client.get(page).status_code, 302)
        self.login(self.owner.email)

        own = self.client.get(f"{page}?history_user=all&consulta={self.own_consultation.id}")
        self.assertEqual(own.status_code, 200)
        self.assertIn(b"Respuesta propia", own.data)
        self.assertNotIn(b"Pregunta ajena", own.data)
        self.assertNotIn(b'id="history-user"', own.data)

        spoofed = self.client.get(
            f"{page}?history_user={self.other.id}&consulta={self.other_consultation.id}"
        )
        self.assertEqual(spoofed.status_code, 404)
        self.assertNotIn(b"Respuesta ajena", spoofed.data)

    def test_admin_can_switch_between_own_individual_and_global_history(self):
        self.login(self.admin.email)
        page = "/pagina_principal"

        own = self.client.get(page)
        self.assertIn(b'id="history-user"', own.data)
        self.assertIn(b"Pregunta del administrador", own.data)
        self.assertNotIn(b"Pregunta ajena", own.data)

        individual = self.client.get(
            f"{page}?history_user={self.other.id}&consulta={self.other_consultation.id}"
        )
        self.assertEqual(individual.status_code, 200)
        self.assertIn(b"Respuesta ajena", individual.data)
        self.assertNotIn(b"Pregunta propia", individual.data)

        overview = self.client.get(f"{page}?history_user=all")
        self.assertEqual(overview.status_code, 200)
        self.assertIn(b"Pregunta propia", overview.data)
        self.assertIn(b"Pregunta ajena", overview.data)


    def test_owner_can_continue_chat_and_history_groups_turns(self):
        self.login(self.owner.email)
        root = self.own_consultation
        url = f"/pagina_principal?consulta={root.id}"
        self.assertIn(b'name="conversation_id"', self.client.get(url).data)
        with patch("app.main.code.controllers.rag.routes.submit_tracked"):
            response = self.client.post("/rag/ask", data={
                "question": "Pregunta de seguimiento", "conversation_id": root.id,
            })
            self.assertEqual(response.status_code, 202)
            job = db.session.get(RAGQueryState, response.json["job_id"])
            self.assertEqual(job.conversation_id, root.id)
            forbidden = self.client.post("/rag/ask", data={
                "question": "Pregunta de seguimiento", "conversation_id": self.other_consultation.id,
            })
            self.assertEqual(forbidden.status_code, 404)

        turn = self.create_consulta(
            user=self.owner, pregunta="Pregunta de seguimiento", respuesta="Respuesta nueva"
        )
        turn.conversation_id = root.id
        db.session.commit()
        conversation = self.client.get(f"/pagina_principal?consulta={turn.id}")
        self.assertIn(b"Respuesta propia", conversation.data)
        self.assertIn(b"Respuesta nueva", conversation.data)
        self.assertIn(b'name="conversation_id"', conversation.data)
        self.assertNotIn(f"consulta={turn.id}".encode(), conversation.data)


    def test_follow_up_is_saved_by_rag_worker(self):
        self.login(self.owner.email)
        root = self.own_consultation
        root.pregunta = "¿Cómo solicitar el premio extraordinario de grado?"
        db.session.commit()
        page = self.client.get(f"/pagina_principal?consulta={root.id}")
        self.assertIn(b"<h1>Premio extraordinario de grado</h1>", page.data)
        self.assertIn("¿Cómo solicitar el premio extraordinario de grado?".encode(), page.data)
        with patch(
            "app.main.code.services.rag.service.obtener_mejor_chunk",
            new=AsyncMock(return_value={"answer": "Respuesta simulada", "retrieved": []}),
        ) as retrieve:
            response = self.client.post("/rag/ask", data={
                "question": "Que establece la normativa de seguimiento?",
                "conversation_id": root.id,
            })
            self.assertEqual(response.status_code, 202)
            for _ in range(50):
                job = self.client.get(f"/rag/status/{response.json['job_id']}").json
                if job["status"] in {"done", "failed"}:
                    break
                sleep(.05)
        self.assertEqual(job["status"], "done")
        self.assertEqual(retrieve.await_args.kwargs["conversation_topic"], "Premio extraordinario de grado")
        page = self.client.get(f"/pagina_principal?consulta={job['result']['consulta_id']}")
        self.assertIn(b"Respuesta propia", page.data)
        self.assertIn(b"Respuesta simulada", page.data)
