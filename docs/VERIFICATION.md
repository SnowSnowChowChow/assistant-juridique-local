# Vérifications du RAG Docker

## Reprise du 5 octobre 2026

Le choix humain de livraison est le **mode documentaire** : le modèle sélectionne des identifiants et le serveur reproduit les passages stockés, avec leurs références. La pertinence de la sélection et l'applicabilité juridique restent à vérifier. Les analyses juridiques et les courriers libres générés par le modèle seront qualifiés dans une étape ultérieure.

Le corpus repris est dans un volume distinct ; les comptes et l'historique utilisateur n'ont pas été migrés. La reconstruction, sa comparaison intégrale et la recette documentaire finale avec le modèle 27B sont terminées : quatre thèmes présentent des sélections utiles et deux donnent une abstention explicite. **La livraison documentaire est maintenant en service local sur `http://127.0.0.1:8010`**, contrôlée le 5 octobre à 15:17:57 (heure de Paris), dans le périmètre décrit ci-dessous. Elle ne qualifie pas une analyse juridique libre.

L'image active est `rag-juridique:semantic-dev`, identifiant `sha256:21073fc691e033800b8ef2fa38f9cf7348ec94db19ba33708d87bbb1a9ceb59b`. Le code `cb3fa46` est publié et ses deux jobs CI frontend et backend Docker ont réussi. Le repère de la livraison documentaire est `v0.2.0-rag-dev` ; il ne désigne pas une validation d'analyse juridique.

| Contrôle | Résultat constaté | Limite |
|---|---|---|
| Sauvegarde SQLite | `data/backups/20261005-101857`, 319 documents, 320 versions, 18 680 passages. | Sauvegarde locale hors Git, inclut les écritures du journal WAL. |
| Migration sélective réelle | 319 documents, 320 versions, 18 680 passages et 1 canevas dans `rag-juridique_app-data-semantic-20261005`. Empreintes concordantes, références conservées et zéro violation des clés étrangères. | Six fausses dates d’entrée en vigueur sont corrigées. Aucune autre donnée privée ni clé Windows reprise. |
| Découpage du corpus réel | Reconstruction de tous les caractères stockés vérifiée sur les 320 versions. Nouveau compte attendu : 18 988 passages, tous au plus à 6 000 caractères. | Les séparateurs supprimés par l’ancien découpage ne peuvent pas être restaurés ; les caractères encore stockés sont conservés. |
| Modèles CPU réels | BGE-M3 produit 8 vecteurs de dimension 1024 en 31,12 s, chargement inclus ; reranker classe 2 passages en 10,34 s, chargement inclus. PyTorch 2.14.1+cpu. Les deux modèles déclarent le périphérique CPU. | Ces mesures incluent un chargement et ne constituent pas la mesure des six cas RH. Révisions exactes dans le guide de reprise. |
| API Légifrance réelle | OAuth et liste des codes réussis ; texte du CGFP récupéré, 2 073 089 caractères lors du contrôle. | Une connexion valide ne prouve pas l’exhaustivité du corpus ni l’absence de quota. |
| API Judilibre réelle | Recherche puis `/decision` réussis ; texte intégral de 4 275 caractères récupéré. | OAuth seul suffit dans la configuration vérifiée ; KeyId absent. |
| Secrets | Export DPAPI vers fichier serveur protégé : compte Windows, SYSTEM et Administrateurs seulement. Le rapport `data/benchmarks/git-secret-scan-20261005.json` consigne 142 fichiers versionnables et aucun fichier correspondant aux valeurs recherchées. | Le fichier Docker hôte est en clair ; répertoire ignoré par Git et exclu des images. Ce contrôle ciblé ne constitue pas un audit général des secrets. |
| Backend final | Sortie du contrôle final dans `rag-juridique:semantic-test` : **201 tests réussis, 1 ignoré, 2 avertissements, en 14,48 s** ; exécution isolée, sans réseau ni montage des tests. Ruff passe. Résultat consigné dans `final-build-checks.json`. | Le JSON consigne la sortie d'exécution communiquée ; le résultat ne découle pas des recettes métier. Test ignoré : Word COM Windows. Les services simulés ne remplacent pas les appels réels ci-dessus ni une validation juridique. |
| Imports interrompus | Quatorze nouveaux cas couvrent les annulations des threads Qdrant/CPU, du flush et du commit, les doubles annulations et les nettoyages impossibles. Un commit confirmé conserve les données et fichiers ; un résultat incertain bloque la recherche. Une synchronisation interrompue enregistre son état. | Contrôles sur bases et index jetables. Un arrêt brutal du système reste une situation à réconcilier hors ligne ; aucune garantie de reprise automatique après toute panne n’est annoncée. |
| Imports en arrière-plan | Test SQLite WAL avec deux connexions : un utilisateur peut être enregistré pendant le calcul d’un import. Vérifié pour upload, nouveau code, nouvelle version et décision. Une requête interactive passe entre deux lots CPU. | Calcul préparé avant toute écriture SQL, par lots de huit ; l’enregistrement final reste sérialisé. Ce contrôle ne mesure pas les délais à cinq utilisateurs. |
| Frontend | Trois tests réussis et compilation TypeScript/Vite réussie dans la construction finale `semantic-dev`, consignés dans `final-build-checks.json`. | Aucun navigateur de contrôle disponible dans cette session : inspection visuelle de l'administration non effectuée. La recette HTTP est distincte. |
| Administration HTTP réelle | Setup initial 201 puis 409, accès anonyme 401, protection CSRF 403 puis 200, connexion/déconnexion réussies. OAuth et les trois sources actuelles vérifiés. Le bouton ne modifie ni corpus ni historique. Copie jetable supprimée après contrôle. | Réalisé sur copie mock/hash pour garder le futur volume sans compte. La recherche vide est correctement déclarée non prête. Les pings Légifrance retournant 500 ont été remplacés par une lecture de métadonnées limitée à un résultat. |
| Canevas réel | Déchiffrement Linux, SHA original, nom, version 1 et quatre champs confirmés. Génération DOCX/PDF LibreOffice réelle ; sauts de ligne Word corrigés. Le courrier court tient sur une page, rendue et inspectée : logos, accents, zones remplies et pied de page lisibles. | Le modèle conserve la date et le destinataire fixes de l’original. Un corps long fait déborder ses paragraphes vides en une page blanche ; ce défaut de capacité doit rester visible pour les futurs canevas métier. |
| Reconstruction BGE complète | Terminée : 320 versions, 18 988 passages et vecteurs ; 173 versions redécoupées. Profil `7d195a1fc478d68061b1e31908fa9cc05cab68703e2b5def8f8f0479fe56eee9`. | Calcul CPU d’environ 3 h 30 sur ce poste ; ce délai de reconstruction ne représente pas le délai d’une recherche. |
| Comparaison intégrale après reconstruction | Contrôle réel réussi en 6,52 s : identifiants et champs officiels, 13 104 318 caractères reconstitués identiques, FTS/vecteurs/références concordants, canevas déchiffré avec empreinte originale. Toutes les tables privées sont vides. | Six anciennes dates de collecte sont corrigées en validité inconnue ; aucun autre changement des métadonnées officielles. |
| Sauvegarde du volume Docker | Archive locale `data/backups/docker-20261005-143349/volume.tar.gz`, 103 198 539 octets ; empreinte SHA-256 consignée ci-dessous. Droits d'accès Windows protégés. | Contrôle de sauvegarde communiqué par l'opérateur. L'existence et l'empreinte d'une archive ne prouvent pas, à elles seules, une restauration complète ; ne pas supprimer le volume précédent. |
| Sélection des versions | Les versions non applicables sont filtrées avant de limiter les candidats à trente. Trois régressions prouvent qu'un passage utile classé 35e survit à 34 candidats rejetés, aux dates actuelles ou historiques. | Une meilleure sélection ne suffit pas à certifier l'interprétation du modèle. |
| Recherche lexicale | Une requête courte facultative alimente FTS ; la question complète reste utilisée pour la recherche dense et le reclassement. Les apostrophes, les variantes singulier/pluriel et les mots de formulation sont traités ; la requête est bornée à 64 termes. | Mesure SQL sur la sauvegarde : « congés annuels » place L621-1 aux rangs 7/8, contre 2 846/2 847 pour la requête initiale. Ce gain de rappel ne garantit pas le classement final. Le CJA codifié est absent de cette sauvegarde. |
| Deux recettes d'analyse 9B | `rag-six-themes-initial.json` et `rag-six-themes-second.json` sont terminés : six réponses chacun, dix passages récupérés par question et citations structurellement valides. La relecture a détecté des chiffres ou interprétations non étayés et des transpositions de régime. | **Analyses non qualifiées pour la livraison.** `grounding-review.json` consigne le refus de livraison de l'analyse libre. Douze réponses techniques ne signifient pas douze réponses juridiquement validées. |
| Replay d'analyse 27B | `rag-27b-replay.json` est arrêté après les deux premiers essais, congés annuels et CITIS : des interprétations dépassent encore les passages. Le replay utilise les passages sauvegardés, sans ouvrir le corpus ni l'index. | **Aucune validation sur les six thèmes.** Le changement de taille du modèle ne suffit pas à résoudre les erreurs de fidélité. |
| Première recette documentaire 9B | `rag-six-themes-documentary.json` est terminé : six sorties, passages sélectionnés reproduits exactement et contrôles de citations valides. CITIS, temps de travail et protection fonctionnelle sélectionnent trois passages chacun ; congés, discipline et exécution ne sélectionnent aucun passage. Base et index déclarés inchangés. | Une sélection vide conduit à un avertissement explicite. L'exactitude de la reproduction ne démontre ni la pertinence ni l'exhaustivité ; cette recette ne valide aucune analyse juridique. |
| Garde-fous documentaires | Seuls des identifiants connus sont acceptés dans un JSON strict ; les passages sont rendus intégralement par le serveur. Les demandes de courrier et le mode approfondi ne contournent pas ce format. L'export Word automatique de la réponse est désactivé ; le remplissage manuel du canevas reste disponible. | Les pièces jointes ne sont pas analysées dans ce mode. Le mode d'analyse libre reste expérimental et ne fait pas partie de la livraison retenue. |
| Panne ou annulation d'une tâche | L'identifiant de la tâche est conservé avant le rollback SQL. Les tests de panne et d'annulation vérifient l'état final, l'annulation des écritures partielles et le traitement de la demande suivante. | Contrôles sur SQLite jetable et panne fictive, sans modèle ni index réel. Une panne du modèle donne un échec de tâche, jamais une analyse libre de repli. |
| Recette documentaire finale 27B | `rag-six-themes-documentary-27b.json` est **terminé**, avec `answer_mode=documentary` : six sorties, dix sources récupérées chacune, six contrôles de citations valides, six mentions de réserves et six contrôles de reproduction exacte. Base et index inchangés ; durée totale 260,176 s. Détail des sélections ci-dessous. | Dix sources récupérées ne signifient pas dix sources sélectionnées ou pertinentes. Deux thèmes donnent une abstention. Les mentions de réserves sont détectées lexicalement ; aucune validation juridique des six thèmes n'est déduite de ces contrôles. |
| Modèle 27B et GPU | `gpu-27b-observation.json` constate `hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S`, 100 % GPU dans Ollama, contexte 32 768 ; 14 250 Mio utilisés au total sur les 16 380 Mio du GPU. BGE et reranker restent sur CPU ; aucun réindexage pour ce changement de LLM. | Observation ponctuelle pendant la recette. La mémoire est l'utilisation totale du GPU, pas la seule taille des poids. Aucun débit ni délai garanti pour cinq utilisateurs n'est établi. |
| Bascule locale réelle | `deployment-verification.json` constate le service documentaire 27B sur `127.0.0.1:8010`, index BGE prêt avec 18 988 vecteurs, HTML et fichiers JS/CSS en HTTP 200, administration anonyme refusée en HTTP 401. Setup initial requis : zéro utilisateur, session, conversation et message ; un canevas, fichier présent et quatre champs attendus. | Contrôle local à 15:17:57, sans créer de compte de test. Il ne constitue pas une recette visuelle du navigateur ni une ouverture Internet. |
| Collecte automatique après bascule | Programmation toutes les 24 heures activée. Au contrôle de bascule, la première exécution `legifrance:auto` est `running`, démarrée à 15:16:55, sans import confirmé à cet instant. OAuth et l'accès Légifrance sont validés dans l'instance active. | Le démarrage du collecteur ne vaut pas synchronisation réussie. Les états d'accès Judilibre et justice administrative sont encore `null` dans cette instance : non vérifiés ici, malgré les essais CLI indépendants réussis. Consigner le bilan final de la première collecte. |
| Version et CI de livraison | Code `cb3fa46` publié ; les jobs frontend et backend Docker du [contrôle nº 37315085196](https://github.com/SnowSnowChowChow/assistant-juridique-local/actions/runs/37315085196) ont tous deux réussi. Repère de livraison : `v0.2.0-rag-dev`, avec documentation finale. | La CI n'utilise ni corpus, ni GPU, ni PISTE. La bascule et les recettes réelles sont vérifiées séparément. Les preuves du contrôle du dernier commit documentaire et de sa sauvegarde restent dans les rapports locaux hors Git. |

Sélections de la recette documentaire finale 27B, terminée le 5 octobre à 15:15:02 (heure locale) :

| Thème | Passages sélectionnés | Références affichées | Durée observée |
|---|---|---|---|
| Congés annuels | 1 | CGFP L621-1. Cette sélection ne couvre pas toutes les modalités de calcul et de report demandées. | 31,515 s |
| CITIS avec imputabilité reconnue | 4 | CGFP L822-21 à L822-24. | 54,757 s |
| Temps de travail | 0 | Abstention explicite ; L611-1 n'est pas retrouvé dans les dix sources de cet essai, bien qu'il soit présent dans le corpus. | 32,028 s |
| Protection fonctionnelle | 4 | CGFP L134-4, L134-5, R134-1 et R134-3. | 42,215 s |
| Procédure disciplinaire | 3 | CGFP L532-4, L532-5 et L533-1. | 34,454 s |
| Exécution d'un jugement administratif | 0 | Abstention explicite ; le CJA codifié manque dans ce corpus. Cela ne démontre pas l'absence de jurisprudence sur la question. | 63,100 s |

Ces durées correspondent à six questions générales traitées successivement sur ce poste, avec les modèles déjà disponibles. Les passages affichés sont exacts ; les références et leur portée doivent encore être appréciées pour chaque situation.

Empreinte SHA-256 de l'archive du volume, issue du contrôle de sauvegarde :

```text
d12896d0fc3b41f46a2bfc96bb7aacdd41c7a5740a29b9cbc4d8e7b4db4af46a
```

Les preuves métier locales sont conservées hors Git sous `data/benchmarks/rag-20261005/`, notamment `reindex-result.json`, `corpus-verification.json`, `final-build-checks.json`, `gpu-27b-observation.json`, `deployment-verification.json` et les rapports de recette nommés ci-dessus. Le contrôle du corpus certifie la concordance des **18 988 vecteurs BGE**, des passages FTS et de **13 104 318 caractères** reconstitués ; son champ `legal_quality_validated` reste `false`.

Le bilan de la première collecte automatique reste à constater : son démarrage ne démontre pas son achèvement. L'installation précédente, son volume, son image et sa configuration sont préservés pour le retour arrière. Les analyses juridiques et les courriers libres restent hors de la qualification acquise.

Le guide [MISE_EN_SERVICE_DOCKER.md](MISE_EN_SERVICE_DOCKER.md) décrit le profil, la migration, la réindexation, les secrets et le retour arrière. L’installation Windows, l’ancien volume et l’image précédente sont préservés. L’accès Internet et les nouveaux canevas métier ne font pas partie de cette tranche.

### Correctif d'affichage après le test utilisateur du 5 octobre

Le compteur ajoutait deux heures au lancement : les horodatages UTC de SQLite
étaient sérialisés sans fuseau et interprétés par le navigateur en heure locale.
L'interface traite désormais les dates API sans fuseau comme UTC et recalcule
le temps écoulé sur l'horloge réelle, y compris après une pause en arrière-plan.
Les dates de dernière vérification et de dernière mise à jour utilisent la même
conversion. Neuf tests frontend passent, dont une régression en Europe/Paris,
et la compilation TypeScript/Vite réussit. L'image corrigée `semantic-dev` est
construite ; les deux services restent arrêtés à la demande de l'utilisateur.
Le prochain démarrage avec le script Docker utilisera cette image.

Un essai réel sur le télétravail dans l'administration pénitentiaire a terminé en
4 min 37 s. Huit des dix extraits retrouvés mentionnent le télétravail, mais
aucun passage n'a été affiché par la sélection finale. Cela ne prouve pas
l'absence de textes dans le corpus : l'origine précise du refus (sélection
vide ou sortie rejetée) reste à diagnostiquer. La forte pression mémoire et
le chargement à froid du 27B ont aussi été observés ; les délais de la recette
avec modèles chargés ne constituent pas une garantie de délai au démarrage.

## Référence historique du 2 octobre 2026

Les constats ci-dessous décrivent la fondation avant la reprise sémantique ; les mentions « à faire », `hash` ou « corpus Linux neuf » ne décrivent pas la copie en préparation du 5 octobre.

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
