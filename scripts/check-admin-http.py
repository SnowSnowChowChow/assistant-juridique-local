"""Recette HTTP sur une instance mock/hash jetable, jamais sur le corpus réel.

Exécution depuis un conteneur du réseau Docker rag-juridique_default :
    python /recipe.py --base-url http://rag-ui-check:8000 --report /reports/admin-http.json

Le nom de cible est volontairement limité à rag-ui-check. Avant l'exécution,
vérifier aussi son volume /app/data et son port localhost avec docker inspect.
Un seul compte administrateur jetable est créé ; ses secrets restent en mémoire.
La vérification des sources contacte les API, sans collecte ni indexation.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx


def require(condition: bool, check: str) -> None:
    if not condition:
        raise AssertionError(check)


def source_metadata(payload: dict) -> dict:
    return {
        "automatic_enabled": payload["automatic_enabled"],
        "interval_hours": payload["interval_hours"],
        "piste_configured": payload["authentication"]["configured"],
        "oauth_validated": payload["authentication"]["validated"],
        "sources": {
            item["id"]: {
                "configured": item["connection"]["configured"],
                "validated": item["connection"]["validated"],
                "checked_at": item["connection"]["checked_at"],
                "error_present": bool(item["connection"]["error"]),
                "automatic": item["automatic"],
                "last_run_present": item["last_run"] is not None,
            }
            for item in payload["sources"]
        },
    }


async def reset_disposable_account() -> dict:
    """Reprise exceptionnelle, exécutée seulement à l'intérieur du clone inspecté."""
    from sqlalchemy import delete, select

    from app.auth.security import hash_password
    from app.config import get_settings
    from app.storage.database import SessionLocal
    from app.storage.models import Session, User

    settings = get_settings()
    require(settings.data_dir.as_posix() == "/app/data", "resume_inside_clone_data_path")
    require(settings.database_url.startswith("sqlite+aiosqlite:////app/data/"), "resume_inside_clone_database")
    require(settings.llm_base_url.startswith("mock://") and settings.embedding_provider == "hash", "resume_mock_hash_only")
    async with SessionLocal() as db:
        users = (await db.scalars(select(User))).all()
        require(len(users) == 1, "resume_single_account_only")
        user = users[0]
        require(
            user.username.startswith("recette-http-") and user.role == "admin"
            and user.display_name == "Compte jetable de recette HTTP",
            "resume_disposable_account_only",
        )
        password = "Recette-" + secrets.token_urlsafe(24) + "7!"
        user.password_hash = hash_password(password)
        await db.execute(delete(Session).where(Session.user_id == user.id))
        await db.commit()
        return {"username": user.username, "password": password, "display_name": user.display_name}


def run_recipe(base_url: str, result: dict, *, resume: bool = False) -> None:
    parsed = urlparse(base_url)
    require(
        parsed.scheme == "http" and parsed.hostname == "rag-ui-check"
        and parsed.port == 8000 and not parsed.username and not parsed.password
        and parsed.path in ("", "/") and not parsed.query and not parsed.fragment,
        "target_must_be_disposable_rag_ui_check",
    )
    api = "/api/v1"
    with httpx.Client(base_url=base_url, timeout=240, follow_redirects=False) as client:
        result["stage"] = "preconditions"
        initial = client.get(f"{api}/auth/setup-status")
        require(initial.status_code == 200, "setup_status_available")
        require(initial.json()["setup_required"] == (not resume), "expected_setup_state")
        health = client.get(f"{api}/health/ready")
        require(health.status_code == 200, "health_available")
        health_payload = health.json()
        require(health_payload["llm_mode"] == "mock", "mock_only")
        require(health_payload["index"]["profile"]["provider"] == "hash", "hash_only")
        require(health_payload["index"]["indexed_chunks"] == 0, "empty_index_only")
        result["preconditions"] = {
            "setup_required": not resume, "llm_mode": "mock", "embedding_provider": "hash",
            "indexed_chunks": 0,
        }
        result["stage"] = "frontend_delivery"
        page = client.get("/")
        require(page.status_code == 200 and "text/html" in page.headers.get("content-type", ""), "frontend_html_available")
        require('id="root"' in page.text, "frontend_mount_point")
        assets = re.findall(r'(?:src|href)="(/assets/[^"?]+\.(?:js|css))"', page.text)
        require(any(path.endswith(".js") for path in assets), "frontend_script_referenced")
        require(any(path.endswith(".css") for path in assets), "frontend_styles_referenced")
        for path in assets:
            require(client.get(path).status_code == 200, "frontend_asset_available")
        require(page.headers.get("x-content-type-options") == "nosniff", "nosniff_header")
        require(page.headers.get("x-frame-options") == "DENY", "frame_denied_header")
        result["frontend_http_delivery"] = {"html": 200, "asset_count": len(assets), "assets_available": True, "visual_render_checked": False}
        result["stage"] = "anonymous_protection"
        anonymous = {}
        for endpoint in ("/admin/corpus", "/admin/sources", "/conversations"):
            response = client.get(f"{api}{endpoint}")
            require(response.status_code == 401, f"anonymous_denied_{endpoint}")
            anonymous[endpoint] = response.status_code
        result["anonymous_status_codes"] = anonymous
        result["stage"] = "initial_setup"
        if resume:
            credentials = asyncio.run(reset_disposable_account())
            setup = client.post(f"{api}/auth/login", json=credentials)
            require(setup.status_code == 200, "resumed_account_login")
        else:
            credentials = {
                "username": "recette-http-" + secrets.token_hex(4),
                "display_name": "Compte jetable de recette HTTP",
                "password": "Recette-" + secrets.token_urlsafe(24) + "7!",
            }
            setup = client.post(f"{api}/auth/setup", json=credentials)
            require(setup.status_code == 201, "setup_created")
        setup_payload = setup.json()
        require(setup_payload["user"]["role"] == "admin", "setup_role_admin")
        csrf = setup_payload["csrf_token"]
        require(bool(csrf) and bool(client.cookies.get("legal_session")), "session_created")
        require(client.cookies.get("legal_csrf") == csrf, "csrf_cookie_matches")
        if not resume:
            result["setup"] = {"status_code": 201, "role": "admin", "created_accounts": 1}
        result["account_resumed"] = resume
        # Cookie values and password are deliberately omitted from the report.
        result["session_cookie_flags"] = {
            "httponly": any("legal_session=" in item and "httponly" in item.casefold() for item in setup.headers.get_list("set-cookie")),
            "samesite_lax": all("samesite=lax" in item.casefold() for item in setup.headers.get_list("set-cookie")),
            "secure": any("legal_session=" in item and "; secure" in item.casefold() for item in setup.headers.get_list("set-cookie")),
        }
        require(result["session_cookie_flags"]["httponly"], "session_cookie_httponly")
        result["stage"] = "setup_lock_and_admin_reads"
        repeated = client.post(f"{api}/auth/setup", json=credentials)
        require(repeated.status_code == 409, "second_setup_denied")
        require(client.get(f"{api}/auth/setup-status").json()["setup_required"] is False, "setup_no_longer_required")
        require(client.get(f"{api}/auth/me").status_code == 200, "authenticated_me")
        corpus = client.get(f"{api}/admin/corpus")
        require(corpus.status_code == 200, "admin_corpus_available")
        stats = corpus.json()
        counters = {key: stats[key] for key in ("documents", "versions", "chunks", "indexed_chunks")}
        require(all(isinstance(value, int) and value >= 0 for value in counters.values()), "valid_corpus_counters")
        require(stats["semantic_ready"] is False, "hash_is_not_semantic_ready")
        result["corpus"] = {
            **counters, "semantic_ready": False, "index_state": stats["index"]["state"],
            "documents_present_but_search_unready": counters["documents"] > 0 and not stats["semantic_ready"],
        }
        sources = client.get(f"{api}/admin/sources")
        require(sources.status_code == 200, "admin_sources_available")
        before = source_metadata(sources.json())
        require(before["automatic_enabled"] is False, "automatic_sync_disabled")
        require(len(before["sources"]) == 4, "four_source_statuses")
        require(all(not item["last_run_present"] for item in before["sources"].values()), "no_previous_sync")
        result["sources_before"] = before
        result["stage"] = "csrf_and_real_source_check"
        missing_csrf = client.post(f"{api}/admin/sources/check")
        require(missing_csrf.status_code == 403, "missing_csrf_denied")
        wrong_csrf = client.post(f"{api}/admin/sources/check", headers={"X-CSRF-Token": "invalid-recipe-token"})
        require(wrong_csrf.status_code == 403, "wrong_csrf_denied")
        checked = client.post(f"{api}/admin/sources/check", headers={"X-CSRF-Token": csrf})
        require(checked.status_code == 200, "authenticated_source_check_available")
        result["sources_after"] = source_metadata(checked.json())
        result["all_official_source_connections_validated"] = all(
            result["sources_after"]["sources"][key]["validated"] is True
            for key in ("legifrance", "judilibre", "justice_administrative")
        )
        result["http_status_codes"] = {
            "second_setup": repeated.status_code, "missing_csrf": missing_csrf.status_code,
            "wrong_csrf": wrong_csrf.status_code, "source_check_with_csrf": checked.status_code,
        }
        result["stage"] = "no_collection_and_logout"
        after_stats = client.get(f"{api}/admin/corpus").json()
        require(all(after_stats[key] == counters[key] for key in counters), "source_check_did_not_ingest")
        result["corpus_unchanged_after_source_check"] = True
        conversations = client.get(f"{api}/conversations")
        require(conversations.status_code == 200 and conversations.json() == [], "conversations_empty")
        require(client.get(f"{api}/admin/sync").json() == [], "no_sync_created")
        users = client.get(f"{api}/users")
        require(users.status_code == 200 and len(users.json()) == 1, "one_disposable_account_only")
        logout = client.post(f"{api}/auth/logout", headers={"X-CSRF-Token": csrf})
        require(logout.status_code == 204, "logout_succeeded")
        require(client.get(f"{api}/admin/corpus").status_code == 401, "logged_out_denied")
        # Verify login with the transient credentials, then revoke that session too.
        login = client.post(f"{api}/auth/login", json={
            "username": credentials["username"], "password": credentials["password"],
        })
        require(login.status_code == 200, "transient_account_login")
        login_csrf = login.json()["csrf_token"]
        require(client.post(f"{api}/auth/logout", headers={"X-CSRF-Token": login_csrf}).status_code == 204, "final_logout")
        result["conversation_count"] = 0
        result["sync_run_count"] = 0
        result["account_count"] = 1
        result["login_logout_verified"] = True
        result["http_checks_passed"] = True
        result["stage"] = "complete"
        result["limitations"] = [
            "Interface visuelle et navigateur non testés.",
            "Recette locale HTTP : configuration HTTPS et cookie Secure non testées.",
            "Permissions d’un second utilisateur non testées : un seul compte jetable créé.",
            "Vérification minimale des accès aux sources ; aucune collecte, indexation ou réponse juridique.",
        ]
        for name, source in result["sources_after"]["sources"].items():
            if source["validated"] is not True:
                result["limitations"].append(f"Accès réel non validé pour {name}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://rag-ui-check:8000")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--resume-disposable-account", action="store_true", help="Reprendre uniquement dans le clone inspecté en réinitialisant son unique compte de recette en mémoire.")
    args = parser.parse_args()
    result = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "target": "rag-ui-check", "data_volume": "rag-juridique_ui-check-20261005",
        "http_checks_passed": False, "stage": "target_guard",
    }
    if args.resume_disposable_account and args.report.is_file():
        previous = json.loads(args.report.read_text(encoding="utf-8"))
        require(previous.get("target") == "rag-ui-check", "previous_report_target")
        if "setup" in previous:
            result["setup"] = previous["setup"]
    try:
        run_recipe(args.base_url, result, resume=args.resume_disposable_account)
    except Exception as exc:
        # Never print response bodies, headers, credentials, cookies or traceback.
        result["failure_type"] = type(exc).__name__
        if isinstance(exc, AssertionError):
            result["failed_check"] = str(exc)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["http_checks_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
