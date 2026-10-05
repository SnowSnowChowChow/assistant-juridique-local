"""Génère un courrier fictif avec le canevas réellement migré pour la recette."""
import hashlib
import json
import sqlite3
from pathlib import Path

from app.config import get_settings
from app.documents import LibreOfficePdfExporter, OpenXmlTemplateRenderer
from app.storage.encrypted_files import EncryptedFileStore

settings = get_settings()
db = sqlite3.connect(f"file:{settings.data_dir}/legal_assistant.db?mode=ro", uri=True)
db.row_factory = sqlite3.Row
template = db.execute("SELECT * FROM document_templates WHERE active=1").fetchone()
mapping = json.loads(template["field_mapping_json"])
assert set(mapping) == {"objet", "corps", "formule_politesse", "signataire"}
original = EncryptedFileStore(settings).read(template["encrypted_path"], "templates")
assert hashlib.sha256(original).hexdigest() == template["sha256"]
fields = {
    "objet": "Test du canevas Docker",
    "corps": "Ce courrier fictif vérifie les champs du canevas après sa migration dans Docker. Il ne concerne aucun dossier réel.",
    "formule_politesse": "Je vous prie d’agréer, Maître, l’expression de ma considération distinguée.",
    "signataire": "Service de test",
}
rendered = OpenXmlTemplateRenderer().render(original, {mapping[key]: value for key, value in fields.items()})
output = Path("/verification")
output.mkdir(exist_ok=True)
(output / "canevas-original.docx").write_bytes(original)
(output / "courrier-fictif.docx").write_bytes(rendered)
pdf = LibreOfficePdfExporter().export(rendered, Path("/tmp/canvas-check"))
(output / "courrier-fictif.pdf").write_bytes(pdf)
print(json.dumps({"template_name": template["name"], "version": template["version"], "fields": list(mapping), "original_hash_verified": True, "docx_bytes": len(rendered), "pdf_bytes": len(pdf)}, ensure_ascii=False))
