"""Vérifie les deux sources sans afficher les identifiants ou réponses OAuth."""
import asyncio
import json
from datetime import date

from app.config import get_settings
from app.legal_sources.piste import (
    JudilibreConnector,
    LegifranceConnector,
    PisteClient,
    safe_source_error,
)


async def main():
    client = PisteClient(get_settings())
    result = {"credentials_present": client.configured, "key_id_present": bool(client.settings.piste_key_id)}
    for name, connector in (("legifrance", LegifranceConnector(client)), ("judilibre", JudilibreConnector(client))):
        try:
            if name == "legifrance":
                codes = await connector.list_codes()
                target = next(code for code in codes if "fonction publique" in code["title"].casefold())
                payload = await connector.get_code(target["id"], date.today())
                content = connector.flatten_code(payload)
                result[name] = {"verified": bool(content), "codes_returned": len(codes), "code_text_characters": len(content)}
            else:
                decisions = await connector.search("fonction publique", page_size=1)
                decision = await connector.get_decision(str(decisions[0]["id"]))
                result[name] = {"verified": bool(decision["text"]), "decisions_returned": len(decisions), "full_text_characters": len(decision["text"])}
        except Exception as exc:
            result[name] = {"verified": False, "error": safe_source_error(exc)}
    result["oauth_verified"] = client.authentication["validated"]
    print(json.dumps(result, ensure_ascii=False))


asyncio.run(main())
