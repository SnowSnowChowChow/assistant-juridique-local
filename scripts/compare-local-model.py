"""Compare un autre modèle local sur les mêmes passages, sans ouvrir la base/index.

Les rapports restent sous /verification et doivent porter sur un corpus officiel
sans comptes ni conversations. Il n'y a ni nouvel import ni téléchargement.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path
from time import perf_counter

from app.config import Settings
from app.orchestration.agent import LegalAgent
from app.orchestration.citations import validate_citations
from app.providers.interfaces import Evidence
from app.providers.local import LocalOpenAICompatibleLLM


class SavedRetriever:
    def __init__(self, evidence: list[Evidence]):
        self.evidence = evidence

    async def search(self, _db, _query, **_kwargs):
        return self.evidence


def save(path: Path, report: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    temporary.replace(path)


async def compare(args) -> None:
    for path in (args.source.resolve(), args.output.resolve()):
        if Path("/verification") not in path.parents:
            raise ValueError("Les rapports doivent rester sous /verification.")
    source = json.loads(args.source.read_text(encoding="utf-8"))
    counts = source["database_counts_before"]
    if counts["users"] or counts["conversations"] or counts["internal_legal_documents"]:
        raise ValueError("La comparaison est réservée aux questions fictives et sources officielles.")
    settings = Settings(
        _env_file=None, llm_base_url="http://ollama:11434/v1",
        llm_model=args.model, llm_flash_model="qwen3.5:9b",
        llm_context_size=32768, llm_max_tokens=4096, llm_timeout_seconds=900,
        answer_mode="analysis", organization_name="DISP Grand Est", organization_unit="DRHRS",
        organization_domain="administration pénitentiaire", public_service_branch="fonction publique d'État",
    )
    llm = LocalOpenAICompatibleLLM(settings)
    report = {
        "model": args.model, "mode": "analysis", "thinking": False,
        "started_at": datetime.now(timezone.utc).isoformat(), "state": "running",
        "same_saved_passages": True, "opens_database_or_index": False,
        "legal_quality_validated": False, "source_report": args.source.name, "results": [],
    }
    save(args.output, report)
    for row in source["results"]:
        evidence = []
        for saved in row["evidence"]:
            item = dict(saved)
            if item.get("decision_date"):
                item["decision_date"] = date.fromisoformat(item["decision_date"])
            evidence.append(Evidence(**item))
        agent = LegalAgent(llm, SavedRetriever(evidence), None)
        agent.settings = settings
        started = perf_counter()
        result = {"theme": row["theme"], "question": row["question"]}
        try:
            answer, sources, clarification = await agent.answer(
                None, question=row["question"], clarification_turns=2, thinking=False,
            )
            valid, invalid = validate_citations(answer, sources)
            result.update(state="completed", answer=answer, evidence=[asdict(item) for item in sources],
                          needs_clarification=clarification, citation_structure_valid=valid,
                          invalid_ids=sorted(invalid))
        except Exception as exc:
            result.update(state="failed", error_type=type(exc).__name__)
        result["seconds"] = round(perf_counter() - started, 3)
        report["results"].append(result)
        save(args.output, report)
        print(json.dumps({key: result[key] for key in ("theme", "state", "seconds")}), flush=True)
    report["state"] = "completed" if all(row["state"] == "completed" for row in report["results"]) else "failed"
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    save(args.output, report)
    if report["state"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    asyncio.run(compare(parser.parse_args()))
