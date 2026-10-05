# Plan d’action — RAG juridique du service

État de référence : 2 octobre 2026. Ce document distingue les fonctions déjà présentes dans le code, les validations encore nécessaires et les évolutions à réaliser. Un lot n’est terminé que lorsque ses critères d’acceptation sont vérifiés.

## Point de reprise du 5 octobre

La tranche « corpus Docker » traite la migration sélective des 319 documents,
la recherche BGE-M3 CPU, les profils d’index, les dates de validité inconnues,
les connexions PISTE, la programmation séquentielle des trois sources et les
états de l’administration. L’ancien volume, les données Windows et le code
antérieur restent conservés. Les résultats effectivement vérifiés figurent
dans [VERIFICATION.md](VERIFICATION.md) ; le guide
[MISE_EN_SERVICE_DOCKER.md](MISE_EN_SERVICE_DOCKER.md) donne les commandes.

Les tableaux et lots ci-dessous décrivent le point de départ du 2 octobre et
les objectifs du produit. Ils ne remplacent pas le constat courant. Restent
distincts de cette tranche : publication Internet, enrichissement documentaire
au-delà des fonds ciblés, recherche de jurisprudence à la demande, nouveaux
canevas métier et recette avec cinq utilisateurs.

## Objectif

Fournir à cinq utilisateurs au maximum un assistant qui retrouve des textes officiels et des jurisprudences pertinentes, explique les règles applicables à une situation et prépare des projets de courriers dans des canevas définis par le service.

Le modèle local rédige à partir des passages retrouvés. Il n’a pas besoin de charger toute la base documentaire dans la mémoire du GPU. La fiabilité dépend surtout du corpus, des dates des textes, de la qualité de la recherche et du lien entre chaque conclusion et ses sources.

L’application doit aider à préparer une décision et un courrier. La présence de citations ne constitue pas, à elle seule, une validation juridique. Les projets destinés à être signés restent relus par la personne compétente, avec les faits et pièces du dossier.

## Point de départ vérifié

| Sujet | Présent ou constaté | Ce qui reste à vérifier ou à réaliser |
|---|---|---|
| Machine locale | GPU NVIDIA RTX 2000 Ada, 16 Go de mémoire GPU ; 32 Go de RAM ; processeur Intel Core i5-14500. | Choix du modèle et de la taille de contexte à partir des mesures locales, puis d’essais sur des cas métier. Ne pas promettre cinq générations simultanées. |
| Architecture | API, comptes, conversations, ingestion, recherche, modèle et génération Word sont séparés en modules. | Conserver ce socle ; reprendre les parties documentaires et juridiques qui limitent la qualité. |
| Recherche | Recherche par mots et vecteurs, puis reclassement des passages. Le fournisseur actuellement configuré est `hash`, prévu pour les essais. BGE-M3 et un modèle de reclassement sont disponibles dans le code et utilisent le CPU. | Installer et valider les modèles réels de recherche, puis reconstruire un index cohérent. |
| Sources officielles | Connecteurs Légifrance, Judilibre et archives de la justice administrative. Synchronisation de cinq codes prioritaires et de décisions ciblées. | Valider les accès réels, la couverture utile au service, la pagination et le suivi des erreurs. |
| PISTE | L’application montrée par l’utilisateur est activée, validée, en production, avec les souscriptions Légifrance et Judilibre. Le fichier local `data/secrets/piste.dpapi` existe. | Le contenu utilisable et la validité des credentials n’ont pas été confirmés par un appel authentifié. Le fichier DPAPI doit être chargé par le compte Windows approprié ; il ne peut pas être repris tel quel par un conteneur Linux. |
| Planification | La justice administrative dispose d’une tâche automatique. Les mises à jour Légifrance/Judilibre et le rattrapage historique sont déclenchés par l’administrateur. | Programmer les autres sources et rendre leur état visible. Le rattrapage depuis 2007 reste ciblé et plafonné, avec des budgets distincts selon les fonds. |
| Réponses | Le code demande des précisions, fournit des passages au modèle et contrôle les identifiants de citations. | La recherche se fait aujourd’hui dans le corpus déjà importé. Le contrôle des citations ne vérifie pas que le raisonnement est démontré par les extraits. |
| Canevas | Import de DOCX et remplissage de marqueurs, contrôles de contenu ou signets ; canevas de courrier avocat présent. | L’export depuis le chat utilise actuellement une réponse entière et certains champs fixes. Construire le remplissage contrôlé de plusieurs canevas métier. |
| Tests | Trois tests frontend passent. L’image Docker de test embarquant les sources obtient 63 tests backend réussis et un test ignoré en 8,47 secondes, sans montage de code ni ajout de `PYTHONPATH`. Les tests de l’interface Ollama sont inclus. | Le test ignoré concerne Word COM sur Windows. Les essais avec modèle simulé ne prouvent pas la qualité juridique. Compléter par des évaluations sur des cas métier et une inspection des fichiers réellement produits. |
| Docker | Docker Desktop utilise un moteur Linux actif. L’image `runtime-core` est construite ; l’application recréée répond localement sur `http://127.0.0.1:8010`, avec disponibilité confirmée et modèle local. Le conteneur utilise un corpus Linux neuf. | La reprise du corpus, des canevas et des clés Windows demande une migration distincte, sur copie. Les accès PISTE sont non configurés dans cette instance Linux. |
| GPU dans Docker | La RTX 2000 Ada est détectée avec 16 380 Mio. Ollama charge `qwen3.5:9b` à 100 % sur le GPU avec un contexte configuré de 32 768. Une génération réelle produit la phrase de test attendue. | L’essai court à froid dure 74,1 secondes, dont environ 54 secondes de chargement. Ce résultat ne mesure pas encore les délais sur un dossier juridique ni cinq utilisateurs. |
| PDF sous Linux | LibreOffice convertit un DOCX fictif en PDF d’une page et de 14 542 octets ; le texte est contrôlé avec PyMuPDF. | La conversion technique est vérifiée. Le rendu visuel des canevas institutionnels et sa fidélité à Word restent à inspecter. |
| GitHub | Le dépôt privé existant [SnowSnowChowChow/assistant-juridique-local](https://github.com/SnowSnowChowChow/assistant-juridique-local) est confirmé. La branche `codex/docker-clean-foundation` est publiée et la [demande de fusion nº 1](https://github.com/SnowSnowChowChow/assistant-juridique-local/pull/1) est créée. | Contrôler le contenu avant chaque push ; les données, mots de passe, clés et pièces restent hors du dépôt. |
| Accès distant | La box présente une IPv4 publique et une fonction de redirection de ports. | Les connexions entrantes, le HTTPS public et les IP professionnelles autorisées ne sont pas validés. La publication Internet constitue un lot ultérieur. |

Ces constats reposent notamment sur les modules [services](../backend/app/services.py), [recherche](../backend/app/rag/retrieval.py), [synchronisation](../backend/app/legal_sources/sync.py), [agent](../backend/app/orchestration/agent.py), [citations](../backend/app/orchestration/citations.py) et [génération Word](../backend/app/jobs/runner.py).

Le nettoyage a porté sur douze cibles de caches ou fichiers temporaires. Une sauvegarde se trouve dans `data/backups/20261002-163618`. Le corpus Windows et les fichiers DPAPI ont été préservés. Le démarrage Docker ne constitue pas encore une migration de ces données ni une publication Internet. Les contrôles réalisés et leurs limites figurent dans [VERIFICATION.md](VERIFICATION.md).

## Ordre de réalisation

### Lot 0 — Préserver et rendre le démarrage reproductible

**But :** disposer d’une base de travail sauvegardée et d’un conteneur de développement qui ne risque pas d’altérer les données actuelles.

**État : fondation technique réalisée ; migration et recette métier à poursuivre.** Sauvegarde, nettoyage ciblé, moteur Docker Linux, construction `runtime-core`, démarrage local, génération réelle sur GPU, conversion PDF technique, dépôt privé et demande de fusion sont réalisés. La migration des données Windows et le contrôle visuel des canevas restent à traiter. Les contrôles effectués ne valent pas encore validation du lot juridique ou de l’usage à cinq utilisateurs.

Actions :

- Sauvegarder l’état du projet avant le nettoyage ; préserver les modifications non enregistrées, les canevas et les données utiles.
- Retirer du suivi Git les caches, environnements locaux, téléchargements et fichiers générés. Ne pas confondre retrait du suivi et suppression des données locales.
- Préparer les services Docker et un jeu de données de développement distinct. Publier l’application uniquement sur l’interface locale pendant les premiers essais.
- Vérifier le fonctionnement de Docker avec WSL2 et du GPU NVIDIA. Identifier clairement le service qui utilise le GPU et garder une seule génération active.
- Documenter la configuration dans un exemple sans secrets. Conserver les secrets hors des images Docker et du dépôt GitHub.
- Préparer une procédure de migration sur copie : les fichiers chiffrés dépendent d’une clé Windows DPAPI et leurs chemins enregistrés sont actuellement des chemins absolus Windows. Un simple montage du dossier `data` ne constitue pas une migration.
- Choisir explicitement le chemin d’export PDF : Word sur l’hôte Windows, ou convertisseur compatible Linux après vérification du rendu. Le DOCX peut être livré indépendamment du PDF.
- Créer ou confirmer le dépôt GitHub privé, contrôler son contenu avant le premier push, puis utiliser des branches et des demandes de fusion pour les changements suivants.

**Critères d’acceptation :** démarrage documenté depuis le code versionné ; contrôle du GPU dans l’architecture choisie ; redémarrage sans perte du jeu de développement ; aucune donnée existante écrasée ; aucun secret ni document utilisateur dans le dépôt ; disponibilité du DOCX et état explicite de l’export PDF. La validation Docker est consignée comme réalisée ou restant à faire, sans la déduire de la seule présence des fichiers de configuration.

### Lot 1 — Mettre la recherche réelle en service

**But :** retrouver des passages utiles même lorsque la question n’emploie pas les mots exacts du texte.

Actions :

- Activer BGE-M3 et le reclassement réel sur CPU, ou une alternative évaluée avec la même méthode.
- Enregistrer pour chaque index le modèle, sa version, sa dimension, la méthode de découpage et la date de construction.
- Refuser une recherche lorsque le modèle de requête ne correspond pas à celui de l’index.
- Construire un nouvel index séparé à partir du corpus conservé. Ne pas mélanger les vecteurs `hash` et ceux du modèle réel.
- Prévoir une réindexation qui recalcule aussi les documents inchangés. Le bouton de synchronisation actuel ne remplit pas cette fonction.
- Contrôler le nombre de documents et de passages avant de basculer sur le nouvel index ; conserver le précédent pour pouvoir revenir en arrière.
- Constituer un premier jeu de questions représentatives, avec les textes attendus : congés, CITIS, temps de travail, protection fonctionnelle, discipline et exécution d’un jugement.

**Critères d’acceptation :** corpus complet pour le périmètre choisi ; aucun vecteur d’un autre modèle dans l’index ; reconstitution et retour arrière documentés ; passages attendus retrouvés sur le jeu de référence ; écarts de pertinence enregistrés et expliqués.

### Lot 2 — Identifier correctement les textes et les dates applicables

**But :** distinguer le texte consulté aujourd’hui de celui qui était applicable à la date des faits.

Actions :

- Conserver les identifiants officiels, les références d’articles, les dates de décision, les juridictions et les liens de consultation.
- Séparer date de téléchargement, date de publication et période d’application d’un article. Ne pas présenter la date de téléchargement comme la date d’entrée en vigueur.
- Exploiter les versions disponibles des textes et conserver les modifications utiles à la recherche historique.
- Traiter explicitement les références dont la date ou la version n’a pas été confirmée.
- Vérifier que chaque réponse permet d’ouvrir la bonne source et la bonne version. Pour une décision administrative, différencier le lien vers l’archive téléchargée d’un lien vers la décision consultable.

**Critères d’acceptation :** un exemple de règle modifiée produit des sources différentes avant et après la modification ; une date inconnue reste indiquée comme inconnue ; aucun historique n’est déduit du seul instantané courant ; les références affichées renvoient au document attendu.

### Lot 3 — Programmer les sources et montrer leur couverture

**But :** maintenir le corpus sans clic quotidien et savoir exactement ce qui a été mis à jour.

Actions :

- Confirmer séparément l’accès authentifié à Légifrance et à Judilibre, avec credentials conservés côté serveur. Vérifier les droits et limites de consommation de l’application PISTE.
- Définir les sources et familles de textes utiles au service : codes, décrets, arrêtés, jurisprudences et documents officiels complémentaires lorsqu’une source exploitable est identifiée.
- Programmer les synchronisations avec une fréquence adaptée aux sources et aux quotas, sans lancer plusieurs imports concurrents du même corpus.
- Gérer pagination, doublons, interruptions, reprise et limites de débit. Prévoir un traitement des réponses `429` plutôt que répéter immédiatement les appels.
- Garder le rattrapage historique distinct des mises à jour ordinaires.
- Afficher pour chaque source la période couverte, les filtres, les plafonds, la dernière réussite complète, les erreurs et le prochain passage prévu. Une mise à jour partielle ne doit pas afficher « tout est à jour ».

**Critères d’acceptation :** une mise à jour programmée s’exécute sans utilisateur connecté ; un second import identique ne crée pas de doublons ; une panne d’API ne rend pas l’application indisponible ; les limites du corpus et les échecs sont visibles ; les journaux ne contiennent pas les secrets.

### Lot 4 — Ajouter la recherche de jurisprudence à la demande

**But :** compléter le corpus lorsqu’une question exige une jurisprudence plus précise que les thèmes de veille.

Actions :

- Construire des requêtes à partir de la question juridique, de la juridiction et de la période utiles, sans transmettre les pièces internes ou les identités du dossier aux API publiques.
- Interroger les connecteurs officiels lorsque le corpus est insuffisant ; récupérer les décisions et leurs références, pas seulement un extrait de résultat de recherche.
- Distinguer les résultats administratifs et judiciaires et expliquer pourquoi ils sont pertinents pour le cas.
- Conserver les décisions pertinentes, leur provenance et la date de recherche pour éviter de répéter les mêmes appels.
- Signaler la source recherchée, ses limites et son éventuelle indisponibilité. « Aucune décision retrouvée » ne signifie pas « aucune jurisprudence n’existe ».

**Critères d’acceptation :** un cas nécessitant une décision absente du corpus déclenche une recherche traçable ; les appels restent dans les quotas ; une recherche sans résultat expose sa limite ; aucune donnée nominative du jeu d’essai ne sort dans la requête.

### Lot 5 — Produire une analyse liée aux preuves

**But :** rendre les conclusions vérifiables et distinguer faits établis, conditions et points manquants.

Actions :

- Séparer recherche, sélection des preuves et rédaction. Relier les affirmations importantes à un extrait et à une référence identifiés.
- Contrôler le soutien fourni par les extraits, au-delà de la présence d’un identifiant `[S1]`. Ce contrôle réduit les erreurs ; il ne vaut pas certification juridique.
- Demander les précisions indispensables avant de conclure sur une situation individuelle.
- Différencier règle générale, interprétation, application conditionnelle et conseil de préparation. Mettre en évidence les conditions qui changeraient la conclusion.
- Évaluer les réponses sur des cas relus par le service : bon texte, version applicable, portée de la jurisprudence, justification de l’analyse, faits manquants et absence de référence inventée.

**Critères d’acceptation :** les réponses attendues sur le jeu métier sont comparées aux réponses réelles ; une preuve insuffisante donne une limite explicite ; une citation présente mais hors sujet est détectée dans les cas d’évaluation ; les corrections et désaccords restent enregistrés.

### Lot 6 — Remplir précisément les canevas de courriers

**But :** obtenir un projet DOCX utilisable, avec les bons champs et une présentation conservée.

Actions :

- Choisir d’abord un petit nombre de canevas réels et définir leurs champs : objet, destinataire, références, faits, motifs, demande, formule et signataire selon le document.
- Définir les champs obligatoires, les valeurs connues, les zones rédigées et les zones protégées. Ne pas fixer automatiquement le signataire ou une qualité qui n’a pas été fournie.
- Produire des champs structurés à partir de l’analyse, puis remplir le modèle Word. Ne pas coller systématiquement l’ensemble de la réponse du chat dans le corps d’un courrier.
- Présenter le projet comme un brouillon à relire ; signaler les champs manquants avant l’export.
- Ouvrir et vérifier les DOCX produits : logos, en-têtes, pieds de page, dates, accents, tableaux et pagination. Vérifier séparément le PDF si un convertisseur est retenu.

**Critères d’acceptation :** canevas sélectionné explicitement ; champs nécessaires présents ou signalés ; identités et références fidèles ; aucune zone protégée modifiée ; fichier éditable ; rendu Word/PDF inspecté sur les exemples retenus.

### Lot 7 — Valider l’usage à cinq utilisateurs

**But :** partager le GPU sans mélanger les dossiers ni saturer la machine.

Actions :

- Conserver les comptes personnels et les droits administrateur distincts.
- Utiliser une file d’attente pour les générations, avec position ou état compréhensible et possibilité d’annulation.
- Éviter qu’une longue synchronisation manuelle bloque toutes les questions. Limiter la concurrence des travaux lourds tout en gardant l’interface disponible.
- Mesurer le temps de recherche, de préparation du contexte, de génération et d’attente sur des questions représentatives. Ajuster modèle, contexte et longueur de réponse à partir de ces mesures.
- Tester cinq sessions réelles : conversations, pièces, téléchargements, jobs et documents générés restent propres à leurs utilisateurs.
- Vérifier le comportement après redémarrage ou interruption : pas de double exécution, pas de réponse rattachée au mauvais dossier.

**Critères d’acceptation :** cinq sessions acceptées ; une seule génération active conformément au choix initial ; autres demandes en attente visible ; absence d’accès aux données d’un autre utilisateur ; annulation et redémarrage testés ; délais mesurés sans être assimilés à une garantie.

### Lot 8 — Préparer l’accès Internet après validation locale

**But :** fournir un accès navigateur limité aux utilisateurs autorisés, sans exposer directement les composants internes.

Actions :

- Confirmer les IP publiques de sortie du réseau professionnel, leur stabilité et l’accès possible depuis les postes.
- Tester la possibilité de recevoir des connexions sur la box et stabiliser l’adresse locale du PC.
- Préparer une entrée HTTPS avec certificat reconnu pour l’IP publique si l’accès sans domaine est maintenu ; automatiser son renouvellement et sa validation sans ouvrir le RAG à tous.
- Filtrer les sources autorisées avant l’application, y compris les chemins IPv6 éventuels. Vérifier les règles Docker et le pare-feu plutôt que supposer qu’un seul réglage suffit.
- Publier uniquement l’entrée HTTPS. Garder moteur d’IA, base, stockage et interface d’administration de la box à l’intérieur du périmètre prévu.
- Tester le refus depuis un réseau non autorisé, puis la connexion d’un compte RAG autorisé. Prévoir la révocation des comptes et le traitement des erreurs répétées.

**Critères d’acceptation :** navigateur sans avertissement de certificat ; renouvellement vérifié ; réseau non autorisé refusé avant le RAG ; droits des comptes contrôlés ; composants internes non joignables directement ; comportement IPv4/IPv6 vérifié. La DMZ ne sert pas à publier l’application.

## Première version utilisable

La première version réaliste utilise un périmètre documentaire annoncé, une recherche réelle sur un index cohérent, des références contrôlables et un petit ensemble de cas métier évalués. Elle inclut un ou deux canevas relus, des comptes personnels et une file d’attente. Elle fonctionne d’abord en local ; les sources dont l’automatisation n’est pas encore validée gardent un déclenchement explicite et un état visible.

Cette version peut ensuite être enrichie par la recherche de jurisprudence à la demande, d’autres sources et d’autres canevas. Elle ne doit pas être présentée comme exhaustive ni comme un système qui valide seul les décisions administratives.

## Méthode de suivi

Chaque lot donne lieu à une branche, un changement relisible et une validation adaptée. Les demandes de fusion indiquent le problème corrigé, le comportement obtenu, les vérifications réalisées et les limites restantes. Les changements de données ou d’index disposent d’une sauvegarde et d’un retour arrière avant leur activation.

Les statuts à utiliser sont : **à faire**, **en cours**, **à vérifier** et **validé**. Aucun délai n’est fixé avant les premiers essais. Le prochain travail prioritaire après la préparation Docker/Git est le **lot 1 : recherche réelle, index versionné et réindexation contrôlée**.
