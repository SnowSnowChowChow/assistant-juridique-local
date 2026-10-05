# Bilan de reprise — RAG juridique local

État arrêté au **5 octobre 2026**, après la livraison documentaire, le test utilisateur et la correction du compteur. Ce fichier est le point d'entrée pour reprendre le travail. Les constats plus anciens restent dans `docs/VERIFICATION.md`.

## 1. Objectif et périmètre livré

L'objectif complet est un assistant juridique pour le service : documents officiels actualisés, recherche de jurisprudence, analyse justifiée par les sources et brouillons de courriers dans des canevas précis, pour cinq utilisateurs au maximum.

Le choix retenu pour cette première livraison est **la recherche documentaire locale**. Le modèle prépare une recherche et sélectionne des identifiants de passages ; le serveur restitue ensuite le texte conservé, avec références et réserves. Il ne publie aucune analyse juridique libre du modèle dans ce mode.

Les analyses rédigées et les courriers automatiques restent une étape suivante : les essais ont encore montré des erreurs d'interprétation avec le 9B et le 27B. Une citation correcte ne suffit pas à établir que la conclusion respecte le texte.

**Les deux services Docker sont actuellement arrêtés volontairement par l'utilisateur, après son test. Ne pas les redémarrer automatiquement pour relire ce bilan.**

## 2. Ce qui a été réalisé

### Préservation, Docker et GitHub

- Nettoyage initial ciblé, sauvegardes SQLite cohérentes tenant compte du journal WAL et conservation de l'installation Windows.
- Application et interface dans Docker ; Ollama dans un second conteneur utilisant le GPU. Le port est publié uniquement sur `127.0.0.1:8010`.
- Nouveau volume distinct ; ancienne image, ancien volume et ancienne configuration conservés pour revenir en arrière.
- Comptes et conversations Windows non importés. L'utilisateur a ensuite créé son propre compte et un premier dossier de test dans Docker.
- Dépôt GitHub privé ; code et documentation versionnés, données, poids, canevas, secrets et sauvegardes exclus du dépôt et des images.

### Corpus, embeddings et recherche

- Reprise initiale vérifiée : **319 documents officiels, 320 versions et un canevas Word**.
- Redécoupage borné à 6 000 caractères avec 200 caractères de recouvrement. Comparaison intégrale : **13 104 318 caractères conservés**, identifiants et relations officiels concordants.
- Calcul réel des embeddings BGE-M3 et reconstruction de la recherche textuelle et des vecteurs, y compris pour les documents inchangés : **18 988 passages au terme de la reprise initiale**.
- Reconstruction CPU d'environ 3 h 30 : préparation initiale de la base, pas durée d'une question.
- Profil d'index identifié par modèle, révision, dimension, normalisation et découpage. Refus des profils incompatibles et des index incomplets ; publication du nouvel index après contrôles.
- Amélioration de la requête lexicale, des variantes de mots et du filtrage des versions avant reclassement. La question complète reste utilisée par la recherche sémantique.
- Six anciennes dates de collecte présentées comme dates d'entrée en vigueur ont été corrigées. Une validité historique inconnue reste explicitement signalée.

### Sources et mises à jour

- Identifiants PISTE Windows repris dans un fichier secret Docker à accès restreint, sans affichage des valeurs ; original DPAPI préservé.
- Accès OAuth, Légifrance et Judilibre testés séparément avec de vrais appels. Le KeyId absent n'a pas empêché les appels Judilibre vérifiés.
- Programmation séquentielle toutes les 24 heures activée, avec plafonds, traitement des limites de débit, états et erreurs visibles. Le rattrapage depuis 2007 reste manuel.
- Les mises à jour ont commencé à enrichir le corpus. Une connexion vérifiée, une collecte commencée et une collecte achevée restent trois états différents.

### Canevas et interface

- DOCX original repris avec son nom, sa version, ses quatre champs et une nouvelle clé de chiffrement Linux.
- Remplissage manuel et export DOCX/PDF testés. Exemple court rendu et inspecté ; sauts de ligne Word corrigés.
- Administration complétée avec état de recherche, passages indexés et état des sources. Clarifications fixes en mode documentaire ; rédaction automatique et analyse des pièces jointes non actives dans ce parcours.
- Compteur corrigé après le test utilisateur : les dates UTC sans fuseau sont désormais interprétées comme UTC. Le navigateur français n'ajoute plus deux heures. Le temps écoulé est recalculé après une pause d'onglet.

## 3. Dernier état des données — contrôle sur copie, services arrêtés

La collecte a fait évoluer les chiffres depuis la migration et la recette initiales :

| Élément | Dernier compte constaté |
|---|---:|
| Documents | 358 |
| Versions | 360 |
| Passages | 20 959 |
| Canevas | 1 |
| Comptes Docker | 1 |
| Conversations Docker | 1 |
| Travaux Docker | 1 |

La dernière lecture n'a ni chargé les modèles ni redémarré l'application. Elle a utilisé une copie temporaire des fichiers SQLite, journal éventuel compris.

| Collecte | État enregistré | Résultat confirmé | Erreurs enregistrées |
|---|---|---|---:|
| Légifrance automatique | Partiel | 1 texte modifié | 1 |
| Judilibre automatique | Partiel | 39 décisions ajoutées | 1 |

Ne pas annoncer ces collectes comme complètes. Aucun passage automatique justice administrative n'était enregistré dans ce contrôle. Lire les détails d'erreurs dans l'administration lors de la prochaine reprise ; ne pas supposer que chaque erreur provient de l'arrêt utilisateur.

## 4. Configuration à retrouver

| Composant | Configuration |
|---|---|
| Profil local actif | `.docker.env`, ignoré par Git |
| Profil précédent | `.docker.previous.env`, conservé pour retour arrière |
| Profil de préparation | `.docker.semantic.env`, port de préparation 8011 ; ne pas le confondre avec le profil actif |
| Image corrigée prête | `rag-juridique:semantic-dev` |
| Volume de données | `rag-juridique_app-data-semantic-20261005` |
| Cache des modèles de recherche | `rag-juridique_model-cache` |
| Service application | `rag-juridique-app-1` |
| Service Ollama | `rag-juridique-ollama-1` |
| Adresse locale après démarrage | `http://127.0.0.1:8010` |
| Mode livré | `ANSWER_MODE=documentary` |
| Modèle principal | `hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S` |
| Modèle secondaire configuré | `qwen3.5:9b`, pour Flash expérimental ; non utilisé dans le parcours documentaire normal |
| Contexte Ollama | 32 768 tokens |
| Recherche et reclassement | BGE-M3 et BGE reranker sur CPU, PyTorch CPU |
| Collecte | `AUTOMATIC_SOURCE_SYNC=true`, fréquence 24 heures |

Le 27B prépare la requête **et** sélectionne les passages. Lors de la recette, il était entièrement chargé sur la RTX 2000 Ada, avec environ 14 250 Mio occupés au total sur les 16 380 Mio du GPU. BGE-M3 et le reranker restent sur CPU ; changer de modèle de rédaction ne nécessite pas de recalculer l'index.

Révisions du cache persistant :

- BGE-M3 : `5617a9f61b028005a4858fdac845db406aefb181`.
- Reranker : `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`.
- Profil : `7d195a1fc478d68061b1e31908fa9cc05cab68703e2b5def8f8f0479fe56eee9`.

Image du correctif de compteur : `sha256:7df0b0a6973301c5f7b937f58dff482f9abf4cd25443722207ac0d4ee6f0dcec`.

Les secrets restent dans les emplacements locaux protégés, notamment `.secrets/docker/piste.json` et `data/secrets/`. Ne jamais les recopier dans ce bilan, les logs ou Git. La clé Linux doit être sauvegardée avec les données chiffrées du volume.

## 5. Ce qui a été vérifié, et les limites

- Backend : **201 tests réussis, 1 ignoré** ; le test Word COM Windows n'est pas exécuté sous Linux.
- Frontend après correction du compteur : **9 tests réussis**, dont une régression en Europe/Paris ; TypeScript/Vite compilés ; image Docker reconstruite.
- CI frontend et backend Docker réussie sur le correctif `b2d31aa` : [contrôle GitHub](https://github.com/SnowSnowChowChow/assistant-juridique-local/actions/runs/37327005925).
- Reprise du corpus : textes, relations, recherche FTS et vecteurs comparés ; canevas déchiffré et empreinte originale vérifiée.
- Recette documentaire réelle du 27B : six questions, reproduction exacte des passages choisis, base et index inchangés pendant la recette. Délais observés avec modèles disponibles : environ 32 à 63 secondes.

| Thème de la recette | Résultat |
|---|---|
| Congés | L621-1 retrouvé ; modalités détaillées et report incomplets |
| CITIS | L822-21 à L822-24 sélectionnés avec conditions conservées |
| Protection fonctionnelle | Quatre passages pertinents sélectionnés |
| Discipline | Trois passages pertinents, dont L533-1 ; couverture des recours incomplète |
| Temps de travail | Abstention ; L611-1 présent dans le corpus mais non retrouvé dans cette recette |
| Exécution d'un jugement | Abstention ; CJA codifié absent du corpus initial vérifié |

Ces contrôles ne constituent pas une validation juridique d'une décision. La sélection peut être incomplète ou hors sujet, même lorsque la reproduction est exacte. Les versions historiques ne sont pas établies par la seule date de collecte.

### Dernier test utilisateur : deux problèmes distincts

**Affichage corrigé.** Le compteur partait à 120 minutes à cause du fuseau horaire. La correction est construite mais n'a pas été activée dans un service en fonctionnement : l'utilisateur a arrêté les conteneurs après son test. Le prochain démarrage les recréera avec l'image corrigée ; recharger ensuite la page avec Ctrl + F5.

**Temps de démarrage et sélection à diagnostiquer.** Un essai sur le télétravail a terminé en 4 min 37 s. Le premier appel au 27B à froid a pris environ 3 min 54 s, le second 6,16 s. Une mémoire système à 97 % et une forte activité disque ont été observées. Ce premier appel comprend le chargement et le traitement du modèle : ne pas attribuer toute sa durée au seul chargement sans mesure supplémentaire.

Huit des dix passages retrouvés concernaient le télétravail, mais aucun passage n'a été affiché. Le corpus contient des textes généraux sur ce sujet. La cause précise reste inconnue : sélection vide du modèle ou réponse rejetée par le parseur. Le message de réserve ne prouve donc pas une absence de documents. Le cadre spécifique de l'administration pénitentiaire doit aussi être documenté, sans le déduire des seuls textes généraux.

`ollama ps` dans le terminal Windows ne décrit pas l'instance Docker. Pour celle-ci, utiliser `docker exec rag-juridique-ollama-1 ollama ps`. Une consommation GPU de quelques watts avec presque aucune VRAM occupée indique qu'il ne calcule pas à cet instant, pas que toute la demande sera traitée sans GPU.

## 6. Priorités pour reprendre

1. **Diagnostiquer le refus de sélection sur le télétravail.** Dans `backend/app/orchestration/agent.py` et `grounding.py`, distinguer sélection vide et rejet JSON, avec motifs techniques sans questions, pièces ni secrets dans les logs. Évaluer un format JSON contraint et les consignes de sélection, puis rejouer les mêmes passages. Préserver le rendu exact côté serveur et la réserve lorsqu'aucune preuve adaptée n'existe.
2. **Mesurer le démarrage à froid et la mémoire.** Distinguer chargement Ollama, recherche CPU, reclassement, attente liée aux imports et sélection. Comparer avec/sans collecte simultanée sur une configuration de test réversible. Ne pas promettre les délais de la recette à chaud au premier lancement.
3. **Contrôler les collectes partielles.** Lire les erreurs enregistrées, vérifier l'index après les imports et constater l'accès aux trois sources. L'historique de collecte détermine les passages dus ; un redémarrage ne garantit pas une collecte complète immédiate.
4. **Compléter le corpus et améliorer le rappel.** Textes réglementaires utiles, CJA et versions applicables ; cas temps de travail à corriger. Vérifier à nouveau les thèmes RH avec références attendues.
5. **Ajouter la jurisprudence à la demande**, en complément de la veille périodique, puis qualifier des analyses liées aux preuves et aux faits du dossier.
6. **Reprendre les canevas métier.** Le canevas manuel conserve la date originale du 28/02/2025 et un destinataire fixe ; un corps long peut créer une page blanche. Définir les champs nécessaires, contrôler Word/PDF, puis automatiser les brouillons.
7. **Tester cinq utilisateurs**, leurs droits, le cloisonnement, la file d'attente et les délais réels. Aucun test de charge à cinq personnes n'est réalisé.
8. **Préparer l'accès distant sécurisé** seulement dans la tranche prévue : HTTPS, comptes personnels RAG, filtre des réseaux autorisés et essais de refus. Aucun port de box ni accès Internet entrant n'est configuré actuellement.

## 7. Démarrage lors de la prochaine session

Dans PowerShell, à la racine du projet :

```powershell
.\scripts\run-docker.ps1 -Action Check
.\scripts\run-docker.ps1 -Action Start -Gpu
```

Ouvrir `http://127.0.0.1:8010`, recharger avec Ctrl + F5 et utiliser le compte Docker déjà créé. Ne pas recréer une base ni réimporter les comptes Windows. `Start` utilise l'image existante sans la reconstruire. Une collecte due peut démarrer en arrière-plan.

```powershell
.\scripts\run-docker.ps1 -Action Logs
.\scripts\run-docker.ps1 -Action Stop
```

Ne pas ouvrir Qdrant local depuis deux processus : serveur, reconstruction et recette utilisant le même volume doivent être exécutés séparément. Ne pas reconstruire tous les embeddings pour corriger le compteur ou changer de LLM.

## 8. Versions, sauvegardes et retour arrière

- Dépôt privé : [assistant-juridique-local](https://github.com/SnowSnowChowChow/assistant-juridique-local).
- Branche : `codex/rag-semantic-corpus` ; dernier correctif de code : `b2d31aaa4e766e8ed6b1de987e01030dc9172c6c`.
- [PR nº 2](https://github.com/SnowSnowChowChow/assistant-juridique-local/pull/2), ouverte vers `codex/docker-clean-foundation` ; aucune fusion réalisée.
- Tag `v0.2.0-rag-dev` : livraison initiale `7ffc7ef`. Il précède le correctif de compteur ; utiliser la branche pour ce correctif.
- Sauvegarde Windows du code, du bundle Git et des données : `data/backups/20261005-152454`. Elle précède le correctif de compteur et ce bilan ; les nouveaux commits sont conservés dans Git.
- Dernière sauvegarde complète du volume enrichi, réalisée services arrêtés : `data/backups/docker-20261005-165455/volume.tar.gz`, 114 035 403 octets, SHA-256 `5974ef4d13bd5252781ab2452f6add19f330dc5fbb3e738167b8f1af36558db4`. Elle conserve les nouveaux imports, le compte Docker, son test et la clé de chiffrement Linux. Les permissions du dossier sont restreintes ; contrôle dans `data/benchmarks/docker-backup-reprise-20261005.json`.
- Sauvegarde du nouveau volume avant les collectes : `data/backups/docker-20261005-143349/volume.tar.gz`, 103 198 539 octets, SHA-256 `d12896d0fc3b41f46a2bfc96bb7aacdd41c7a5740a29b9cbc4d8e7b4db4af46a`. Elle comprend la clé Linux, mais pas les imports ni le compte de test créés ensuite.
- Volume précédent : `rag-juridique_app-data` ; image précédente : `rag-juridique:gpu-smoke` ; configuration : `.docker.previous.env`.

Retour à l'instance Docker précédente, uniquement si décidé lors de la reprise :

```powershell
.\scripts\run-docker.ps1 -Action Stop
Copy-Item -LiteralPath .docker.previous.env -Destination .docker.env -Force
.\scripts\run-docker.ps1 -Action Start -Gpu
```

Ne pas supprimer les volumes ni lancer de nettoyage Docker global. Le volume enrichi et le compte de test sont maintenant sauvegardés ; renouveler cette sauvegarde avant de futures modifications de données. Les sauvegardes antérieures restent conservées.

## 9. Organisation du dossier après rangement

| Emplacement | Usage |
|---|---|
| `BILAN_REPRISE.md` | Ce point de reprise, à lire d'abord |
| `README.md`, fichiers Compose, Dockerfile, lanceurs et configurations | Entrées et configuration de l'application ; chemins conservés |
| `backend/`, `frontend/` | Code, tests, dépendances et interface compilée |
| `scripts/` | Commandes reproductibles de démarrage, sauvegarde, migration et contrôle |
| `docs/` | Architecture, plan, sécurité, guides et vérifications détaillées ; index dans `docs/README.md` |
| `data/` | Données Windows ; ne pas effacer base, WAL, pièces, clés ou index |
| `data/benchmarks/` | Preuves et rapports locaux ; index dans `data/benchmarks/INDEX.md` ; chemins historiques conservés |
| `data/backups/`, `data/migration/` | Sauvegardes protégées et copie de migration ; conservées |
| `data/archives/diagnostics-local/20261005/` | Deux scripts ponctuels déplacés hors de la racine de `data` |
| `tools/git/`, `tools/installers/` | Git portable utilisé et archive de son installateur |
| `.secrets/`, `docker/secrets/`, `data/secrets/` | Secrets locaux ; hors Git |
| `models/`, volumes de cache et poids Ollama Windows | Modèles ; conservés |

Le cache temporaire Vite a été retiré. Le cache PNPM contenant des liens a été conservé pour éviter d'affecter leurs cibles ; les dépendances et caches de téléchargement utiles ne sont pas supprimés. Journal du rangement : `data/benchmarks/rangement-20261005.json`.

Les détails restent dans [le guide de mise en service](docs/MISE_EN_SERVICE_DOCKER.md), [le compte rendu des vérifications](docs/VERIFICATION.md) et [le plan d'action](docs/PLAN_ACTION.md).
