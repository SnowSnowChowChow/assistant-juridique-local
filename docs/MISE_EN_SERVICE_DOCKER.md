# Reprise du corpus dans Docker

La copie du corpus Windows et le canevas sont repris avec une nouvelle clé de
chiffrement Linux. Les comptes et conversations Windows restent sur Windows.
Le nouveau volume contient **319 documents, 320 versions, 18 988 passages
BGE-M3 et un canevas à quatre champs** ; aucun compte ni conversation n'y est
repris. La comparaison intégrale confirme les **13 104 318 caractères**
conservés. Les deux accès authentifiés PISTE ont réussi.

La construction, la recette documentaire réelle et la bascule vers
**http://127.0.0.1:8010 sont validées techniquement**. Le contrôle du 5 octobre
2026 à **13:17:57 UTC**, enregistré dans
`data/benchmarks/rag-20261005/deployment-verification.json`, confirme le mode
documentaire, l'index sémantique prêt, l'écran de première inscription et le
canevas chiffré à quatre champs. La page et ses ressources répondent en 200 ;
l'administration sans connexion répond en 401. Créer maintenant le premier
administrateur depuis cette adresse. Les commandes ci-dessous permettent de
reproduire la procédure sur une autre copie.

BGE-M3 retrouve les passages sur le processeur, puis BGE reranker les classe.
**Qwen 3.8 27B** (`hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S`) prépare la requête
courte et choisit les identifiants de sources.
Le 27B est entièrement chargé sur le GPU au contrôle, avec **14 250 Mio
utilisés sur 16 380 Mio** et un contexte de **32 768 tokens**. Qwen 3.5 9B reste
configuré comme modèle secondaire Flash expérimental ; le parcours
documentaire normal n'utilise que le 27B. Le serveur rend les passages complets
avec références, dates et réserves ; aucune analyse libre du modèle n'est
affichée. Ce changement de modèle n'a pas nécessité de réindexer BGE-M3.

## Configuration locale

Le profil de préparation est `.docker.semantic.env`. Le profil actif est
`.docker.env` ; tous deux sont ignorés par Git. Le profil documentaire actif
utilise :

```dotenv
APP_PORT=8010
APP_IMAGE_TAG=semantic-dev
DOCKER_APP_TARGET=runtime-rag
APP_DATA_VOLUME=rag-juridique_app-data-semantic-20261005
EMBEDDING_PROVIDER=bge-m3
ANSWER_MODE=documentary
EMBEDDING_REVISION=5617a9f61b028005a4858fdac845db406aefb181
RERANKER_REVISION=953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e
CPU_MODEL_THREADS=8
DOCKER_SECRETS_DIR=./.secrets/docker
PISTE_CREDENTIALS_FILE=/run/secrets/piste.json
SOURCE_SYNC_HOURS=24
AUTOMATIC_SOURCE_SYNC=true
LLM_BASE_URL=http://ollama:11434/v1
LLM_MODEL=hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S
LLM_FLASH_MODEL=qwen3.5:9b
```

La collecte automatique est activée après les contrôles de reprise. Pour une
nouvelle copie, la garder désactivée jusqu'à ces contrôles.
Les chemins des poids Ollama et les autres réglages restent dans le fichier
local. Le cache Hugging Face persistant contient les deux révisions ci-dessus ;
les poids ne font pas partie de l'image ni du dépôt. PyTorch est verrouillé sur
son index CPU dans `backend/uv.lock`.

Deux recettes de six questions RH en `ANSWER_MODE=analysis` ont produit des
erreurs matérielles. L'analyse libre n'est pas validée pour préparer une
décision individuelle. `analysis` reste un mode expérimental, défaut de
l'installation Windows existante. La sélection documentaire ne prouve pas non
plus la pertinence des passages ou leur applicabilité au cas : elle donne accès
à leur texte, sans conclure à la place du lecteur.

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

La sauvegarde réelle protégée obtenue avant la nouvelle mise en service est :

```text
data/backups/docker-20261005-143349/volume.tar.gz
Taille : 103198539 octets
SHA-256 : d12896d0fc3b41f46a2bfc96bb7aacdd41c7a5740a29b9cbc4d8e7b4db4af46a
```

Cette archive contient des données et la clé Linux ; elle reste hors Git et
hors des images. Conserver son emplacement protégé lors d'une restauration.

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

Le contrôle du corpus et la reconstruction sont terminés. Les deux recettes
d'analyse libre ne valident pas cet usage : elles ont mis en évidence des
erreurs matérielles. La comparaison libre du 27B sur les mêmes passages a
également été arrêtée après des erreurs de soutien aux sources.

La recette finale documentaire du 27B est terminée dans
`data/benchmarks/rag-20261005/rag-six-themes-documentary-27b.json` : **six
rendus exacts**, sans texte juridique libre ajouté. Congés, CITIS, protection
fonctionnelle et discipline donnent des passages utiles ; temps de travail et
exécution du jugement donnent une abstention explicite. Les délais vont
d'environ **32 à 63 secondes**. La suite backend obtient **201 tests réussis
et un test ignoré**. La pertinence et la couverture juridique restent
distinctes de cette fidélité technique ; la charge à cinq utilisateurs n'est
pas mesurée.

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
  -e LEGAL_ANSWER_MODE=documentary `
  -e 'LEGAL_LLM_MODEL=hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S' `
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

Le corpus ne contient pas les dispositions CJA autour de L. 911 et ne couvre
pas complètement les décrets de congés ou leurs règles de report. Une date de
collecte ne démontre pas le droit applicable à une date antérieure. Pour la
jurisprudence, un passage peut être partiel et les demandes d'une partie ne
sont pas le dispositif du jugement. L'absence de texte adapté doit conduire à
une réserve, sans conclusion ajoutée par le modèle.

Dans ce mode, les clarifications sont fixes et le courrier automatique depuis
le chat est inhibé. Le remplissage manuel des quatre champs depuis Documents
reste possible. Le canevas garde la date originale du **28/02/2025** et un corps
long peut créer une page blanche ; la mise en page doit être contrôlée avant
transmission. La charge de cinq utilisateurs n'a pas été mesurée.

## Identifiants et mises à jour officielles

Exporter les identifiants Windows existants depuis le compte qui peut les déchiffrer :

```powershell
.\scripts\export-piste-docker.ps1
```

Le script crée `.secrets/docker/piste.json`, protégé par les droits Windows, sans afficher les valeurs. Le dossier est ignoré par Git et exclu du contexte Docker. Le fichier est monté en lecture seule côté serveur ; il reste en clair sur le disque hôte. Le secret DPAPI original est conservé.

Si une configuration Judilibre exige ultérieurement un `KeyId`, utiliser `scripts/export-piste-docker.ps1 -SetKeyId` : la saisie locale est masquée. Ne jamais placer la valeur dans le navigateur, un message, une commande Git ou un fichier suivi.

L’administration distingue identifiants présents, accès vérifié, collecte complète dans son périmètre et collecte partielle. Le bouton de vérification ne télécharge pas le corpus. Les sources sont parcourues séquentiellement toutes les 24 heures ; les erreurs sont enregistrées par source. Les reprises après un échec complet sont espacées d’au moins une heure. Une réponse 429 entraîne des tentatives limitées, puis une erreur visible si le quota reste atteint. Les collectes ciblées et plafonnées ne garantissent pas l’exhaustivité. Le rattrapage depuis 2007 reste manuel.

Au contrôle de bascule de **13:17:57 UTC**, le premier passage
`legifrance:auto`, commencé à **13:16:55 UTC**, est encore **en cours**.
PISTE est authentifié et l'accès Légifrance est confirmé dans le runtime.
Les états Judilibre et justice administrative y sont encore non renseignés ;
les contrôles CLI antérieurs ont vérifié les trois sources séparément. Ces
états ne doivent pas être assimilés à un échec, ni à une collecte complète.
Consulter le résultat de chaque source dans Administration après la fin du
passage programmé.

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

Pour revenir à l'instance précédente, arrêter le nouveau profil, rétablir le
fichier local sauvegardé et démarrer les services avec l'ancienne image, sans
la reconstruire :

```powershell
.\scripts\run-docker.ps1 -Action Stop
Copy-Item -LiteralPath .docker.previous.env -Destination .docker.env -Force
.\scripts\run-docker.ps1 -Action Start -Gpu
```

Après un arrêt avec `down`, démarrer seulement `app` ne recrée pas Ollama.
`Start -Gpu` redémarre le profil complet. L'équivalent Compose est
`docker compose --env-file .docker.env -f compose.yaml -f compose.models-readonly.yaml --profile gpu up -d --no-build`
pour le montage des modèles Windows en lecture seule. Réserver une commande
`up ... app` au cas où Ollama est déjà actif et joignable.

Le volume précédent `rag-juridique_app-data` et l’image `rag-juridique:gpu-smoke` sont conservés. Le volume sémantique reste disponible pour diagnostic ou reprise. Ne pas supprimer les volumes lors d’un arrêt. Ce lot conserve l’accès local sur 8010 ; la publication Internet relève du lot suivant.

Les données Windows sont préservées. Leur ancien index ne porte pas le nouveau
profil obligatoire : son lancement exige le code antérieur conservé dans Git,
ou une réindexation sur copie. Le retour arrière immédiat décrit ci-dessus
réutilise l’ancienne image et l’ancien volume Docker.

Les résultats réellement constatés sont consignés dans [VERIFICATION.md](VERIFICATION.md). Références des modèles : [BGE-M3](https://huggingface.co/BAAI/bge-m3), [reranker](https://huggingface.co/BAAI/bge-reranker-v2-m3), [PyTorch CPU avec uv](https://docs.astral.sh/uv/guides/integration/pytorch/).
