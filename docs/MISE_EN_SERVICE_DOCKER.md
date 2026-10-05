# Reprise du corpus dans Docker

L’application utilise une copie du corpus Windows et une nouvelle clé de chiffrement. Les comptes et conversations Windows restent sur Windows. Le premier administrateur de Docker se crée depuis l’écran de première connexion sur `http://127.0.0.1:8010`.

Qwen 3.5 9B rédige sur le GPU. BGE-M3 retrouve les passages sur le processeur, puis BGE reranker les classe. Une réponse reste limitée à ce que les passages retrouvés permettent d’établir ; le corpus ciblé ne constitue pas une base exhaustive du droit.

## Configuration locale

Les valeurs de ce poste sont dans `.docker.env`, ignoré par Git. Le profil sémantique utilise :

```dotenv
APP_PORT=8010
APP_IMAGE_TAG=semantic-dev
DOCKER_APP_TARGET=runtime-rag
APP_DATA_VOLUME=rag-juridique_app-data-semantic-20261005
EMBEDDING_PROVIDER=bge-m3
EMBEDDING_REVISION=5617a9f61b028005a4858fdac845db406aefb181
RERANKER_REVISION=953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e
CPU_MODEL_THREADS=8
DOCKER_SECRETS_DIR=./.secrets/docker
PISTE_CREDENTIALS_FILE=/run/secrets/piste.json
SOURCE_SYNC_HOURS=24
LLM_BASE_URL=http://ollama:11434/v1
```

`AUTOMATIC_SOURCE_SYNC` est activé après les contrôles de reprise. Les chemins des poids Ollama et les autres réglages restent dans le fichier local. Le cache Hugging Face persistant contient les deux révisions ci-dessus ; les poids ne font pas partie de l’image ni du dépôt. PyTorch est verrouillé sur son index CPU dans `backend/uv.lock`.

## Sauvegarde et reprise sur une nouvelle copie

1. Exécuter `scripts/backup-project.ps1` depuis le compte Windows qui possède les secrets DPAPI. Il produit une sauvegarde SQLite cohérente incluant les écritures du journal et restreint les droits Windows du dossier de sauvegarde.
2. Copier uniquement cette base et le DOCX original dans un dossier de migration hors Git. Choisir un nouveau `APP_DATA_VOLUME` dans un fichier `.docker.migration.env` copié du profil local. Garder `AUTOMATIC_SOURCE_SYNC=false`.
3. Construire l’image `runtime-rag`, puis importer sans démarrer de serveur :

```powershell
docker compose --env-file .docker.migration.env build app
docker compose --env-file .docker.migration.env run --rm --no-deps `
  -v "${PWD}/data/migration/20261005:/migration:ro" app `
  python -m app.migration --source /migration/source.sqlite `
  --target /app/data/legal_assistant.db --data-dir /app/data `
  --template /migration/canevas.docx
```

La migration refuse une destination déjà remplie, une source avec journal non consolidé ou un canevas dont l’empreinte ne correspond pas. Elle conserve les identifiants et relations officiels, compare les empreintes, contrôle les clés étrangères et exclut les tables privées. Six dates de collecte utilisées par l’ancien import comme dates d’entrée en vigueur sont corrigées ; leur validité historique reste inconnue.

Le DOCX est chiffré avec la nouvelle clé Linux. Son nom, sa version, ses quatre champs et son empreinte originale sont conservés. La clé Linux et les fichiers chiffrés doivent toujours être sauvegardés ensemble.

## Modèles et reconstruction de l’index

Télécharger explicitement les révisions dans le cache persistant :

```powershell
Get-Content scripts/download-semantic-models.py -Raw | `
  docker compose --env-file .docker.migration.env run --rm --no-deps -T `
  --entrypoint python app -
```

Puis reconstruire tous les passages et vecteurs, serveur arrêté :

```powershell
docker compose --env-file .docker.migration.env run --rm --no-deps app `
  python -m app.rag.reindex --rechunk --batch-size 8
```

`--rechunk` est réservé à la copie de migration sans ancien historique de citations. Le texte conservé est redécoupé en fenêtres de 6 000 caractères au maximum, avec 200 caractères de recouvrement. Les séparateurs non stockés par l’ancien système ne peuvent pas être restaurés à l’identique ; aucun caractère encore présent dans les anciens passages n’est supprimé.

Une reconstruction ultérieure avec le même découpage utilise la commande sans `--rechunk` : elle recalcule aussi les documents inchangés et conserve les identifiants des passages. Une synchronisation de sources ne remplace pas cette commande.

Chaque index porte le fournisseur, modèle, révision, dimension, normalisation et découpage. Une collection séparée reçoit les nouveaux vecteurs. Le manifeste est publié seulement après concordance SQLite/FTS/vecteurs et validation du commit. Une interruption laisse un marqueur qui bloque la recherche ; relancer la reconstruction avant de redémarrer. Aucun index `hash` ne peut être utilisé comme index BGE-M3.

## Identifiants et mises à jour officielles

Exporter les identifiants Windows existants depuis le compte qui peut les déchiffrer :

```powershell
.\scripts\export-piste-docker.ps1
```

Le script crée `.secrets/docker/piste.json`, protégé par les droits Windows, sans afficher les valeurs. Le dossier est ignoré par Git et exclu du contexte Docker. Le fichier est monté en lecture seule côté serveur ; il reste en clair sur le disque hôte. Le secret DPAPI original est conservé.

Si une configuration Judilibre exige ultérieurement un `KeyId`, utiliser `scripts/export-piste-docker.ps1 -SetKeyId` : la saisie locale est masquée. Ne jamais placer la valeur dans le navigateur, un message, une commande Git ou un fichier suivi.

L’administration distingue identifiants présents, accès vérifié, collecte complète dans son périmètre et collecte partielle. Le bouton de vérification ne télécharge pas le corpus. Les sources sont parcourues séquentiellement toutes les 24 heures ; les erreurs sont enregistrées par source. Les reprises après un échec complet sont espacées d’au moins une heure. Une réponse 429 entraîne des tentatives limitées, puis une erreur visible si le quota reste atteint. Les collectes ciblées et plafonnées ne garantissent pas l’exhaustivité. Le rattrapage depuis 2007 reste manuel.

## Démarrage et retour arrière

```powershell
.\scripts\run-docker.ps1 -Action Start -Gpu
```

Pour revenir à l’instance précédente, arrêter le nouveau service, rétablir le fichier local sauvegardé et utiliser l’ancienne image sans la reconstruire :

```powershell
docker compose --env-file .docker.env stop app
Copy-Item -LiteralPath .docker.previous.env -Destination .docker.env -Force
docker compose --env-file .docker.env -f compose.yaml `
  -f compose.models-readonly.yaml --profile gpu up -d --no-build app
```

Le volume précédent `rag-juridique_app-data` et l’image `rag-juridique:gpu-smoke` sont conservés. Le volume sémantique reste disponible pour diagnostic ou reprise. Ne pas supprimer les volumes lors d’un arrêt. Ce lot conserve l’accès local sur 8010 ; la publication Internet relève du lot suivant.

Les résultats réellement constatés sont consignés dans [VERIFICATION.md](VERIFICATION.md). Références des modèles : [BGE-M3](https://huggingface.co/BAAI/bge-m3), [reranker](https://huggingface.co/BAAI/bge-reranker-v2-m3), [PyTorch CPU avec uv](https://docs.astral.sh/uv/guides/integration/pytorch/).
