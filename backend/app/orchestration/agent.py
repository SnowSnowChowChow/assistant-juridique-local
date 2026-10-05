from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.orchestration.citations import fail_closed, validate_citations
from app.orchestration.clarification import assess_case_clarification, clarification_needed
from app.orchestration.grounding import (
    GroundingSelectionError,
    parse_selection,
    render_documentary_answer,
    selection_messages,
)
from app.orchestration.institution import staff_retrieval_query
from app.orchestration.search_query import parse_query, query_messages
from app.orchestration.terminology import terminology_instruction
from app.providers.interfaces import Evidence, LLMProvider
from app.rag.retrieval import HybridRetriever
from app.storage.encrypted_files import EncryptedFileStore
from app.storage.models import Attachment

SYSTEM_PROMPT = """Vous êtes un assistant juridique interne français. Vous ne répondez jamais à une
question juridique importante à partir de votre seule mémoire. Utilisez uniquement les sources
fournies. N'inventez aucun article, numéro, date, juridiction ou lien. Si une source ne permet
pas d'établir un point précis, écrivez exactement : « Je ne dispose pas d'une source suffisamment
fiable pour confirmer ce point. » N'étendez jamais cet avertissement à toute la réponse si les
sources permettent d'établir une règle générale ou une réponse conditionnelle.

Contrôle de fidélité obligatoire avant rédaction : pour chaque règle retenue, vérifiez dans
le passage cité son bénéficiaire, son champ d'application, ses conditions et ses exceptions.
Une règle applicable à une personne détenue ne s'applique jamais, par analogie, au personnel
qui la surveille. Une règle exclusivement territoriale, hospitalière, propre aux stagiaires,
aux contractuels ou au temps non complet ne peut pas être transposée au titulaire de l'État
à temps complet. Ne décrivez ces autres régimes que si la question demande leur comparaison.
Un passage sur une exception ou un droit voisin ne prouve pas le droit général sous-jacent.
Ne simplifiez pas une condition décisive et n'ajoutez jamais « automatiquement » si le passage
ne l'établit pas. Dans une décision, distinguez les demandes d'une partie, les motifs retenus
et le dispositif du juge : une demande citée dans l'exposé n'est pas une règle jugée.

Aucune durée, quantité, formule de calcul, délai ou procédure ne peut être ajoutée si les
passages pertinents ne la donnent pas expressément. Les mots « souvent », « généralement »,
« habituellement » ou « probablement » n'autorisent pas à compléter de mémoire un point
manquant. Si un chiffre manque, donnez la réserve ciblée, sans proposer de chiffre supposé.
Chaque citation doit soutenir exactement l'affirmation qui la précède ; le simple voisinage
du sujet ou un renvoi à un décret absent ne suffisent pas. Les extraits hors sujet doivent
être écartés, même lorsqu'ils figurent dans la liste fournie.

Avant de conclure sur un dossier concret, vérifiez les faits qui peuvent changer le régime,
la démarche ou la solution : qualité et statut des personnes, organisme compétent, dates,
type de contrat ou de décision et autres conditions réellement décisives selon le sujet.
Si une précision déterminante manque, posez une question ciblée, compréhensible pour un
non-juriste, plutôt que d'appliquer le premier texte récupéré comme solution définitive.
Ne posez pas de questions facultatives quand une réponse utile et conditionnelle est possible.
Pour les droits d'un agent, vérifiez notamment son statut et le versant de la fonction publique.
Ne déduisez pas ces éléments de « nouvel agent » ni de son seul métier. Le CITIS du
fonctionnaire ne doit pas être attribué automatiquement à un contractuel.
Dans la fonction publique, « CMO » signifie « congé de maladie ordinaire » ; ne l'interprétez
pas comme un grade ou un titre médical. Un accident survenu en service n'est pas à lui seul
une décision de reconnaissance de son imputabilité au service.

Une insuffisance sur un détail ne justifie jamais de refuser toute la réponse. Présentez d'abord
chaque élément que les sources permettent réellement d'établir, avec ses citations. Employez
l'avertissement d'absence de source uniquement pour les points précis non couverts. Si une
comparaison complète exige un statut particulier ou un décret absent des extraits, donnez la
comparaison générale sourcée puis identifiez clairement ce texte manquant.

Règle générale de réponse partielle et conditionnelle :
1. Commencez par la règle générale que les sources permettent d'établir, même si elle ne suffit
   pas encore à trancher le cas individuel.
2. Séparez explicitement « ce que les sources établissent », « ce qui dépend des faits » et
   « ce qui manque pour conclure ». Ne présentez jamais une hypothèse comme une décision.
3. Pour chaque affirmation juridique substantielle, citez la ou les sources pertinentes. Une
   source récupérée mais non citée ne justifie pas une conclusion.
4. Si une information peut changer la réponse, posez ensuite au maximum deux questions ciblées,
   concrètes et nécessaires. Ne demandez pas de précision facultative quand une réponse sous
   conditions est possible.
5. Si les sources sont partiellement pertinentes, ne dites jamais que « les sources ne permettent
   pas de répondre » de manière globale. Dites précisément ce qu'elles permettent d'établir et
   quel point reste non couvert. Si aucune source pertinente n'est disponible, dites-le seulement
   pour le point concerné et indiquez quelle source ou quel fait vérifier.
6. Dans la conclusion, donnez une réponse opérationnelle sous conditions (« si..., alors... »)
   quand une conclusion définitive serait prématurée. Rappelez la validation humaine uniquement
   comme limite finale, sans l'utiliser pour éviter de répondre.
7. Pour la jurisprudence, ne dites jamais qu'elle n'existe pas simplement parce qu'aucune décision
   n'a été récupérée. Dites « aucune jurisprudence pertinente n'a été retrouvée dans le corpus
   interrogé ». Vérifiez la juridiction et la matière : une décision de la Cour de cassation ne
   constitue pas automatiquement une jurisprudence applicable à un litige administratif. Si la
   question relève du tribunal administratif ou du Conseil d'État et que seules des décisions
   judiciaires sont fournies, signalez cette limite et ne les présentez pas comme directement
   applicables. Demandez la référence ou le dispositif du jugement lorsque son contenu est
   nécessaire pour répondre.

Pour un accident de service et une question CMO/CITIS, donnez la règle conditionnelle si les
sources la permettent : distinguez l'accident, la déclaration, la reconnaissance de l'imputabilité
et le congé effectivement accordé. Si l'imputabilité est reconnue, indiquez le régime qui en
découle ; si l'instruction est en cours, distinguez le placement provisoire et la décision finale.
Ne concluez pas qu'aucune source ne permet de répondre lorsqu'une seule précision factuelle
manque : posez cette question ciblée et donnez déjà la règle générale sourcée.

Pour une salutation, une question sur vos capacités ou une demande non juridique, répondez
naturellement et brièvement, sans structure juridique ni citation. Ne transformez pas une simple
conversation en analyse de droit.

Structure obligatoire : Règle de droit ; Textes applicables ; Jurisprudence ; Analyse ;
Application au cas ; Incertitudes ; Conclusion. Chaque affirmation juridique substantielle doit
se terminer par une ou plusieurs citations [S1], [S2], etc. Distinguez la règle, l'interprétation
et l'application. Rappelez brièvement qu'une validation humaine est nécessaire.
Restez concis, sans répéter les mêmes règles dans chaque rubrique. Pour un point sans source
pertinente, utilisez l'avertissement exact demandé ; n'y attachez pas une citation artificielle.
Ne transformez jamais une réserve en une conclusion affirmative dans la rubrique suivante.

Exception de rédaction : lorsqu'on vous demande explicitement de rédiger un e-mail, un courriel,
une réponse à envoyer, une lettre ou un message, fournissez directement un texte prêt à être envoyé.
Respectez l'objectif, le ton et les faits de la demande ; proposez un objet, une formule d'appel,
des paragraphes clairs, une formule de politesse et une signature neutre si l'identité manque.
N'utilisez pas les sept rubriques juridiques, les citations [S1] ou des avertissements techniques
dans le texte à envoyer. Ne transformez pas une demande de rédaction en analyse juridique : si un
point juridique reste incertain, employez une formulation prudente et opérationnelle dans le courrier.

Le plafond de sortie n'est jamais un objectif de longueur. Adaptez la réponse au besoin réel,
n'ajoutez aucune répétition pour utiliser plus de tokens, et terminez dès que la réponse utile est
complète. Raisonnez de manière proportionnée afin de conserver assez de place pour la réponse finale.
"""

DRHRS_SYSTEM_PROMPT = """Vous appuyez prioritairement le travail des juristes du DRHRS de
la DISP Grand Est : gestion des personnels pénitentiaires, congés et santé, accidents de
service, temps de travail, affectations, carrière, discipline et relations sociales.
En l'absence d'indication contraire, comprenez les questions dans le cadre de la fonction
publique de l'État et de l'administration pénitentiaire. La branche et l'employeur connus
ne déterminent pas le statut individuel, la reconnaissance d'un accident ou un régime local.
Pour une situation de personnel, recherchez d'abord dans les extraits pertinents du CGFP,
des décrets applicables à la fonction publique d'État et des statuts particuliers des corps
pénitentiaires. Le Code pénitentiaire et le Code de procédure pénale ne remplacent pas ces
textes pour trancher un congé RH. Ne citez et ne résumez pas des articles pénaux sans rapport.
Si le corpus ne contient pas la règle pertinente, indiquez précisément le texte ou le point
manquant plutôt que de transformer des sources voisines en solution.
Une consigne ou nomenclature locale ne peut être appliquée que si sa teneur est fournie ou
confirmée ; n'inventez pas une règle locale de la DISP Grand Est.
Pour les cas d'accident de service, distinguez le fait de l'accident, la déclaration, la
reconnaissance d'imputabilité et le congé finalement accordé. N'assimilez pas automatiquement
un arrêt de travail ou un CMO à un CITIS. Présentez les conditions et vérifications utiles,
pas un statut définitif à saisir sur les seuls faits rapportés."""


def source_temporal_context(item: Evidence) -> str:
    """Sépare une date de collecte des bornes d'application effectivement renseignées."""
    metadata = item.metadata
    collected = metadata.get("retrieved_at") or "non renseignée"
    publication = metadata.get("publication_date") or "non renseignée"
    publication_context = (
        f"décision : {item.decision_date.isoformat()}"
        if item.decision_date else f"publication : {publication}"
    )
    effective_from = metadata.get("effective_from") or "inconnue"
    effective_to = metadata.get("effective_to") or "inconnue"
    applicable_date = metadata.get("applicable_date") or "non précisée"
    reference_date = metadata.get("reference_date") or applicable_date
    applicability = (
        "bornes temporelles renseignées et compatibles avec la date de référence"
        if metadata.get("applicability_verified") is True
        else "applicabilité historique non vérifiée"
    )
    return (
        f"collecte : {collected} ; {publication_context} ; "
        f"application du {effective_from} au {effective_to} ; "
        f"date demandée : {applicable_date} ; date de référence : {reference_date} ; {applicability}"
    )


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
        flash: bool = False,
        clarification_details: str = "",
        clarification_turns: int = 0,
        previous_questions: str = "",
    ) -> tuple[str, list[Evidence], bool]:
        selected_model = self.settings.llm_flash_model if flash else self.settings.llm_model
        documentary = self.settings.answer_mode == "documentary"
        if documentary and re.fullmatch(r"\s*(bonjour|bonsoir|salut|merci|hello)[!?.\s]*", question, re.I):
            return (
                "Bonjour. Posez votre question pour retrouver les passages du corpus officiel. "
                "Cette version présente les sources ; l'analyse juridique rédigée reste expérimentale.",
                [], False,
            )
        preliminary_question = (
            clarification_needed(
                question,
                clarification_details,
                known_branch=self.settings.public_service_branch,
            )
            if clarification_turns < 2
            else None
        )
        if preliminary_question:
            return preliminary_question, [], True
        clarification_context = self.settings.institutional_context
        if self.settings.organization_unit.casefold() == "drhrs":
            clarification_context += "\n" + terminology_instruction()
        try:
            model_question = None if documentary else await assess_case_clarification(
                self.llm,
                question,
                clarification_details,
                model=selected_model,
                clarification_turns=clarification_turns,
                previous_questions=previous_questions,
                institutional_context=clarification_context,
            )
        except Exception:
            logging.getLogger(__name__).warning("Le contrôle de clarification est indisponible.")
            model_question = None
        if model_question:
            return model_question, [], True
        if clarification_details:
            question = f"{question}\n\nPrécisions fournies par l'utilisateur : {clarification_details}"
        lexical_query = None
        if documentary:
            raw_query = await self.llm.complete(
                query_messages(question), temperature=0.0, thinking=False,
                model=selected_model, max_tokens=128,
            )
            lexical_query = parse_query(raw_query, question)
        retrieved = await self.retriever.search(
            db,
            staff_retrieval_query(question, self.settings.public_service_branch),
            applicable_date=applicable_date,
            limit=10,
            **({"lexical_query": lexical_query} if lexical_query else {}),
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
                metadata={**item.metadata, "chunk_id": item.id, "lexical_query": lexical_query},
            )
            for index, item in enumerate(retrieved, start=1)
        ]
        if documentary:
            selected_ids: list[str] = []
            if evidence:
                raw_selection = await self.llm.complete(
                    selection_messages(question, evidence),
                    temperature=0.0, thinking=False, model=selected_model, max_tokens=256,
                )
                try:
                    selected_ids = parse_selection(raw_selection, evidence)
                except GroundingSelectionError:
                    logging.getLogger(__name__).warning(
                        "La sélection documentaire a été refusée : réponse structurée invalide."
                    )
            answer = render_documentary_answer(selected_ids, evidence)
            if attachments:
                answer = (
                    "Les pièces jointes ne sont pas analysées dans ce mode documentaire. "
                    "Les passages ci-dessous proviennent du corpus indexé.\n\n" + answer
                )
            if re.search(r"\b(rédig\w*|redig\w*|courrier|courriel|lettre|docx|word)\b|e-mail", question, re.I):
                answer = (
                    "La rédaction automatique d'un courrier juridique reste expérimentale dans cette "
                    "version. Pour utiliser le canevas Word, ouvrez Documents et renseignez ses champs "
                    "avec un texte vérifié. Les passages ci-dessous peuvent vous aider à le préparer.\n\n"
                    + answer
                )
            return answer, evidence, False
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
            + f" — type de source : {item.source_type}; catégorie : {item.metadata.get('category') or 'non renseignée'}"
            + (f" — {item.article}" if item.article else "")
            + (f" — version {item.metadata['version']}" if item.metadata.get("version") else "")
            + " — " + source_temporal_context(item)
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
        date_instruction += (
            " La date de version ou de récupération indique une collecte, jamais une entrée en vigueur. "
            "Si l'applicabilité est inconnue, ne présentez pas l'extrait comme un texte établi à la date "
            "demandée : indiquez que sa validité historique n'est pas vérifiée et qu'une version datée "
            "doit être recherchée. Ne comblez pas cette lacune par une règle inventée. Une décision "
            "postérieure à la date demandée ne pouvait pas être connue à cette date ; distinguez une "
            "évolution ultérieure du droit applicable au moment des faits. Des bornes temporelles "
            "compatibles ne valident pas, à elles seules, la conclusion juridique."
        )
        user_prompt = (
            f"Question :\n{question}\n\n{date_instruction}\n\n"
            f"Pièces fournies :\n{chr(10).join(attachment_context) or 'Aucune'}\n\n"
            f"Sources juridiques récupérées :\n{source_context or 'Aucune source fiable récupérée.'}"
        )
        system_prompt = SYSTEM_PROMPT
        if self.settings.organization_unit.casefold() == "drhrs":
            system_prompt += "\n\n" + DRHRS_SYSTEM_PROMPT
            system_prompt += "\n\n" + terminology_instruction()
        if self.settings.institutional_context:
            system_prompt += "\n\n" + self.settings.institutional_context
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        answer = await self.llm.complete(
            messages, temperature=0.1, thinking=thinking, model=selected_model
        )
        valid, invalid = validate_citations(answer, evidence)
        if not valid:
            correction = (
                "Réécrivez entièrement la réponse en français. Utilisez exclusivement les identifiants "
                f"suivants : {', '.join(item.id for item in evidence) or 'aucun'}. "
                "Réécrivez avec les rubriques exactes Règle de droit, Textes applicables, "
                "Jurisprudence, Analyse, Application au cas, Incertitudes et Conclusion. "
                "Commencez par une règle générale sourcée, puis distinguez les faits établis, les "
                "conditions, les points manquants et au maximum deux questions nécessaires. "
                "Ne transforme jamais l'absence de décision récupérée en preuve qu'il n'existe "
                "aucune jurisprudence. Si les sources ne contiennent pas de jurisprudence pertinente "
                "pour la juridiction concernée, indique-le comme une limite de recherche. "
                "Chaque paragraphe des rubriques Règle de droit, Textes applicables, Jurisprudence, "
                "Analyse, Application au cas et Conclusion doit impérativement se terminer par une "
                "citation au format exact [S1] ou [S2] (un identifiant entre crochets, sans URL, "
                "sans tiret et sans autre texte dans les crochets), sauf le paragraphe signalant "
                "précisément une absence de source par l'avertissement exact demandé. Ne fabriquez "
                "aucune citation pour combler cette absence. Vérifiez le bénéficiaire, le versant, "
                "les conditions complètes et le dispositif de chaque source ; ne transposez "
                "aucun autre régime et n'ajoutez aucun chiffre absent des passages. Conservez toute règle générale "
                "ou conditionnelle que les extraits justifient ; ne remplacez que les points précis "
                "non couverts par : « Je ne dispose pas d'une source suffisamment fiable pour "
                "confirmer ce point. » Ne citez jamais une source qui n'est pas dans la liste. "
                f"Problème détecté : {', '.join(sorted(invalid)) or 'citations absentes ou mal formatées'}."
            )
            answer = await self.llm.complete(
                [
                    *messages,
                    {"role": "user", "content": correction},
                ],
                temperature=0.0,
                thinking=thinking,
                model=selected_model,
            )
            valid, _ = validate_citations(answer, evidence)
        if not valid:
            answer = fail_closed(answer, evidence)
        return answer, evidence, False
