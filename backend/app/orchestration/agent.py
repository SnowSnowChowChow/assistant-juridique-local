from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.orchestration.citations import fail_closed, validate_citations
from app.providers.interfaces import Evidence, LLMProvider
from app.rag.retrieval import HybridRetriever
from app.storage.encrypted_files import EncryptedFileStore
from app.storage.models import Attachment

SYSTEM_PROMPT = """Vous êtes un assistant juridique interne français. Vous ne répondez jamais à une
question juridique importante à partir de votre seule mémoire. Utilisez uniquement les sources
fournies. N'inventez aucun article, numéro, date, juridiction ou lien. Si les sources sont
insuffisantes, écrivez exactement : « Je ne dispose pas d'une source suffisamment fiable pour
confirmer ce point. »

Une insuffisance sur un détail ne justifie jamais de refuser toute la réponse. Présentez d'abord
chaque élément que les sources permettent réellement d'établir, avec ses citations. Employez
l'avertissement d'absence de source uniquement pour les points précis non couverts. Si une
comparaison complète exige un statut particulier ou un décret absent des extraits, donnez la
comparaison générale sourcée puis identifiez clairement ce texte manquant.

Pour une salutation, une question sur vos capacités ou une demande non juridique, répondez
naturellement et brièvement, sans structure juridique ni citation. Ne transformez pas une simple
conversation en analyse de droit.

Structure obligatoire : Règle de droit ; Textes applicables ; Jurisprudence ; Analyse ;
Application au cas ; Incertitudes ; Conclusion. Chaque affirmation juridique substantielle doit
se terminer par une ou plusieurs citations [S1], [S2], etc. Distinguez la règle, l'interprétation
et l'application. Rappelez brièvement qu'une validation humaine est nécessaire.

Le plafond de sortie n'est jamais un objectif de longueur. Adaptez la réponse au besoin réel,
n'ajoutez aucune répétition pour utiliser plus de tokens, et terminez dès que la réponse utile est
complète. Raisonnez de manière proportionnée afin de conserver assez de place pour la réponse finale.
"""


class LegalAgent:
    def __init__(
        self, llm: LLMProvider, retriever: HybridRetriever, files: EncryptedFileStore
    ) -> None:
        self.llm = llm
        self.retriever = retriever
        self.files = files
        self.settings = get_settings()

    async def answer(
        self,
        db: AsyncSession,
        *,
        question: str,
        attachments: Sequence[Attachment] = (),
        applicable_date: date | None = None,
        thinking: bool = False,
    ) -> tuple[str, list[Evidence]]:
        retrieved = await self.retriever.search(
            db, question, applicable_date=applicable_date, limit=10
        )
        evidence = [
            Evidence(
                id=f"S{index}",
                title=item.title,
                text=item.text,
                source_url=item.source_url,
                source_type=item.source_type,
                article=item.article,
                jurisdiction=item.jurisdiction,
                decision_number=item.decision_number,
                decision_date=item.decision_date,
                score=item.score,
                metadata={**item.metadata, "chunk_id": item.id},
            )
            for index, item in enumerate(retrieved, start=1)
        ]
        # Le modèle dispose de 32K tokens. On réserve un tiers à son raisonnement
        # et à sa réponse, et on borne les entrées à environ deux tiers. Le calcul
        # en caractères est volontairement prudent pour les textes juridiques français.
        input_char_budget = max(24_000, (self.settings.llm_input_token_budget - 1_500) * 3)
        attachment_char_budget = input_char_budget // 5
        source_char_budget = input_char_budget - attachment_char_budget
        attachment_context: list[str] = []
        attachment_count = sum(1 for item in attachments if item.extracted_path)
        per_attachment_budget = max(2_000, attachment_char_budget // max(1, attachment_count))
        for attachment in attachments:
            if attachment.extracted_path:
                extracted = self.files.read(attachment.extracted_path, "extracted").decode("utf-8")
                excerpt = extracted[:per_attachment_budget]
                if len(extracted) > len(excerpt):
                    excerpt += "\n[Extrait de pièce tronqué pour respecter le budget de contexte.]"
                attachment_context.append(
                    f"--- Pièce interne : {attachment.filename} ---\n{excerpt}"
                )
        per_source_budget = max(1_500, source_char_budget // max(1, len(evidence)))
        source_context = "\n\n".join(
            f"[{item.id}] {item.title}"
            + (f" — {item.article}" if item.article else "")
            + (f" — version {item.metadata['version']}" if item.metadata.get("version") else "")
            + f"\n{item.text[:per_source_budget]}"
            + (
                "\n[Extrait juridique tronqué pour respecter le budget de contexte.]"
                if len(item.text) > per_source_budget
                else ""
            )
            for item in evidence
        )
        date_instruction = (
            f"Date d'applicabilité demandée : {applicable_date.isoformat()}."
            if applicable_date
            else "Aucune date historique explicite n'a été demandée."
        )
        user_prompt = (
            f"Question :\n{question}\n\n{date_instruction}\n\n"
            f"Pièces fournies :\n{chr(10).join(attachment_context) or 'Aucune'}\n\n"
            f"Sources juridiques récupérées :\n{source_context or 'Aucune source fiable récupérée.'}"
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
        answer = await self.llm.complete(messages, temperature=0.1, thinking=thinking)
        valid, invalid = validate_citations(answer, evidence)
        if not valid:
            correction = (
                "Réécrivez entièrement la réponse en français. Utilisez exclusivement les identifiants "
                f"suivants : {', '.join(item.id for item in evidence) or 'aucun'}. "
                "Chaque paragraphe des rubriques Règle de droit, Textes applicables, Jurisprudence, "
                "Analyse, Application au cas et Conclusion doit impérativement se terminer par une "
                "citation au format exact [S1] ou [S2] (un identifiant entre crochets, sans URL, "
                "sans tiret et sans autre texte dans les crochets). Si aucun extrait ne justifie un "
                "point, écrivez exactement : « Je ne dispose pas d'une source suffisamment fiable "
                "pour confirmer ce point. » Ne citez jamais une source qui n'est pas dans la liste. "
                f"Problème détecté : {', '.join(sorted(invalid)) or 'citations absentes ou mal formatées'}."
            )
            answer = await self.llm.complete(
                [
                    *messages,
                    {"role": "user", "content": correction},
                ],
                temperature=0.0,
                thinking=thinking,
            )
            valid, _ = validate_citations(answer, evidence)
        if not valid:
            answer = fail_closed(answer, evidence)
        return answer, evidence
