# Exécuter le RAG dans un environnement Docker isolé

Le conteneur contient l'application et son interface. Les comptes, documents,
index et clés de chiffrement restent dans un volume de données distinct. Ollama
peut tourner dans un second conteneur avec le GPU NVIDIA. Le navigateur ouvre
l'application ; il n'accède jamais directement à Ollama.

Cette configuration est une base de développement **locale** : le port de
l'application est publié uniquement sur `127.0.0.1`. Aucun accès Internet entrant, aucune redirection de
port de la box et aucun certificat HTTPS ne sont configurés ici.

## Instance préparée sur ce poste

Le profil documentaire est **en service local sur http://127.0.0.1:8010**.
Sa construction, sa recette réelle et sa bascule sont validées techniquement.
Ouvrir cette adresse et créer le premier compte administrateur : aucun compte
Windows n'a été repris.

Ollama utilise **Qwen 3.8 27B**
(`hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S`) pour choisir les passages, avec les
poids Windows montés en lecture seule. Au contrôle, il est entièrement sur le
GPU, avec **14 250 Mio utilisés sur 16 380 Mio** et un contexte de **32 768
tokens**. Le **27B prépare la requête courte et choisit les sources**. Qwen 3.5
9B reste configuré comme modèle secondaire Flash expérimental, sans être
utilisé par le parcours documentaire normal. BGE-M3 et le reranker utilisent
le CPU. Depuis la racine du projet, les commandes suivantes utilisent le
profil enregistré dans `.docker.env` :

```powershell
.\scripts\run-docker.ps1 -Action Check
.\scripts\run-docker.ps1 -Action Start -Gpu
.\scripts\run-docker.ps1 -Action Stop
```

Le script lit `.docker.env` et ajoute automatiquement l'override de modèles en
lecture seule lorsque `OLLAMA_EXISTING_MODELS` y est renseigné. Le port indiqué
par `APP_PORT` dans ce fichier est celui à ouvrir dans le navigateur.

La reprise du 5 octobre conserve **319 documents, 320 versions et 18 988
passages BGE-M3**, avec reclassement sur CPU. La comparaison intégrale des
**13 104 318 caractères** et les accès authentifiés Légifrance/Judilibre ont
réussi. Le nouveau volume contient un canevas à quatre champs et aucune donnée
de compte ou de conversation. Le [compte rendu](VERIFICATION.md) consigne les
contrôles et leurs limites.

Deux recettes de six questions ont révélé des erreurs matérielles dans
l'analyse libre. Le profil Docker utilise donc `ANSWER_MODE=documentary` : le
modèle prépare une recherche courte et choisit uniquement des identifiants de
sources ; le serveur affiche leurs passages complets. Il ne reprend aucun
texte juridique libre du modèle. Les clarifications sont fixes. Le choix des
passages peut néanmoins être incomplet ou hors sujet ; ce mode ne valide pas
leur applicabilité ni une décision individuelle.

La recette documentaire du 27B obtient six rendus exacts : passages utiles sur
congés, CITIS, protection fonctionnelle et discipline ; abstentions sur temps
de travail et exécution d'un jugement. Les délais mesurés sont d'environ
32 à 63 secondes. Les tests backend obtiennent 201 réussites et un test ignoré.
Ces contrôles valident le fonctionnement annoncé, sans garantir l'exhaustivité
du corpus ou les délais à cinq utilisateurs.

Le mode `ANSWER_MODE=analysis` reste expérimental et n'est pas validé
juridiquement. Il demeure le défaut de l'installation Windows existante.

## Reprise du corpus et recherche réelle

Le profil BGE-M3, les secrets PISTE, la migration sélective, la reconstruction de tous les vecteurs et le retour arrière sont décrits dans [MISE_EN_SERVICE_DOCKER.md](MISE_EN_SERVICE_DOCKER.md). Le démarrage d’un nouveau clone ci-dessous commence volontairement avec un corpus vide et des modèles simulés ; il ne remplace pas cette procédure de reprise.

## Prérequis

- Docker Desktop avec des conteneurs Linux et le moteur WSL 2 sous Windows.
- Pour Ollama dans Docker : pilote NVIDIA compatible WSL 2 et GPU visible dans
  le conteneur. Sous Linux natif, installer NVIDIA Container Toolkit.
- Prévoir l'espace et le quota réseau pour les images/dépendances. Les poids des
  modèles ne sont pas téléchargés lors de la construction.

Les réservations GPU suivent la [documentation Docker Compose](https://docs.docker.com/compose/how-tos/gpu-support/).
Les prérequis Windows suivent la [documentation Docker Desktop](https://docs.docker.com/desktop/features/gpu/).

## Premier démarrage après un nouveau clone

Depuis la racine du projet dans PowerShell :

```powershell
.\scripts\run-docker.ps1 -Action Check
.\scripts\run-docker.ps1 -Action Test
.\scripts\run-docker.ps1 -Action Build
.\scripts\run-docker.ps1 -Action Start
```

Le script crée `.docker.env` à partir de `docker.env.example` s'il est absent.
`Build` construit l’image ; `Start` démarre l’image existante sans la remplacer.
Après une modification du code, utiliser `Build` avant `Start`. Un retour arrière
utilise directement `Start` avec l’image précédente conservée.
Le réglage initial est `runtime-core`, LLM simulé et index `hash` : il sert à
valider le conteneur, les comptes et les canevas. **Ce n'est pas le profil cible
de recherche juridique par le sens.** La collecte automatique est désactivée.

Ouvrir `http://127.0.0.1:8000` et créer le compte administrateur de cette nouvelle
instance. Vérifier `http://127.0.0.1:8000/api/v1/health/ready` : `llm_mode=mock` est
attendu à ce stade. Cette route indique la configuration, elle ne prouve pas que
PISTE ou le modèle répondent effectivement.

Les canevas métier restent hors Git et hors image Docker. Après la création du
compte administrateur, les importer dans l'interface Canevas de cette instance.
L'absence d'un canevas prédéfini n'empêche pas le serveur de démarrer.

Le stage Docker `test` utilise `uv.lock` et les tests backend ; `runtime-core`
utilise aussi le verrouillage des dépendances et construit le frontend via
`npm ci`. Le service Uvicorn reste à **un seul worker**, car la file de travaux et
Qdrant embarqué sont gérés par ce processus unique.

## Brancher PISTE sans mettre les clés dans Git

L'application PISTE doit posséder les souscriptions production Légifrance et
Judilibre. L'accès OAuth nécessite le `client_id` et le `client_secret` ; la
présence de ces valeurs ne garantit pas les droits effectifs ni les quotas.

1. Sur ce poste, utiliser `scripts/export-piste-docker.ps1` depuis le compte
   Windows détenteur des identifiants DPAPI. Il crée le fichier protégé
   `.secrets/docker/piste.json` sans afficher les valeurs.
2. Sur un autre poste, préparer le même fichier depuis `docker/piste.example.json`
   dans un dossier privé dont les droits sont restreints avant sa saisie.
3. Régler `DOCKER_SECRETS_DIR=./.secrets/docker` et
   `PISTE_CREDENTIALS_FILE=/run/secrets/piste.json` dans `.docker.env`.
4. Recréer le service : `docker compose --env-file .docker.env up -d app`.

Le répertoire est monté en lecture seule ; aucun secret n'est copié dans l'image.
Le fichier reste un secret en clair sur le disque hôte : le montage ne le chiffre
pas. Les secrets DPAPI existants restent réservés à Windows et ne sont pas
déchiffrés ni migrés automatiquement. Les variables `LEGAL_PISTE_CLIENT_ID` et
`LEGAL_PISTE_CLIENT_SECRET` restent compatibles pour les installations existantes.

## Activer la recherche par le sens et Ollama GPU

Passer au moteur BGE sur une base neuve ou après une reconstruction contrôlée de
l'index. **Ne jamais réutiliser le même index avec des moteurs d'embedding
différents, même s'ils ont la même dimension.** Une synchronisation ordinaire
peut ignorer les documents inchangés et ne reconstruit pas tous leurs vecteurs.

Modifier `.docker.env` :

```dotenv
DOCKER_APP_TARGET=runtime-rag
EMBEDDING_PROVIDER=bge-m3
LLM_BASE_URL=http://ollama:11434/v1
LLM_MODEL=hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S
LLM_FLASH_MODEL=qwen3.5:9b
ANSWER_MODE=documentary
```

Puis :

```powershell
.\scripts\run-docker.ps1 -Action GpuCheck
.\scripts\run-docker.ps1 -Action Start -Gpu
docker compose --env-file .docker.env --profile gpu exec ollama ollama list
```

Sans `OLLAMA_EXISTING_MODELS`, le conteneur Ollama utilise son volume séparé,
initialement vide. Choisir une méthode explicite d'importation des modèles déjà
présents ou de téléchargement.
Exemple **uniquement si le téléchargement est souhaité** :

```powershell
docker compose --env-file .docker.env --profile gpu exec ollama ollama pull qwen3.5:9b
```

Le script ne lance jamais cette commande. Le port 11434 reste uniquement dans
le réseau Docker. Un seul modèle chargé et une seule génération parallèle sont
prévus pour limiter l'utilisation des 16 Go de mémoire GPU.
Le modèle 27B installé sur ce poste est réutilisé ; le passage
du 9B au 27B ne change pas les vecteurs BGE et ne demande pas de réindexation.

Pour réutiliser les modèles déjà installés sur Windows **sans téléchargement**,
ajouter leur chemin absolu dans `.docker.env` :

```dotenv
OLLAMA_EXISTING_MODELS=C:/Users/pauta/.ollama/models
```

Le script détecte ce réglage et active l'override en lecture seule :

```powershell
.\scripts\run-docker.ps1 -Action Start -Gpu
docker compose --env-file .docker.env -f compose.yaml -f compose.models-readonly.yaml --profile gpu exec ollama ollama list
```

L'override monte seulement la bibliothèque de modèles, jamais la base ou les
secrets du RAG. Les opérations de téléchargement/suppression de modèles y sont
impossibles puisque ce montage est en lecture seule. Utiliser
`run-docker.ps1 -Action Stop` pour arrêter cette variante. Lancer uniquement `app` sans profil GPU
reste possible pendant la validation du conteneur.

Les bibliothèques du stage `runtime-rag` sont verrouillées par le `uv.lock`
actuel, avec PyTorch CPU sans les dépendances CUDA Linux. BGE et le reranker
s’exécutent sur le processeur. Télécharger explicitement leurs révisions dans
`model-cache` avant la reconstruction, comme indiqué dans le guide de reprise.

Après contrôle du corpus et des accès, régler `AUTOMATIC_SOURCE_SYNC=true` pour
activer les trois sources séquentielles toutes les 24 heures : Légifrance,
Judilibre et justice administrative. Les plafonds et états de collecte restent
visibles ; le rattrapage historique depuis 2007 reste manuel.

Ce réglage est activé sur le profil repris. Au contrôle du **5 octobre 2026 à
13:17:57 UTC**, la collecte `legifrance:auto`, commencée à 13:16:55 UTC, est
encore en cours. Le runtime confirme l'authentification PISTE et l'accès
Légifrance ; Judilibre et justice administrative sont encore non renseignés
dans cet état runtime, malgré les contrôles CLI antérieurs réussis des trois
sources. Une source vérifiée n'est pas une collecte terminée : suivre les
résultats dans Administration avant d'annoncer la couverture mise à jour.

## Variante : conserver Ollama sur Windows

Une application Docker peut utiliser `LLM_BASE_URL=http://host.docker.internal:11434/v1`.
Il faut d'abord vérifier que l'API Ollama hôte est joignable depuis Docker : un
service lié uniquement à `127.0.0.1` peut rester inaccessible au conteneur. Ne
modifier son écoute et le pare-feu qu'avec une règle limitée aux réseaux locaux
nécessaires. Cette variante n'est pas activée par le script ; le conteneur GPU
évite de modifier l'écoute de l'API Windows.

## Canevas DOCX et PDF

Le remplissage DOCX conserve les éléments du canevas et fonctionne sous Linux.
L'export PDF utilise LibreOffice, avec un profil temporaire propre à chaque
document et un délai maximal. Sous Windows hors Docker, le réglage `auto`
conserve l'export Microsoft Word.

Dans le mode documentaire, le chat ne génère pas automatiquement de courrier
Word. L'écran Documents permet toujours de remplir manuellement les quatre
champs du canevas repris. Celui-ci conserve sa date originale **28/02/2025** ;
un corps long peut produire une page blanche. Ces limites doivent être
corrigées ou contrôlées sur le fichier avant transmission.

Les polices Carlito/Caladea présentes dans l'image sont des substitutions :
LibreOffice peut paginer autrement que Word. La présence d'un PDF valide ne
garantit pas une mise en page identique. Chaque canevas précis doit être relu
visuellement dans Word et dans le PDF avant livraison. La configuration Linux
n'utilise pas Microsoft Defender : l'analyse antivirus y est explicitement
désactivée. Un scanner Linux devra être intégré avant d'autoriser des imports
de fichiers dans un déploiement distant.

La conversion suit les [paramètres officiels LibreOffice](https://help.libreoffice.org/latest/en-US/text/shared/guide/start_parameters.html).

## Données, sauvegardes et versions

Un nouveau clone utilise trois volumes nommés par défaut :

| Volume | Contenu |
|---|---|
| `rag-juridique_app-data` | SQLite, Qdrant, pièces chiffrées, canevas, clé de chiffrement |
| `rag-juridique_model-cache` | Modèles BGE téléchargés et caches |
| `rag-juridique_ollama-models` | Modèles Ollama |

La reprise réelle utilise un volume distinct,
`rag-juridique_app-data-semantic-20261005`. Son archive protégée du 5 octobre
est `data/backups/docker-20261005-143349/volume.tar.gz` ; elle inclut la clé
Linux nécessaire aux pièces et au canevas chiffrés. Les poids de modèles et
les identifiants PISTE du disque hôte restent à sauvegarder séparément.

**Ne pas monter le `data/` Windows existant dans le conteneur.** La base contient
des chemins Windows et les pièces peuvent dépendre d'une clé DPAPI liée au
compte Windows. La reprise de ces données exige une migration explicite ; un
simple copier-coller ne suffit pas.

Le corpus repris reste ciblé : le CJA autour de L. 911 et les textes
complémentaires sur les congés et leurs reports ne sont pas complets. Les dates
de collecte ne prouvent pas la validité historique. Aucun essai à cinq
utilisateurs ni accès Internet n'est déclaré validé par cette reprise.

Pour arrêter : `run-docker.ps1 -Action Stop`. Le script conserve les volumes.
Ne pas utiliser `docker compose down --volumes` sans sauvegarde validée : cela
supprime les documents, les comptes et leurs clés. Une sauvegarde complète du
volume `app-data`, application arrêtée, doit inclure la clé de chiffrement.

Git versionne le code et la configuration exemple.
Les corpus, pièces, canevas métier, conversations, clés et modèles restent hors Git. Modifier
`APP_IMAGE_TAG` pour identifier une version locale testée. Les images de base
utilisent des tags explicites ou majeurs : consigner leurs digests après la
première construction validée pour une reproduction stricte.
