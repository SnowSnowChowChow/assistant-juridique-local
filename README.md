# Assistant juridique local

Pour reprendre le travail après le test du 5 octobre 2026, lire **[BILAN_REPRISE.md](BILAN_REPRISE.md)** à la racine. L'index des autres guides se trouve dans [docs/README.md](docs/README.md).

Application locale et multiutilisateur de recherche juridique française : modèles Qwen via
Ollama, passages reliés aux sources, documents internes, canevas Word, PDF et veille juridique.
Le profil Docker fonctionne en **mode documentaire** : il affiche les passages conservés, sans
rédiger automatiquement une conclusion juridique. L'analyse libre reste expérimentale.

## État de cette livraison

La première tranche verticale est exécutable. Elle comprend l'authentification avec rôles, le
cloisonnement des conversations, la file persistante, la recherche FTS5 + Qdrant, l'ingestion de
documents, les connecteurs Légifrance/Judilibre et justice administrative, la veille, les canevas
DOCX et l'export Word/PDF.
Le mode mock permet de vérifier les parcours de l'application avant le téléchargement
du modèle ; il ne mesure pas la qualité juridique.

## Reprise sémantique du 5 octobre 2026

La copie du corpus est importée dans un volume Docker distinct : **319 documents officiels,
320 versions et 18 988 passages indexés avec BGE-M3**. Le contrôle intégral retrouve exactement
les **13 104 318 caractères** conservés dans la source. Le volume contient un canevas Word à
quatre champs, aucun compte et aucune conversation. Les accès authentifiés à Légifrance et
Judilibre ont réussi. La programmation des sources toutes les 24 heures est activée.
Au contrôle du 5 octobre à 13:17:57 UTC, la première collecte Légifrance était encore
en cours ; cela ne prouve pas une collecte complète des trois sources.

Deux recettes de six questions RH ont révélé des erreurs matérielles dans les analyses
libres, malgré les citations. **Cet usage n'est pas validé pour orienter une décision.**
Le nouveau profil `ANSWER_MODE=documentary` limite le modèle à une requête courte et à des
identifiants de sources ; le serveur affiche ensuite leurs passages complets, avec les
références et réserves. Leur sélection ne prouve ni leur pertinence ni leur applicabilité
au dossier. Les clarifications sont fixes et le courrier Word automatique depuis le chat
est inhibé ; le remplissage manuel des quatre champs dans Documents reste disponible.

La construction, la recette documentaire réelle et la bascule sont **validées techniquement**.
Ouvrir **http://127.0.0.1:8010** et créer le premier compte administrateur. Le contrôle confirme
l'index sémantique prêt, le canevas chiffré et le refus de l'administration sans connexion.
Les **six résultats documentaires sont fidèles aux passages stockés** : quatre thèmes donnent
des passages utiles ; temps de travail et exécution d'un jugement donnent une abstention
explicite. Les délais mesurés vont d'environ **32 à 63 secondes**, sans essai simultané.
La suite backend obtient **201 tests réussis et un test ignoré**.

Le corpus reste incomplet pour certains sujets,
notamment le CJA autour de L. 911 et les décrets ou règles de report des congés. L'usage à cinq
utilisateurs n'a pas été mesuré. Le canevas conserve sa date originale du 28/02/2025 et un corps
long peut provoquer une page blanche : les fichiers doivent être relus avant transmission.

Voir le [guide de reprise et de retour arrière](docs/MISE_EN_SERVICE_DOCKER.md) et les [contrôles constatés](docs/VERIFICATION.md). L’installation Windows, le volume Docker précédent et les secrets restent conservés hors Git.

## Installation Windows

Ouvrir PowerShell dans ce dossier :

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
```

Pour un premier lancement sans télécharger Qwen :

```powershell
.\scripts\run-local.ps1 -Mock -WithoutHttps
```

Avec le modèle Qwen 3.8 27B déjà installé dans Ollama, double-cliquer sur
`lancer-assistant.bat` ou exécuter :

```powershell
.\lancer-assistant.bat
```

Le lanceur vérifie l'API Ollama et le modèle, construit l'interface, applique les migrations,
démarre Caddy puis FastAPI. Il ne démarre jamais un second serveur `llama.cpp`.

Ouvrir ensuite `https://localhost` et créer le premier compte administrateur. Pour un démarrage
de développement sans Caddy, utiliser `lancer-assistant.bat -WithoutHttps`, puis ouvrir
`http://127.0.0.1:8000`.

Le certificat `tls internal` peut afficher un avertissement tant que l'autorité locale Caddy n'a
pas été approuvée par l'administrateur Windows. Son ajout au magasin racine doit faire l'objet
d'une validation DSI/RSSI ; l'application ne le réalise pas silencieusement.

## Modèles locaux

Pour installer BGE-M3 et le reranker :

```powershell
.\scripts\setup.ps1 -WithRagModels
```

Pour télécharger les poids officiels Qwen, les convertir en Q6_K et installer llama.cpp CUDA :

```powershell
.\scripts\install-model.ps1
.\scripts\run-local.ps1
```

La conversion nécessite environ 50 Go temporaires. Le script épingle la révision officielle,
conserve uniquement le GGUF Q6_K par défaut et affiche son SHA-256. Le démarrage refuse de charger
Qwen si moins de 11 Gio de VRAM sont libres et réduit automatiquement le contexte à 16 384 tokens
si moins de 14 500 Mio sont disponibles.

## Reprise du projet et environnement Docker

Le [plan d'action](docs/PLAN_ACTION.md) décrit les étapes et leurs critères de
validation. Le [guide Docker](docs/DOCKER.md) prépare une instance isolée avec
des volumes distincts ; le [guide de versionnement](docs/VERSIONNEMENT.md)
décrit les branches, pull requests, tests et sauvegardes.

Le profil actif utilise **Qwen 3.8 27B**, identifié dans Ollama par
`hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S`, entièrement sur le GPU au contrôle
(14 250 Mio utilisés sur 16 380 Mio, contexte de 32 768 tokens). Le **27B prépare
la requête courte et choisit les sources**. Qwen 3.5 9B reste configuré comme
modèle secondaire pour le mode Flash expérimental ; le parcours documentaire
normal ne l'utilise pas. BGE-M3 et le reclassement utilisent le CPU. Les
modèles Windows sont montés en lecture seule. Pour démarrer et arrêter
l'instance locale sur **http://127.0.0.1:8010** :

```powershell
.\scripts\run-docker.ps1 -Action Start -Gpu
.\scripts\run-docker.ps1 -Action Stop
```

Le [compte rendu des vérifications](docs/VERIFICATION.md) précise les essais
réalisés et leurs limites. La reconstruction BGE du nouveau volume, les accès
PISTE et la recette documentaire du 27B sont vérifiés. Au redémarrage, l'état
runtime confirme PISTE et Légifrance ; les états Judilibre et justice
administrative sont encore non renseignés, distincts de leurs contrôles CLI
réussis auparavant. Ils ne doivent pas être interprétés comme des échecs.
`ANSWER_MODE=analysis` conserve l'analyse libre expérimentale. L'installation
Windows existante garde ce mode par défaut ; il n'est pas validé juridiquement.

Pour un nouveau clone, `docker.env.example` commence avec un modèle simulé,
sans poids à télécharger ni collecte externe. Les documents métier, canevas,
modèles et secrets restent hors de Git et des images.

## PISTE

Après avoir activé Légifrance et Judilibre dans l'application PISTE de production :

```powershell
.\scripts\set-piste-secret.ps1
```

Cette commande concerne Windows. Pour Docker, utiliser l'export protégé décrit
dans le [guide Docker](docs/DOCKER.md), puis vérifier les deux accès dans
l'administration. Identifiants configurés et accès effectivement vérifiés
sont deux états distincts.

Redémarrer ensuite l'application. Le bouton « Mettre à jour la base juridique » indexe les cinq
codes prioritaires, les décisions Judilibre récentes et la justice administrative récente. Le bouton
séparé « Importer l’historique RH depuis 2007 » lance le rattrapage historique ciblé.

## Jurisprudence administrative automatique

Lorsque la collecte automatique est activée, le serveur synchronise les archives XML
officielles de la justice administrative (Conseil d'État, CAA et TA) au démarrage, puis
toutes les 24 heures. Cette source ne dépend pas de PISTE. Par défaut, il parcourt les six
derniers mois et conserve au plus 500 décisions pertinentes par archive ; les doublons
sont ignorés à l'indexation. Le profil repris sur ce poste a la collecte automatique activée ;
un nouveau clone la conserve désactivée jusqu'aux contrôles du corpus et des accès.

Adapter si nécessaire dans `.env` :

```text
LEGAL_ADMINISTRATIVE_JURISPRUDENCE_MONTHS=6
LEGAL_ADMINISTRATIVE_JURISPRUDENCE_MAX_PER_ARCHIVE=500
LEGAL_ADMINISTRATIVE_JURISPRUDENCE_SYNC_HOURS=24
LEGAL_HISTORICAL_ADMINISTRATIVE_JURISPRUDENCE_SINCE=2007-01-01
LEGAL_HISTORICAL_ADMINISTRATIVE_JURISPRUDENCE_MAX_PER_QUERY=500
LEGAL_HISTORICAL_ADMINISTRATIVE_JURISPRUDENCE_MAX_TOTAL=10000
```

Le rattrapage historique interroge les fonds `CETAT` et `JURI` de l'API Légifrance. Il est
volontairement plafonné à 10 000 décisions dédoublonnées : il couvre les thèmes utiles (notation,
évaluation professionnelle, congés de longue maladie/durée, administration pénitentiaire,
exécution des jugements, droit du travail, discrimination, harcèlement et licenciement), sans
aspirer la base nationale entière. Les mises à jour ordinaires ne relancent pas ce rattrapage.

## Tests

```powershell
uv run --project backend pytest backend\tests
npm --prefix frontend run lint
npm --prefix frontend run test
```

Le test contractuel local de l'export PDF réel est désactivé par défaut. Pour l'exécuter dans une
session Windows où Word est installé :

```powershell
$env:LEGAL_TEST_WORD='1'
uv run --project backend pytest backend\tests\test_documents.py::test_real_word_pdf_export
```

Consulter [l'architecture](docs/ARCHITECTURE.md) et les [consignes de sécurité](docs/SECURITY.md)
avant toute ouverture sur le réseau. Une validation DSI/RSSI et un certificat interne sont requis
pour un usage administratif réel.

## Comparer les modèles Ollama

Le benchmark préchauffe les modèles, utilise la même demande et les mêmes paramètres, puis affiche
les vitesses de lecture du contexte et de génération. Les réponses complètes sont conservées sous
`data/benchmarks/` pour permettre une comparaison qualitative :

```powershell
.\scripts\benchmark-ollama.ps1
```

Pour mesurer séparément le coût du reasoning :

```powershell
.\scripts\benchmark-ollama.ps1 -Thinking
```
