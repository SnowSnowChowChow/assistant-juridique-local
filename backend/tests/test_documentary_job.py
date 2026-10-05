from __future__ import annotations

import io
import json
import time
from unittest.mock import AsyncMock

import pytest
from conftest import csrf
from docx import Document
from fastapi.testclient import TestClient

from app.providers.interfaces import Evidence
from app.services import get_services


def test_documentary_word_job_keeps_manual_canvas_generation(
    client: TestClient, admin: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    services = get_services()
    monkeypatch.setattr(services.settings, "answer_mode", "documentary")
    passage = "PASSAGE-DOCUMENTAIRE-TEST : cette source et ses dispositions sont fictives."
    answer = AsyncMock(return_value=(
        f"Passages documentaires\n\n[S1]\n\n{passage}",
        [Evidence(id="S1", title="Source fictive de recette", text=passage)],
        False,
    ))
    monkeypatch.setattr(services.agent, "answer", answer)

    template_document = Document()
    template_document.add_paragraph("{{corps}}")
    template_bytes = io.BytesIO()
    template_document.save(template_bytes)
    uploaded = client.post(
        "/api/v1/templates",
        headers=csrf(client),
        data={
            "name": "Courrier avocat - canevas",
            "version": "documentary-job-test",
            "field_mapping_json": json.dumps({"corps": "{{corps}}"}),
        },
        files={"file": (
            "canevas-test.docx",
            template_bytes.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )},
    )
    assert uploaded.status_code == 201, uploaded.text
    template_id = uploaded.json()["id"]
    try:
        assert template_id in {
            item["id"] for item in client.get("/api/v1/templates").json()
        }
        previous_documents = client.get("/api/v1/generated-documents").json()
        conversation = client.post(
            "/api/v1/conversations",
            headers=csrf(client),
            json={"title": "Recette documentaire Word"},
        )
        assert conversation.status_code == 201, conversation.text
        question = (
            "Quels textes encadrent la protection fonctionnelle d'un fonctionnaire "
            "titulaire de l'État ? Génère la réponse en document Word."
        )
        queued = client.post(
            f"/api/v1/conversations/{conversation.json()['id']}/messages",
            headers=csrf(client),
            json={"content": question},
        )
        assert queued.status_code == 202, queued.text
        for _ in range(50):
            job = client.get(f"/api/v1/jobs/{queued.json()['id']}").json()
            if job["status"] in {"complete", "failed"}:
                break
            time.sleep(0.1)
        assert job["status"] == "complete", job
        answer.assert_awaited_once()
        assert answer.await_args.kwargs["question"] == question
        detail = client.get(
            f"/api/v1/conversations/{conversation.json()['id']}"
        ).json()
        response = detail["messages"][-1]
        assert response["status"] == "complete"
        assert passage in response["content"]
        assert "/generated-documents/" not in response["content"]
        assert response["sources"][0]["excerpt"] == passage
        assert client.get("/api/v1/generated-documents").json() == previous_documents

        manual_text = "Madame,\nCe contenu a été saisi et validé manuellement."
        generated = client.post(
            "/api/v1/generated-documents",
            headers=csrf(client),
            json={
                "template_id": template_id,
                "filename": "courrier-manuel-test.docx",
                "fields": {"corps": manual_text},
                "export_pdf": False,
            },
        )
        assert generated.status_code == 201, generated.text
        assert generated.json()["template_id"] == template_id
        assert generated.json()["pdf_status"] == "not_requested"
        downloaded = client.get(
            f"/api/v1/generated-documents/{generated.json()['id']}/docx"
        )
        assert downloaded.status_code == 200, downloaded.text
        rendered = Document(io.BytesIO(downloaded.content))
        assert rendered.paragraphs[0].text == manual_text
        assert passage not in rendered.paragraphs[0].text
    finally:
        removed = client.delete(f"/api/v1/templates/{template_id}", headers=csrf(client))
        assert removed.status_code == 204, removed.text
