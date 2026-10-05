# Assistant juridique local

Application locale et multiutilisateur d'analyse juridique française : modèles Qwen via Ollama,
recherche documentaire, citations reliées aux sources, documents internes, canevas Word,
PDF et veille juridique. Les contrôles de citations ne constituent pas une validation du
raisonnement juridique.

## État de cette livraison

La première tranche verticale est exécutable. Elle comprend l'authentification avec rôles, le
cloisonnement des conversations, la file persistante, la recherche FTS5 + Qdrant, l'ingestion de
documents, les connecteurs Légifrance/Judilibre et justice administrative, la veille, les canevas
DOCX et l'export Word/PDF.
Le mode mock permet de valider toute l'application avant le téléchargement du modèle.

## Reprise sémantique du 5 octobre 2026

La copie du corpus est importée dans un volume Docker distinct : 319 documents officiels, 320 versions et le canevas Word à quatre champs. Les comptes et conversations ne sont pas repris. La recherche BGE-M3 et le reclassement CPU, les profils d’index, les mises à jour officielles toutes les 24 heures et leurs états dans l’administration sont implémentés. La reconstruction réelle de l’index et les six essais RH précèdent la bascule du service local sur 8010.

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

Sur le poste préparé, l'instance Docker locale utilise réellement **Qwen 3.5 9B
sur le GPU**, avec les modèles Windows montés en lecture seule. Ouvrir
**http://127.0.0.1:8010**. Pour démarrer et arrêter cette instance :

```powershell
.\scripts\run-docker.ps1 -Action Start -Gpu
.\scripts\run-docker.ps1 -Action Stop
```

Le [compte rendu des vérifications](docs/VERIFICATION.md) précise les essais
réalisés et leurs limites. La recherche utilise encore l'index de test `hash` ;
le corpus Linux est neuf et la collecte automatique reste désactivée. BGE,
la reprise des données Windows, les appels authentifiés aux API et la recette
juridique constituent les étapes suivantes du plan.

Pour un nouveau clone, `docker.env.example` commence avec un modèle simulé,
sans poids à télécharger ni collecte externe. Les documents métier, canevas,
modèles et secrets restent hors de Git et des images.

## PISTE

Après avoir activé Légifrance et Judilibre dans l'application PISTE de production :

```powershell
.\scripts\set-piste-secret.ps1
```

Redémarrer ensuite l'application. Le bouton « Mettre à jour la base juridique » indexe les cinq
codes prioritaires, les décisions Judilibre récentes et la justice administrative récente. Le bouton
séparé « Importer l’historique RH depuis 2007 » lance le rattrapage historique ciblé.

## Jurisprudence administrative automatique

Le serveur synchronise automatiquement les archives XML officielles de la justice administrative
(Conseil d'État, CAA et TA) au démarrage, puis toutes les 24 heures. Il ne dépend donc pas de PISTE
pour cette source. Par défaut, il parcourt les six derniers mois et conserve au plus 500
décisions pertinentes par archive ; les doublons sont ignorés à l'indexation.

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
