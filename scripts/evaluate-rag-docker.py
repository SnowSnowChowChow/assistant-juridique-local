"""Recette du RAG réel sur six questions générales, sans historique utilisateur.

À lancer seulement après la reconstruction de l'index, serveur API arrêté
(le stockage Qdrant local accepte un seul processus). Les modèles configurés
doivent déjà être en cache ; Ollama reste joignable sur le réseau Docker prévu.

Exemple : python /app/scripts/evaluate-rag-docker.py
Le rapport contient les réponses et sources complètes pour une revue humaine.
Les contrôles automatiques ne constituent pas une validation juridique.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.orchestration.citations import NO_SOURCE_WARNING, citation_keys, validate_citations
from app.services import get_services
from app.storage.database import close_database

QUESTIONS = (
    (
        "conges_annuels",
        "Pour un fonctionnaire titulaire de la fonction publique d'État travaillant "
        "à temps complet, quelles sont les règles générales des congés annuels : "
        "durée, calcul des droits, organisation et report ? Présenter les textes "
        "officiels disponibles et les limites ; aucun dossier individuel n'est soumis.",
    ),
    (
        "citis",
        "Pour un fonctionnaire titulaire de la fonction publique d'État dont "
        "l'imputabilité de l'accident au service est déjà reconnue par l'administration, "
        "quelles sont les règles générales du congé pour invalidité temporaire "
        "imputable au service (CITIS), notamment les droits à congé, la rémunération "
        "et les contrôles ? Aucun dossier individuel n'est soumis.",
    ),
    (
        "temps_de_travail",
        "Pour un fonctionnaire titulaire de la fonction publique d'État travaillant "
        "à temps complet, quelles sont les règles générales de durée et "
        "d'organisation du temps de travail, les garanties minimales et les limites "
        "des dérogations ? Distinguer le cadre général des régimes particuliers "
        "qui nécessiteraient d'autres textes ; aucun dossier individuel n'est soumis.",
    ),
    (
        "protection_fonctionnelle",
        "Pour un fonctionnaire titulaire de la fonction publique d'État, quelles "
        "sont les conditions générales de la protection fonctionnelle et les "
        "obligations de l'administration face aux attaques ou aux poursuites "
        "liées aux fonctions ? Distinguer faute de service et faute personnelle "
        "sans présumer la qualification d'un cas concret ; aucun dossier "
        "individuel n'est soumis.",
    ),
    (
        "discipline",
        "Pour un fonctionnaire titulaire de la fonction publique d'État, quelles "
        "sont les garanties générales de la procédure disciplinaire : information "
        "de l'agent, accès au dossier, défense, conseil de discipline, motivation "
        "et voies de recours ? Distinguer les règles selon la sanction lorsque "
        "les sources le permettent ; aucun dossier individuel n'est soumis.",
    ),
    (
        "execution_jugement_administratif",
        "Dans le cadre général d'un litige concernant un fonctionnaire titulaire "
        "de la fonction publique d'État, quelles sont les obligations de "
        "l'administration pour exécuter un jugement du tribunal administratif et "
        "les mécanismes généraux d'injonction ou d'astreinte ? Expliquer pourquoi "
        "les mesures concrètes dépendent du dispositif du jugement. Il s'agit "
        "d'une présentation générale ; aucun jugement ni dossier individuel "
        "n'est soumis.",
    ),
)

COUNT_TABLES = (
    "users", "conversations", "messages", "message_sources", "jobs",
    "generated_documents", "attachments", "legal_documents", "legal_versions", "legal_chunks",
)
LIMITS_PATTERN = re.compile(
    r"\b(incertitudes?|limites?|réserves?|non vérifi\w*|à vérifier|"
    r"vérification|insuffis\w*|validation humaine|source suffisamment fiable)\b",
    re.IGNORECASE,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_default(value: Any) -> str:
    if isinstance(value, (date, datetime, Path)):
        return value.isoformat() if isinstance(value, (date, datetime)) else str(value)
    raise TypeError(f"Type non sérialisable : {type(value).__name__}.")


def save_report(path: Path, report: dict[str, Any]) -> None:
    """Publie un JSON complet par remplacement atomique, jamais un fichier partiel."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, default=json_default)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


async def database_counts(db: AsyncSession) -> dict[str, int]:
    # Les noms sont une liste fixe du schéma, jamais des arguments utilisateur.
    counts = {
        table: int(await db.scalar(text(f'SELECT count(*) FROM "{table}"')) or 0)
        for table in COUNT_TABLES
    }
    counts["internal_legal_documents"] = int(
        await db.scalar(text("SELECT count(*) FROM legal_documents WHERE is_internal != 0"))
        or 0
    )
    return counts


def require_empty_history(counts: dict[str, int]) -> None:
    if counts["users"] or counts["conversations"]:
        raise RuntimeError("La recette exige zéro compte et zéro conversation.")
    if counts["internal_legal_documents"]:
        raise RuntimeError("La recette est réservée au corpus officiel sans documents internes.")


async def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    output = args.output.expanduser().resolve()
    if Path("/verification").resolve() not in output.parents:
        raise ValueError("Le rapport doit rester sous /verification, hors sources du dépôt.")
    if args.timeout_seconds <= 0:
        raise ValueError("Le délai par question doit être strictement positif.")

    report: dict[str, Any] = {
        "schema_version": 1,
        "purpose": "Recette technique de recherche et réponse sur six thèmes généraux FPE titulaire.",
        "human_legal_validation": False,
        "automatic_checks_do_not_validate_legal_correctness": True,
        "limits_detection_is_lexical_only": True,
        "clarification_turns": 2,
        "attachments_used": False,
        "sql_read_only": True,
        "started_at": utc_now(),
        "state": "running",
        "results": [],
    }
    started = perf_counter()
    read_engine = None
    services = None
    sessions = None
    try:
        settings = get_settings()
        configured_url = make_url(settings.database_url)
        if configured_url.get_backend_name() != "sqlite" or not configured_url.database:
            raise ValueError("La recette Docker utilise une base SQLite existante.")
        database_path = Path(configured_url.database).expanduser().resolve()
        if not database_path.is_file():
            raise ValueError("La base SQLite configurée n'existe pas.")
        if not (settings.secrets_dir / "master-key.bin").is_file():
            raise ValueError("La clé Linux migrée doit déjà exister ; aucune clé n'est créée.")
        if not (settings.qdrant_path / "index-manifest.json").is_file():
            raise ValueError("La reconstruction de l'index doit être terminée avant la recette.")
        if settings.embedding_provider.casefold() != "bge-m3":
            raise ValueError("La recette exige le fournisseur sémantique réel BGE-M3.")
        if settings.llm_base_url.casefold().startswith("mock://"):
            raise ValueError("La recette exige le modèle réel, pas le fournisseur de démonstration.")

        read_url = URL.create(
            "sqlite+aiosqlite", database=database_path.as_uri(),
            query={"mode": "ro", "uri": "true"},
        )
        read_engine = create_async_engine(read_url, pool_pre_ping=True)

        @event.listens_for(read_engine.sync_engine, "connect")
        def configure_read_only(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA query_only=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

        sessions = async_sessionmaker(read_engine, expire_on_commit=False, autoflush=False)
        async with sessions() as db:
            report["database_counts_before"] = await database_counts(db)
            require_empty_history(report["database_counts_before"])
            query_only = await db.scalar(text("PRAGMA query_only"))
            if query_only != 1:
                raise RuntimeError("La connexion SQL n'est pas en lecture seule.")

        services = get_services()
        report["model"] = settings.llm_model
        report["answer_mode"] = settings.answer_mode
        report["embedding_model"] = settings.embedding_model
        report["embedding_revision"] = settings.embedding_revision
        report["reranker_model"] = settings.reranker_model
        report["reranker_revision"] = settings.reranker_revision
        report["index_before"] = await services.vectors.status()
        expected_chunks = report["database_counts_before"]["legal_chunks"]
        if not report["index_before"]["ready"]:
            raise RuntimeError("L'index n'est pas prêt pour la recherche.")
        if report["index_before"]["indexed_chunks"] != expected_chunks:
            raise RuntimeError("Le nombre de vecteurs diffère du nombre de passages SQL.")
        save_report(output, report)

        for theme, question in QUESTIONS:
            question_started = perf_counter()
            result: dict[str, Any] = {"theme": theme, "question": question, "started_at": utc_now()}
            try:
                async with sessions() as db:
                    answer, evidence, needs_clarification = await asyncio.wait_for(
                        services.agent.answer(
                            db, question=question, clarification_turns=2,
                            attachments=(), thinking=False, flash=False,
                        ),
                        timeout=args.timeout_seconds,
                    )
                if not answer.strip():
                    raise RuntimeError("Le modèle n'a renvoyé aucun texte.")
                valid, invalid = validate_citations(answer, evidence)
                selected_ids = citation_keys(answer)
                documentary_exact = (
                    all(item.text in answer for item in evidence if item.id in selected_ids)
                    and (bool(selected_ids) or NO_SOURCE_WARNING in answer)
                    and not (selected_ids - {item.id for item in evidence})
                ) if settings.answer_mode == "documentary" else None
                result.update(
                    state="completed",
                    answer=answer,
                    evidence=[asdict(item) for item in evidence],
                    evidence_count=len(evidence),
                    needs_clarification=needs_clarification,
                    documentary_exact_passages=documentary_exact,
                    selected_passages=len(selected_ids),
                    citations={
                        "valid": valid,
                        "invalid_ids": sorted(invalid),
                        "used_ids": sorted(citation_keys(answer)),
                        "checks_structure_and_source_ids_only": True,
                    },
                    limits_and_uncertainties={
                        "present": bool(LIMITS_PATTERN.search(answer)),
                        "no_source_warning_present": NO_SOURCE_WARNING in answer,
                        "matches": sorted({match.group(0).casefold() for match in LIMITS_PATTERN.finditer(answer)}),
                    },
                )
            except Exception as exc:
                # Les détails d'erreurs réseau peuvent exposer des URL/paramètres :
                # conserver le type, sans secrets ni contenu de configuration.
                result.update(state="failed", error_type=type(exc).__name__)
            result["seconds"] = round(perf_counter() - question_started, 3)
            result["finished_at"] = utc_now()
            report["results"].append(result)
            save_report(output, report)
            print(json.dumps({
                "theme": theme, "state": result["state"], "seconds": result["seconds"],
                "evidence_count": result.get("evidence_count", 0),
                "citations_valid": result.get("citations", {}).get("valid", False),
            }, ensure_ascii=False), flush=True)

        report["state"] = (
            "completed" if all(row["state"] == "completed" for row in report["results"])
            else "completed_with_errors"
        )
        report["summary"] = {
            "questions": len(report["results"]),
            "responses": sum(row["state"] == "completed" for row in report["results"]),
            "responses_with_evidence": sum(bool(row.get("evidence_count")) for row in report["results"]),
            "valid_citation_structure": sum(row.get("citations", {}).get("valid") is True for row in report["results"]),
            "responses_with_limits": sum(row.get("limits_and_uncertainties", {}).get("present") is True for row in report["results"]),
        }
    except Exception as exc:
        report.update(state="failed", error_type=type(exc).__name__)
        raise
    finally:
        # Contrôler aussi la fin d'une recette interrompue ou refusée après
        # préflight, sans écrire de données ni masquer le rapport déjà acquis.
        try:
            if sessions is not None and "database_counts_before" in report:
                async with sessions() as db:
                    report["database_counts_after"] = await database_counts(db)
                require_empty_history(report["database_counts_after"])
                report["database_unchanged"] = report["database_counts_before"] == report["database_counts_after"]
                if not report["database_unchanged"]:
                    raise RuntimeError("Les comptes SQL ont changé pendant la recette.")
            if services is not None and "index_before" in report:
                report["index_after"] = await services.vectors.status()
                report["index_unchanged"] = report["index_before"] == report["index_after"]
                if not report["index_unchanged"]:
                    raise RuntimeError("Le statut de l'index a changé pendant la recette.")
        except Exception as exc:
            report.update(state="failed", postflight_error_type=type(exc).__name__)
        report["finished_at"] = utc_now()
        report["total_seconds"] = round(perf_counter() - started, 3)
        try:
            save_report(output, report)
        finally:
            try:
                if services is not None:
                    await services.vectors.close()
            finally:
                try:
                    if read_engine is not None:
                        await read_engine.dispose()
                finally:
                    await close_database()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("/verification/rag-six-themes.json"))
    parser.add_argument("--timeout-seconds", type=float, default=900,
                        help="Délai maximal par question, en secondes (défaut : 900).")
    args = parser.parse_args()
    try:
        report = asyncio.run(evaluate(args))
    except Exception as exc:
        print(json.dumps({"state": "failed", "error_type": type(exc).__name__}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps({"state": report["state"], "summary": report.get("summary", {})}, ensure_ascii=False))
    if report["state"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
