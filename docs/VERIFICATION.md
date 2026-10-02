# Vérifications — fondation Docker et versionnement

État consigné le 2 octobre 2026. Ce document rapporte les vérifications réalisées pendant la préparation du projet. Il ne constitue ni un audit de sécurité complet ni une validation juridique des réponses.

## Ce qui est vérifié

| Vérification | Résultat constaté | Portée du résultat |
|---|---|---|
| Sauvegarde et nettoyage | Sauvegarde avant nettoyage dans `data/backups/20261002-163618`, puis sauvegarde de la reprise dans `data/backups/20261002-170536` ; douze cibles de caches et fichiers temporaires nettoyées ; corpus Windows et fichiers DPAPI préservés. | Le nettoyage conserve les données et le travail utiles. Il ne reconstruit pas l’index documentaire et ne migre pas les pièces vers Linux. Les volumes Docker nécessitent une sauvegarde distincte. |
| Dépôt GitHub | Dépôt existant [SnowSnowChowChow/assistant-juridique-local](https://github.com/SnowSnowChowChow/assistant-juridique-local) confirmé privé. Branche `codex/docker-clean-foundation` publiée et [demande de fusion nº 1](https://github.com/SnowSnowChowChow/assistant-juridique-local/pull/1) créée. | Le dépôt sert au code, à la documentation et aux configurations sans secrets. La fusion dans `main` passe par cette demande. |
| Docker | Docker Desktop fonctionne avec un moteur Linux actif. La construction finale de l’image `runtime-core` réussit. | Le fonctionnement des modèles de recherche BGE reste à valider ; les essais GPU et PDF réalisés sont décrits séparément ci-dessous. |
| Application locale | Application recréée, accessible sur `http://127.0.0.1:8010`. Le contrôle de disponibilité répond avec modèle local et `piste_configured=false`. | L’entrée est locale et en HTTP pour le développement. Aucun accès public HTTPS ni filtrage des IP professionnelles n’a été validé. Les credentials Windows ne sont pas automatiquement chargés dans le conteneur. |
| Frontend | Trois tests réussis. | Ils couvrent les comportements testés ; ils ne remplacent pas une vérification complète de l’interface dans les navigateurs de production. |
| Backend | Suite finale exécutée dans l’image Docker avec les sources embarquées : **63 tests réussis, un test ignoré, en 8,47 secondes**. Aucun montage de code ni correctif `PYTHONPATH` n’est utilisé. | Les deux tests supplémentaires de l’interface Ollama sont inclus. Le test ignoré est celui de l’export Word COM Windows. Les tests utilisent majoritairement des services simulés et ne remplacent pas des essais juridiques réels. |
| CI GitHub | Les deux jobs frontend et backend Docker du [contrôle nº 2](https://github.com/SnowSnowChowChow/assistant-juridique-local/actions/runs/37024685263) réussissent sur la version de code `2f7880c`. La construction `runtime-core` depuis le clone du dépôt réussit également. | Aucun corpus, secret du poste, GPU ni accès PISTE n’est utilisé dans ces jobs. La CI vérifie la construction et les tests techniques. |
| GPU et Ollama | `nvidia-smi` détecte la RTX 2000 Ada avec 16 380 Mio. `ollama ps` indique `qwen3.5:9b`, 100 % GPU, contexte 32 768. La mémoire GPU totale utilisée observée est de 7 416 Mio. Une inférence réelle renvoie « Test Docker GPU réussi. ». | Génération technique vérifiée. L’essai à froid dure 74,1 secondes, dont environ 54 secondes de chargement. La mémoire observée est l’utilisation totale du GPU, pas la seule taille des poids du modèle. Un essai court ne mesure pas les délais des dossiers juridiques ou de cinq utilisateurs. |
| LibreOffice et PDF | Un DOCX fictif est converti en un PDF d’une page et de 14 542 octets. Son texte est vérifié avec PyMuPDF. | La conversion est effective et le contenu attendu est présent. Aucun contrôle visuel d’un canevas institutionnel ni validation juridique n’est revendiqué. |
| PISTE | L’application présentée par l’utilisateur est activée et validée en production, avec souscriptions Légifrance et Judilibre. Le fichier `data/secrets/piste.dpapi` existe sur Windows. | Aucun accès authentifié réel aux API n’a été validé pendant ces contrôles. La présence d’un fichier chiffré ne démontre pas la validité de ses credentials. |

## Corrections couvertes par le dernier contrôle backend

- La demande d’exécution d’un jugement peut maintenant déclencher la question sur son dispositif, même sans mention de congé ou d’accident. Une question générale sur les recours n’exige pas un jugement déjà rendu.
- Le cas de test institutionnel fournit le statut de l’agent et l’état de l’instruction d’imputabilité. Le garde-fou qui distingue accident, reconnaissance et congé est conservé, ainsi que le contrôle du contexte DISP/DRHRS transmis au modèle.
- Les résultats de recherche historique Légifrance conservent leurs titres et métadonnées au lieu d’être réduits à leurs seuls identifiants.

Ces corrections sont vérifiées dans le périmètre des tests. Elles ne démontrent pas, à elles seules, l’exactitude d’une analyse juridique produite avec un modèle réel.

## Contrôles encore à effectuer

| Contrôle | Statut actuel | Résultat à consigner après exécution |
|---|---|---|
| Performance sur les cas métier | À vérifier après mise en service du corpus et de la recherche réelle. | Temps de recherche, génération à chaud, consommation et attente sur des cas représentatifs ; distinguer ces mesures de l’essai court à froid. |
| Rendu des canevas sous Linux | À inspecter après leur migration. | DOCX/PDF ouverts et rendus inspectés : logos, dates, accents, tableaux et pagination. Le test Word Windows ignoré ne vérifie pas le rendu LibreOffice. |
| BGE et reclassement | À faire. | Modèles effectivement chargés, corpus réindexé dans un index compatible, pertinence évaluée sur les cas métier. |
| API Légifrance et Judilibre | À vérifier avec credentials côté serveur. | Accès authentifié réussi séparément, absence de secret dans les journaux, état des quotas et erreur éventuelle documentés. |
| Corpus et canevas Windows dans Docker | Migration à préparer. | Import sur une copie, correspondance des références et chemins, lecture des fichiers chiffrés, récupération des canevas et génération DOCX comparée à l’original. |
| Cinq utilisateurs réels | À vérifier. | Isolement des dossiers et téléchargements, mise en file et annulation, comportement après interruption ; délais observés. |
| Internet | Non publié. | Ce contrôle appartient au lot ultérieur HTTPS, certificats, filtre d’IP et essais depuis un réseau extérieur. |

## Limites actuelles à conserver visibles

**Le conteneur démarre avec un corpus Linux neuf.** Le corpus Windows préservé n’est pas automatiquement utilisé. Monter le dossier Windows ne suffit pas : les clés DPAPI et les chemins absolus enregistrés doivent être traités par une procédure de migration testée. Une nouvelle clé Linux ne doit pas être présentée comme capable de déchiffrer les anciens fichiers Windows.

**La recherche utilise encore `hash`.** Ce fournisseur facilite les essais, mais il n’offre pas la recherche sémantique attendue pour les cas juridiques. Le passage à BGE exige la reconstruction cohérente des vecteurs existants. Le détail de ce travail est le lot 1 du [plan d’action](PLAN_ACTION.md).

**La couverture officielle reste ciblée et les accès réels ne sont pas encore confirmés.** Les connecteurs disponibles, une application PISTE validée et un test avec des réponses simulées ne prouvent pas que la base est à jour ou exhaustive. La programmation actuelle de la justice administrative ne vaut pas automatisation de toutes les sources.

**Les citations sont contrôlées surtout dans leur structure.** Une référence acceptée doit encore être confrontée à ce qu’affirme la réponse, à la version du texte et à la portée de la décision citée. Les projets de décisions et de courriers nécessitent une relecture métier.

**Aucune publication Internet n’est réalisée.** Le port local 8010 sert au développement. Les paramètres HTTPS publics, la redirection de la box et le filtre des IP professionnelles seront préparés puis testés dans un lot distinct.

Le compte rendu des essais techniques GPU/PDF est conservé localement dans `data/benchmarks/docker-verification-20261002.json`, hors du dépôt Git. Il indique explicitement que la qualité juridique n’a pas été testée.

## Commandes de contrôle

Les commandes suivantes permettent de reproduire les contrôles techniques. Les résultats constatés ci-dessus concernent la version vérifiée lors de cette livraison ; une nouvelle exécution peut produire des durées différentes.

Frontend :

```powershell
npm --prefix frontend run test
```

Image de test Docker, avec ses sources embarquées :

```powershell
docker build --target test --tag rag-juridique-tests:dev .
docker run --rm --network none --read-only --tmpfs /tmp:rw,size=512m -e PYTHONDONTWRITEBYTECODE=1 -e 'PYTEST_ADDOPTS=-p no:cacheprovider' rag-juridique-tests:dev pytest -q
```

Le résultat final de 63 tests réussis est obtenu dans l’image reconstruite, avec les sources embarquées et les deux tests Ollama inclus. Les appels réseau sont désactivés dans cette exécution : elle ne valide pas les API officielles réelles.

Construction de l’image d’application :

```powershell
docker build --target runtime-core --tag rag-juridique:dev .
```

Contrôle de disponibilité de l’application locale :

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8010/api/v1/health/ready'
```

Contrôle du GPU et du modèle chargé, avec la configuration décrite dans [DOCKER.md](DOCKER.md) :

```powershell
docker compose --env-file .docker.env --profile gpu exec ollama nvidia-smi
docker compose --env-file .docker.env --profile gpu exec ollama ollama ps
```

`ollama ps` décrit les modèles encore chargés à l’instant du contrôle. Après leur déchargement, une liste vide ne contredit pas l’essai d’inférence réalisé auparavant. La conversion PDF est vérifiée sur un DOCX fictif ; la reprise des vrais canevas fait partie des contrôles restants.

Après chaque contrôle réel restant, remplacer son statut et consigner le résultat observé, la commande utilisée et les limites. Ne pas déduire un succès du seul lancement d’une commande.
