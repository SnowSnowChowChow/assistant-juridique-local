from __future__ import annotations

import io
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import csrf
from docx import Document
from fastapi.testclient import TestClient

from app.config import Settings
from app.orchestration.clarification import CLARIFICATION_PROMPT
from app.services import get_services


def test_state_changes_require_csrf(client: TestClient, admin: dict[str, object]) -> None:
    response = client.post("/api/v1/conversations", json={"title": "Sans jeton"})
    assert response.status_code == 403


def test_account_lockout_and_session_revocation(
    client: TestClient, admin: dict[str, object]
) -> None:
    password = "Phrase-Verrouillage-42!"
    created = client.post(
        "/api/v1/users",
        headers=csrf(client),
        json={
            "username": "locked.user",
            "display_name": "Compte verrouillable",
            "password": password,
            "role": "user",
        },
    )
    assert created.status_code == 201, created.text
    locked = TestClient(client.app)
    for _ in range(5):
        failure = locked.post(
            "/api/v1/auth/login",
            json={"username": "locked.user", "password": "Mauvaise-Phrase-42!"},
        )
        assert failure.status_code == 401
    assert (
        locked.post(
            "/api/v1/auth/login", json={"username": "locked.user", "password": password}
        ).status_code
        == 423
    )

    revocation_password = "Phrase-Revocation-43!"
    revoked_user = client.post(
        "/api/v1/users",
        headers=csrf(client),
        json={
            "username": "revoked.user",
            "display_name": "Compte révocable",
            "password": revocation_password,
            "role": "user",
        },
    )
    assert revoked_user.status_code == 201, revoked_user.text
    session = TestClient(client.app)
    login = session.post(
        "/api/v1/auth/login",
        json={"username": "revoked.user", "password": revocation_password},
    )
    assert login.status_code == 200
    assert session.post("/api/v1/auth/logout", headers=csrf(session)).status_code == 204
    assert session.get("/api/v1/auth/me").status_code == 401


def test_setup_login_and_user_isolation(client: TestClient, admin: dict[str, object]) -> None:
    created = client.post(
        "/api/v1/users",
        headers=csrf(client),
        json={
            "username": "agent.one",
            "display_name": "Agent One",
            "password": "Phrase-Secrete-78!Longue",
            "role": "user",
        },
    )
    assert created.status_code == 201, created.text
    admin_conversation = client.post(
        "/api/v1/conversations",
        headers=csrf(client),
        json={"title": "Dossier confidentiel"},
    )
    assert admin_conversation.status_code == 201

    other = TestClient(client.app)
    login = other.post(
        "/api/v1/auth/login",
        json={"username": "agent.one", "password": "Phrase-Secrete-78!Longue"},
    )
    assert login.status_code == 200
    hidden = other.get(f"/api/v1/conversations/{admin_conversation.json()['id']}")
    assert hidden.status_code == 404


def test_conversation_job_reaches_completion(client: TestClient, admin: dict[str, object]) -> None:
    conversation = client.post(
        "/api/v1/conversations", headers=csrf(client), json={"title": "Question CGFP"}
    ).json()
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        headers=csrf(client),
        json={"content": "Quel texte est applicable ?", "attachment_ids": []},
    )
    assert response.status_code == 202, response.text
    job = response.json()
    for _ in range(40):
        current = client.get(f"/api/v1/jobs/{job['id']}").json()
        if current["status"] in {"complete", "failed"}:
            break
        time.sleep(0.1)
    assert current["status"] == "complete", current
    detail = client.get(f"/api/v1/conversations/{conversation['id']}").json()
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]
    assert "Mode de démonstration" in detail["messages"][1]["content"]
    assert isinstance(detail["messages"][1]["response_seconds"], int)
    assert detail["messages"][1]["response_seconds"] >= 0


def test_agent_asks_for_status_then_reuses_original_question(
    client: TestClient, admin: dict[str, object]
) -> None:
    conversation = client.post(
        "/api/v1/conversations",
        headers=csrf(client),
        json={"title": "Accident de service"},
    ).json()

    def send_and_wait(content: str) -> None:
        response = client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            headers=csrf(client),
            json={"content": content, "analysis_mode": "flash"},
        )
        assert response.status_code == 202, response.text
        for _ in range(40):
            job = client.get(f"/api/v1/jobs/{response.json()['id']}").json()
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.1)
        assert job["status"] == "complete", job

    send_and_wait("J'ai un nouvel agent en arrêt pour accident imputable au service : quel statut saisir ?")
    detail = client.get(f"/api/v1/conversations/{conversation['id']}").json()
    assert detail["messages"][-1]["status"] == "clarification"
    assert "titulaire, stagiaire ou contractuel" in detail["messages"][-1]["content"]

    send_and_wait("Je ne sais pas")
    detail = client.get(f"/api/v1/conversations/{conversation['id']}").json()
    assert detail["messages"][-1]["status"] == "clarification"
    assert "service RH" in detail["messages"][-1]["content"]

    send_and_wait("J'ai vérifié : il est contractuel de l'État")
    detail = client.get(f"/api/v1/conversations/{conversation['id']}").json()
    assert detail["messages"][-1]["status"] == "complete"
    assert "Mode de démonstration" in detail["messages"][-1]["content"]


def test_model_clarification_reuses_the_original_case(
    client: TestClient, admin: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = get_services().agent.llm
    original_complete = llm.complete

    async def controlled_complete(messages, **kwargs):
        if messages[0]["content"] == CLARIFICATION_PROMPT:
            if "Précisions déjà données : Aucune" in messages[-1]["content"]:
                return '{"ask": true, "questions": ["À quelle date votre contrat a-t-il été signé ?"]}'
            return '{"ask": false, "questions": []}'
        return await original_complete(messages, **kwargs)

    monkeypatch.setattr(llm, "complete", controlled_complete)
    conversation = client.post(
        "/api/v1/conversations", headers=csrf(client), json={"title": "Contrat à rompre"}
    ).json()

    for content in (
        "Je dois rompre mon contrat, quelle procédure suivre ?",
        "Il a été signé le 3 septembre 2025.",
    ):
        response = client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            headers=csrf(client),
            json={"content": content},
        )
        assert response.status_code == 202, response.text
        for _ in range(40):
            job = client.get(f"/api/v1/jobs/{response.json()['id']}").json()
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.1)
        assert job["status"] == "complete", job

    detail = client.get(f"/api/v1/conversations/{conversation['id']}").json()
    assert detail["messages"][1]["status"] == "clarification"
    assert "date votre contrat" in detail["messages"][1]["content"]
    assert detail["messages"][3]["status"] == "complete"
    assert "Mode de démonstration" in detail["messages"][3]["content"]


def test_disp_case_uses_known_branch_and_passes_context_to_model(
    client: TestClient, admin: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = get_services().agent
    settings = Settings(
        _env_file=None,
        organization_name="DISP Grand Est",
        organization_unit="DRHRS",
        organization_domain="administration pénitentiaire",
        public_service_branch="fonction publique d'État",
    )
    monkeypatch.setattr(agent, "settings", settings)
    original_complete = agent.llm.complete
    model_prompts: list[str] = []

    async def capture_complete(messages, **kwargs):
        model_prompts.append(messages[0]["content"])
        return await original_complete(messages, **kwargs)

    monkeypatch.setattr(agent.llm, "complete", capture_complete)
    conversation = client.post(
        "/api/v1/conversations", headers=csrf(client), json={"title": "Surveillant accidenté"}
    ).json()

    for content in (
        "Un surveillant est tombé dans les escaliers en service et est en arrêt. Quel statut pour son CMO ?",
        "Il est fonctionnaire titulaire. L'imputabilité de l'accident au service "
        "n'a pas encore été reconnue ; le dossier est en cours d'instruction.",
    ):
        response = client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            headers=csrf(client),
            json={"content": content},
        )
        assert response.status_code == 202, response.text
        for _ in range(40):
            job = client.get(f"/api/v1/jobs/{response.json()['id']}").json()
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.1)
        assert job["status"] == "complete", job

    detail = client.get(f"/api/v1/conversations/{conversation['id']}").json()
    question = detail["messages"][1]
    assert question["status"] == "clarification"
    assert "titulaire, stagiaire ou contractuel" in question["content"]
    assert "imputabilité" in question["content"]
    assert "territoriale ou hospitalière" not in question["content"]
    assert detail["messages"][3]["status"] == "complete"
    assert any(
        "DISP Grand Est" in prompt
        and "DRHRS" in prompt
        and "CMO" in prompt
        and "PFNA" in prompt
        for prompt in model_prompts
    )


def test_document_upload_is_encrypted_and_downloadable(
    client: TestClient, admin: dict[str, object]
) -> None:
    response = client.post(
        "/api/v1/documents",
        headers=csrf(client),
        data={"category": "temporary"},
        files={"file": ("situation.txt", b"Situation administrative de test", "text/plain")},
    )
    assert response.status_code == 201, response.text
    downloaded = client.get(f"/api/v1/documents/{response.json()['id']}/download")
    assert downloaded.content == b"Situation administrative de test"


def test_reference_document_is_searchable_and_source_is_retrievable(
    client: TestClient, admin: dict[str, object]
) -> None:
    reference = client.post(
        "/api/v1/documents",
        headers=csrf(client),
        data={"category": "reference"},
        files={
            "file": (
                "reference-mobilite.txt",
                "Article TEST-1\nLa mobilité administrative obéit à la règle de test sourcée.".encode(),
                "text/plain",
            )
        },
    )
    assert reference.status_code == 201, reference.text
    search = client.post(
        "/api/v1/legal/search", json={"query": "mobilité administrative", "limit": 10}
    )
    assert search.status_code == 200, search.text
    assert search.json()
    source_id = search.json()[0]["id"]
    source = client.get(f"/api/v1/legal/sources/{source_id}")
    assert source.status_code == 200, source.text
    assert source.json()["id"] == source_id


def test_template_generation(client: TestClient, admin: dict[str, object]) -> None:
    document = Document()
    document.add_paragraph("Objet : {{objet}}")
    buffer = io.BytesIO()
    document.save(buffer)
    upload = client.post(
        "/api/v1/templates",
        headers=csrf(client),
        data={
            "name": "Note test",
            "version": "1",
            "field_mapping_json": '{"objet":"{{objet}}"}',
        },
        files={
            "file": (
                "note.docx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert upload.status_code == 201, upload.text
    generated = client.post(
        "/api/v1/generated-documents",
        headers=csrf(client),
        json={
            "template_id": upload.json()["id"],
            "filename": "note-generee",
            "fields": {"objet": "Mobilité"},
            "export_pdf": False,
        },
    )
    assert generated.status_code == 201, generated.text
    downloaded = client.get(f"/api/v1/generated-documents/{generated.json()['id']}/docx")
    assert downloaded.status_code == 200
    result = Document(io.BytesIO(downloaded.content))
    assert "Mobilité" in "\n".join(item.text for item in result.paragraphs)


def test_three_users_are_queued_without_cross_user_leak(
    client: TestClient, admin: dict[str, object]
) -> None:
    users: list[tuple[TestClient, str]] = []
    for index in range(3):
        username = f"queue.user{index}"
        password = f"Phrase-Queue-{index}-Secrete!"
        created = client.post(
            "/api/v1/users",
            headers=csrf(client),
            json={
                "username": username,
                "display_name": f"Utilisateur {index}",
                "password": password,
                "role": "user",
            },
        )
        assert created.status_code == 201, created.text
        session = TestClient(client.app)
        login = session.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )
        assert login.status_code == 200, login.text
        conversation = session.post(
            "/api/v1/conversations",
            headers=csrf(session),
            json={"title": f"Dossier isolé {index}"},
        )
        assert conversation.status_code == 201, conversation.text
        users.append((session, conversation.json()["id"]))

    def submit(item: tuple[TestClient, str]):
        session, conversation_id = item
        return session.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=csrf(session),
            json={"content": "Question juridique simultanée", "attachment_ids": []},
        )

    with ThreadPoolExecutor(max_workers=3) as executor:
        responses = list(executor.map(submit, users))
    assert all(response.status_code == 202 for response in responses)

    for (session, _), response in zip(users, responses, strict=True):
        job_id = response.json()["id"]
        for _ in range(60):
            job = session.get(f"/api/v1/jobs/{job_id}").json()
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.1)
        assert job["status"] == "complete", job

    first_client, first_conversation = users[0]
    second_client, _ = users[1]
    assert first_client.get(f"/api/v1/conversations/{first_conversation}").status_code == 200
    assert second_client.get(f"/api/v1/conversations/{first_conversation}").status_code == 404
