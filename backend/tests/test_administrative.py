from __future__ import annotations

from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
import respx

from app.config import Settings
from app.legal_sources.administrative import JusticeAdministrativeConnector


def archive_with_decision() -> bytes:
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        archive.writestr(
            "decision.xml",
            """
            <decision>
              <juridiction>Tribunal administratif de Strasbourg</juridiction>
              <numero>2301234</numero><date>2026-09-01</date>
              <texte>Fonction publique. Un agent public conteste sa notation
              professionnelle et demande la réévaluation de sa situation.
              Les pièces du dossier sont examinées par la juridiction.</texte>
              <motifs>La requête porte sur l'évaluation professionnelle d'un
              fonctionnaire. Le tribunal rappelle le cadre applicable aux agents
              publics, apprécie les éléments produits par l'administration et par
              l'intéressé, puis répond aux moyens relatifs à la notation, à la
              carrière et aux garanties procédurales. Les circonstances de
              l'espèce sont détaillées afin de permettre un contrôle effectif de
              la légalité de la décision contestée.</motifs>
            </decision>
            """,
        )
    return payload.getvalue()


@pytest.mark.asyncio
@respx.mock
async def test_administrative_connector_discovers_and_extracts_recent_archives() -> None:
    settings = Settings(
        _env_file=None,
        administrative_jurisprudence_months=2,
        administrative_jurisprudence_max_per_archive=5,
    )
    connector = JusticeAdministrativeConnector(settings)
    base = "https://opendata.justice-administrative.fr"
    respx.get(f"{base}/DTA/").mock(
        return_value=httpx.Response(
            200,
            text=(
                '<a href="TA_202608.zip">août</a><a href="TA_202609.zip">septembre</a>'
                '<a href="CAA_202609.zip">septembre</a><a href="CE_202609.zip">septembre</a>'
            ),
        )
    )

    archives = await connector.recent_archives()

    assert archives == [
        f"{base}/DTA/CAA_202609.zip",
        f"{base}/DTA/CE_202609.zip",
        f"{base}/DTA/TA_202608.zip",
        f"{base}/DTA/TA_202609.zip",
    ]
    archive_url = f"{base}/DTA/TA_202609.zip"
    respx.get(archive_url).mock(return_value=httpx.Response(200, content=archive_with_decision()))
    decisions = await connector.decisions_from_archive(archive_url)

    assert len(decisions) == 1
    assert decisions[0].number == "2301234"
    assert decisions[0].decision_date and decisions[0].decision_date.isoformat() == "2026-09-01"
    assert decisions[0].external_id == "TA_202609.zip:decision.xml"


def test_administrative_connector_rejects_non_official_host() -> None:
    settings = Settings(
        _env_file=None,
        administrative_jurisprudence_base_url="https://example.invalid",
    )

    with pytest.raises(ValueError, match="non autorisé"):
        JusticeAdministrativeConnector(settings)
