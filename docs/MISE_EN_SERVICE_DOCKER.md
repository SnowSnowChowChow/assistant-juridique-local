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

Pour sauvegarder ensuite ce volume, arrêter tous les conteneurs qui l’utilisent
(serveur, reconstruction ou recette), puis exécuter :

```powershell
.\scripts\backup-docker-volume.ps1 -VolumeName rag-juridique_app-data-semantic-20261005
```

Le script refuse un volume en cours d’utilisation. L’archive locale contient la
base, l’index, les pièces et la clé Linux ; son dossier est protégé par les droits
Windows. Les poids de modèles et les identifiants PISTE hôte restent séparés.
Le script suppose que l’image précédente `rag-juridique:gpu-smoke` est conservée.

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

Le script `scripts/verify-corpus-docker.py` vérifie ensuite la copie réelle,
serveur toujours arrêté. Il compare les champs et relations officiels, tous les
textes conservés, le contenu FTS et l’ensemble des identifiants Qdrant, ainsi que
le canevas déchiffré. Il exige `--confirm-server-stopped`, refuse les marqueurs
d’index incomplet et enregistre un rapport de métadonnées sans textes ni secrets.
Monter explicitement ce script dans le conteneur, la sauvegarde source en lecture
seule sous `/migration`, et le dossier du rapport sous `/verification`.

La recette `scripts/evaluate-rag-docker.py` s’exécute après ce contrôle, avant le
démarrage du serveur. Elle utilise les vrais modèles et les six questions RH,
avec SQLite en lecture seule ; les comptes, conversations et travaux restent
vides. Son rapport local contient les réponses et les passages. La revue doit
contrôler leur pertinence, le soutien de chaque affirmation et les réserves
ciblées ; la seule présence d’un identifiant de citation ne suffit pas.

Avant ces deux commandes, attendre la fin complète de la reconstruction et
arrêter tout serveur ou autre reconstruction utilisant le nouveau volume
`rag-juridique_app-data-semantic-20261005`. Ne pas exécuter les contrôles en
parallèle. Créer le dossier local des rapports depuis la racine du projet :

```powershell
New-Item -ItemType Directory -Force -Path data/benchmarks/rag-20261005 | Out-Null
```

Vérifier d’abord la conservation du corpus avec la sauvegarde source, sans
chargement des modèles :

```powershell
docker compose --env-file .docker.semantic.env -f compose.yaml run --rm --no-deps -T `
  --entrypoint python `
  -v "${PWD}/scripts/verify-corpus-docker.py:/verification-script.py:ro" `
  -v "${PWD}/data/migration/20261005:/migration:ro" `
  -v "${PWD}/data/benchmarks/rag-20261005:/verification" `
  app /verification-script.py --source /migration/source.sqlite --confirm-server-stopped
```

Le rapport est `data/benchmarks/rag-20261005/corpus-verification.json`. Attendre
un résultat `verified` et un code de sortie nul avant la recette suivante.

Ollama doit rester démarré et accessible sous `http://ollama:11434/v1` dans le
réseau Compose. `--no-deps` ne le démarre pas ; aucun serveur du RAG ne doit
utiliser le nouveau volume pendant la recette. Cette commande rejoint
naturellement le réseau Compose et interdit les téléchargements Hugging Face :

```powershell
docker compose --env-file .docker.semantic.env -f compose.yaml run --rm --no-deps -T `
  --entrypoint python `
  -e HF_HUB_OFFLINE=1 -e LEGAL_LLM_TIMEOUT_SECONDS=900 `
  -v "${PWD}/scripts/evaluate-rag-docker.py:/evaluation-script.py:ro" `
  -v "${PWD}/data/migration/20261005:/migration:ro" `
  -v "${PWD}/data/benchmarks/rag-20261005:/verification" `
  app /evaluation-script.py --timeout-seconds 900
```

Le rapport est `data/benchmarks/rag-20261005/rag-six-themes.json`. Les commandes
utilisent l’image sémantique déjà construite et le compte Linux `rag` ; elles
n’ajoutent ni compte, ni conversation, ni service publié. Le dossier des rapports
reste local et ignoré par Git. Un résultat technique réussi exige encore la
relecture juridique des réponses et de chacun de leurs passages cités.

## Identifiants et mises à jour officielles

Exporter les identifiants Windows existants depuis le compte qui peut les déchiffrer :

```powershell
.\scripts\export-piste-docker.ps1
```

Le script crée `.secrets/docker/piste.json`, protégé par les droits Windows, sans afficher les valeurs. Le dossier est ignoré par Git et exclu du contexte Docker. Le fichier est monté en lecture seule côté serveur ; il reste en clair sur le disque hôte. Le secret DPAPI original est conservé.

Si une configuration Judilibre exige ultérieurement un `KeyId`, utiliser `scripts/export-piste-docker.ps1 -SetKeyId` : la saisie locale est masquée. Ne jamais placer la valeur dans le navigateur, un message, une commande Git ou un fichier suivi.

L’administration distingue identifiants présents, accès vérifié, collecte complète dans son périmètre et collecte partielle. Le bouton de vérification ne télécharge pas le corpus. Les sources sont parcourues séquentiellement toutes les 24 heures ; les erreurs sont enregistrées par source. Les reprises après un échec complet sont espacées d’au moins une heure. Une réponse 429 entraîne des tentatives limitées, puis une erreur visible si le quota reste atteint. Les collectes ciblées et plafonnées ne garantissent pas l’exhaustivité. Le rattrapage depuis 2007 reste manuel.

Les imports préparent les vecteurs avant d’écrire dans SQLite. Le calcul procède
par petits lots afin qu’une recherche en attente puisse passer entre eux.
L’écriture finale reste brève et sérialisée ; importer un gros code ne doit pas
retenir le verrou d’écriture pendant tout son calcul sur le processeur.

Un arrêt demandé attend la fin d’un calcul CPU ou d’une écriture Qdrant déjà
lancés avant de libérer leur verrou. Un commit SQLite confirmé conserve ses
données, vecteurs et fichiers. Si le résultat du commit ne peut pas être établi,
l’index est marqué incomplet et la recherche refuse de l’utiliser : arrêter le
serveur puis reconstruire depuis SQLite, sans `--rechunk` lorsque des comptes ou
historiques existent. Les fichiers d’un commit incertain restent conservés pour
la réconciliation. Une synchronisation interrompue affiche une erreur et l’état
partiel si des imports ont été confirmés, ou échoué sinon.

## Démarrage et retour arrière

Après les contrôles de la copie, enregistrer le profil précédent dans
`.docker.previous.env`, puis reprendre le profil validé dans `.docker.env` avec
`APP_PORT=8010`. Sur ce poste, le profil de préparation est
`.docker.semantic.env`. Activer `AUTOMATIC_SOURCE_SYNC=true` seulement après
validation des connexions et de l’index. Ces fichiers restent hors Git.

```powershell
.\scripts\run-docker.ps1 -Action Start -Gpu
```

`Start` utilise l’image déjà construite. Pour une nouvelle version du code,
exécuter explicitement `scripts/run-docker.ps1 -Action Build` avant le démarrage.
Ne pas reconstruire l’image précédente lors d’un retour arrière.

Pour revenir à l’instance précédente, arrêter le nouveau service, rétablir le fichier local sauvegardé et utiliser l’ancienne image sans la reconstruire :

```powershell
docker compose --env-file .docker.env stop app
Copy-Item -LiteralPath .docker.previous.env -Destination .docker.env -Force
docker compose --env-file .docker.env -f compose.yaml `
  -f compose.models-readonly.yaml --profile gpu up -d --no-build app
```

Le volume précédent `rag-juridique_app-data` et l’image `rag-juridique:gpu-smoke` sont conservés. Le volume sémantique reste disponible pour diagnostic ou reprise. Ne pas supprimer les volumes lors d’un arrêt. Ce lot conserve l’accès local sur 8010 ; la publication Internet relève du lot suivant.

Les données Windows sont préservées. Leur ancien index ne porte pas le nouveau
profil obligatoire : son lancement exige le code antérieur conservé dans Git,
ou une réindexation sur copie. Le retour arrière immédiat décrit ci-dessus
réutilise l’ancienne image et l’ancien volume Docker.

Les résultats réellement constatés sont consignés dans [VERIFICATION.md](VERIFICATION.md). Références des modèles : [BGE-M3](https://huggingface.co/BAAI/bge-m3), [reranker](https://huggingface.co/BAAI/bge-reranker-v2-m3), [PyTorch CPU avec uv](https://docs.astral.sh/uv/guides/integration/pytorch/).
