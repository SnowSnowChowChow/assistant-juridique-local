# Plan d’action — RAG juridique du service

État actualisé : 5 octobre 2026. Ce document distingue les fonctions présentes,
les contrôles effectivement réussis et les évolutions à réaliser. Un lot n'est
terminé que lorsque ses critères d'acceptation sont vérifiés.

## Point de reprise du 5 octobre

La tranche « corpus Docker » a conservé **319 documents, 320 versions et un
canevas à quatre champs**, sans reprendre les comptes ou conversations. La
reconstruction BGE-M3 CPU est terminée : **18 988 passages**, avec comparaison
exacte des **13 104 318 caractères** conservés. Les deux accès authentifiés
PISTE ont réussi. La programmation séquentielle des trois sources et leurs
états administrateur sont activés. Le premier passage Légifrance a réellement
démarré ; sa collecte n'est pas encore déclarée terminée. L'ancien volume, les données Windows et le
code antérieur restent conservés. Les résultats vérifiés figurent
dans [VERIFICATION.md](VERIFICATION.md) ; le guide
[MISE_EN_SERVICE_DOCKER.md](MISE_EN_SERVICE_DOCKER.md) donne les commandes.

Deux recettes de six questions RH ont révélé des erreurs matérielles dans
l'analyse libre. **Cet usage reste bloqué pour une validation juridique.** La
version Docker livrée utilise `ANSWER_MODE=documentary` : requête courte
et choix d'identifiants par le modèle, passages complets rendus par le serveur,
clarifications fixes et aucun texte juridique libre du modèle. La construction,
la recette documentaire et la bascule sur **http://127.0.0.1:8010** sont vérifiées.
Les six essais avec le 27B restituent exactement les sources : quatre thèmes
fournissent des passages utiles, deux produisent une abstention explicite.
Le courrier automatique depuis le chat est inhibé ; le canevas manuel
de Documents reste disponible.

Les lots décrivent les objectifs du produit, pas une demande d'exécuter toutes
les évolutions immédiatement. Restent distincts de cette tranche : publication
Internet, enrichissement au-delà des fonds ciblés, recherche de jurisprudence
à la demande, nouveaux canevas métier et recette avec cinq utilisateurs.

## Objectif

Fournir progressivement à cinq utilisateurs au maximum un assistant qui
retrouve des textes officiels et des jurisprudences, puis aide à préparer une
analyse et des courriers dans les canevas du service après les validations
nécessaires. La première étape actuelle est documentaire : elle expose les
passages et leurs références, sans conclure automatiquement sur un dossier.

Le modèle local n'a pas besoin de charger toute la base dans la mémoire du GPU.
La fiabilité dépend du corpus, des dates et de la qualité de la recherche. En
mode documentaire, les textes affichés viennent du stockage serveur ; le choix
du modèle peut rester incomplet ou hors sujet. `ANSWER_MODE=analysis` conserve
l'analyse libre expérimentale, défaut de l'installation Windows existante.

L’application doit aider à préparer une décision et un courrier. La présence de citations ne constitue pas, à elle seule, une validation juridique. Les projets destinés à être signés restent relus par la personne compétente, avec les faits et pièces du dossier.

## Point de départ vérifié

| Sujet | Présent ou constaté | Ce qui reste à vérifier ou à réaliser |
|---|---|---|
| Machine locale | GPU NVIDIA RTX 2000 Ada, 16 Go de mémoire GPU ; 32 Go de RAM ; processeur Intel Core i5-14500. | Choix du modèle et de la taille de contexte à partir des mesures locales, puis d’essais sur des cas métier. Ne pas promettre cinq générations simultanées. |
| Architecture | API, comptes, conversations, ingestion, recherche, modèle et génération Word sont séparés en modules. | Conserver ce socle ; reprendre les parties documentaires et juridiques qui limitent la qualité. |
| Recherche | BGE-M3 et reranker sur CPU, révisions épinglées et profil d'index explicite. Reconstruction réelle terminée : 18 988 passages. Comparaison intégrale : 13 104 318 caractères exacts. | Vérifier le rappel et la pertinence sur les cas métier ; une copie fidèle du corpus ne prouve pas que les bonnes sources sont retrouvées. |
| Sources officielles | Connecteurs Légifrance, Judilibre et archives de la justice administrative. Corpus repris : 319 documents, 320 versions, dont cinq codes prioritaires et des décisions ciblées. | Compléter les textes utiles : dispositions CJA autour de L. 911 absentes, décrets et règles de report des congés incomplets. Ne pas annoncer une couverture exhaustive. |
| PISTE | Application validée en production et souscrite aux deux API. Les appels authentifiés Légifrance et Judilibre ont réussi. Export Docker protégé ; fichier DPAPI Windows original préservé. | Suivre quotas, droits et échecs dans la durée. Une vérification d'accès ne prouve pas la couverture complète du corpus. |
| Planification | Programmation séquentielle des trois sources toutes les 24 heures activée. Premier passage Légifrance observé en cours au démarrage. | Constater les résultats et erreurs des collectes, sans annoncer leur achèvement. Le rattrapage historique depuis 2007 reste manuel, ciblé et plafonné. |
| Réponses | Deux recettes 9B et deux réponses comparées avec le 27B en analyse libre ont révélé des erreurs matérielles. Mode documentaire vérifié sur six thèmes : sources exactes côté serveur, quatre sélections utiles et deux abstentions. | Améliorer le rappel et la couverture. Le mode libre `analysis` reste expérimental et non validé juridiquement ; le choix d'une source ne prouve pas son applicabilité. |
| Canevas | Un canevas DOCX repris, avec quatre champs et remplissage manuel dans Documents. Le courrier automatique depuis le chat est inhibé en mode documentaire. | Date originale fixe du 28/02/2025 ; corps long susceptible de créer une page blanche. Corriger ou contrôler avant transmission, puis construire les champs métier supplémentaires. |
| Tests | Image finale : 201 tests backend réussis, un ignoré ; trois tests frontend et compilation réussis. Corpus, GPU, API, six recherches réelles et export PDF contrôlés séparément. | Revue visuelle complète du navigateur et essai à cinq utilisateurs à mener. Les tests structurels et identifiants de citation ne valident pas une analyse juridique. |
| Docker | Image finale construite, nouveau volume vérifié et service basculé sur 8010. Index prêt, zéro ancien compte ou conversation, canevas présent et sauvegarde protégée. | Créer le nouvel administrateur sur l'écran initial. La validation de l'interface couvre HTTP et compilation ; pas de revue visuelle complète du navigateur. |
| GPU dans Docker | Le modèle installé `hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S` est chargé à 100 % sur la RTX 2000 Ada : environ 14 250 sur 16 380 Mio, contexte 32 768. Il prépare la requête courte et choisit les passages ; BGE-M3 et reranker restent sur CPU. Le 9B demeure configuré pour le mode Flash expérimental. | Six recherches documentaires réelles : environ 32 à 63 secondes, une seule génération active. Charge de cinq utilisateurs non mesurée ; analyses libres non qualifiées. |
| PDF sous Linux | LibreOffice convertit les DOCX ; contrôle technique et revue de canevas réalisés sur des exemples. | La fidélité à Word dépend du canevas et du contenu. La date originale et la page blanche sur corps long restent des limites à traiter. |
| GitHub | Dépôt privé [SnowSnowChowChow/assistant-juridique-local](https://github.com/SnowSnowChowChow/assistant-juridique-local). [PR nº 1](https://github.com/SnowSnowChowChow/assistant-juridique-local/pull/1) pour la fondation et [PR nº 2](https://github.com/SnowSnowChowChow/assistant-juridique-local/pull/2) basée sur cette fondation. Version de développement `v0.2.0-rag-dev`. | Aucune fusion. Données, clés et pièces restent hors du dépôt. |
| Accès distant | La box présente une IPv4 publique et une fonction de redirection de ports. | Les connexions entrantes, le HTTPS public et les IP professionnelles autorisées ne sont pas validés. La publication Internet constitue un lot ultérieur. |

Ces constats reposent notamment sur les modules [services](../backend/app/services.py), [recherche](../backend/app/rag/retrieval.py), [synchronisation](../backend/app/legal_sources/sync.py), [agent](../backend/app/orchestration/agent.py), [citations](../backend/app/orchestration/citations.py) et [génération Word](../backend/app/jobs/runner.py).

Le nettoyage initial a porté sur douze cibles ; sa sauvegarde reste dans
`data/backups/20261002-163618`. Le corpus Windows et les fichiers DPAPI sont
préservés. La copie Docker est sauvegardée dans
`data/backups/docker-20261005-143349/volume.tar.gz` : **103198539 octets**, SHA-256
`d12896d0fc3b41f46a2bfc96bb7aacdd41c7a5740a29b9cbc4d8e7b4db4af46a`.
Cette archive protégée contient aussi la clé Linux. Aucune publication Internet
n'est réalisée. Les contrôles et leurs limites figurent dans
[VERIFICATION.md](VERIFICATION.md).

## Ordre de réalisation

### Lot 0 — Préserver et rendre le démarrage reproductible

**But :** disposer d’une base de travail sauvegardée et d’un conteneur de développement qui ne risque pas d’altérer les données actuelles.

**État : fondation, migration sélective et mise en service documentaire réalisées.**
Sauvegardes, nettoyage ciblé, moteur Linux, GPU, export PDF, corpus et canevas
repris sont contrôlés. La construction, la recette documentaire sur six thèmes
et la bascule sur 8010 sont vérifiées. Les
limites du canevas et l'usage à cinq utilisateurs restent à traiter.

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

**État : index réel reconstruit et conservation vérifiée ; pertinence à
compléter.** Le corpus stocké est intégralement repris, sans que cela le rende
exhaustif pour les six thèmes. Les recettes ont montré des sources absentes ou
hors sujet ; poursuivre l'évaluation du rappel avant les conclusions métier.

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

**État : accès PISTE vérifiés, programmation activée et premier passage réel
Légifrance démarré.** La première collecte reste en cours au contrôle de
mise en service ; les états de chaque source indiquent ses résultats et erreurs.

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

**État : analyse libre non validée.** Deux recettes ont trouvé des erreurs
matérielles. La reprise minimale est le mode documentaire sans conclusion
générée : préserver les conditions dans les passages complets, leurs dates et
les réserves. Réouvrir ce lot d'analyse seulement avec une couverture utile et
des évaluations démontrant le soutien des affirmations.

Actions :

- Séparer recherche, sélection des preuves et rédaction. Relier les affirmations importantes à un extrait et à une référence identifiés.
- Contrôler le soutien fourni par les extraits, au-delà de la présence d’un identifiant `[S1]`. Ce contrôle réduit les erreurs ; il ne vaut pas certification juridique.
- Demander les précisions indispensables avant de conclure sur une situation individuelle.
- Différencier règle générale, interprétation, application conditionnelle et conseil de préparation. Mettre en évidence les conditions qui changeraient la conclusion.
- Évaluer les réponses sur des cas relus par le service : bon texte, version applicable, portée de la jurisprudence, justification de l’analyse, faits manquants et absence de référence inventée.

**Critères d’acceptation :** les réponses attendues sur le jeu métier sont comparées aux réponses réelles ; une preuve insuffisante donne une limite explicite ; une citation présente mais hors sujet est détectée dans les cas d’évaluation ; les corrections et désaccords restent enregistrés.

### Lot 6 — Remplir précisément les canevas de courriers

**But :** obtenir un projet DOCX utilisable, avec les bons champs et une présentation conservée.

**État : canevas manuel à quatre champs disponible.** Le chat documentaire ne
rédige pas de courrier automatique. La date du 28/02/2025 et la page blanche
possible sur un corps long restent à traiter avant un usage de transmission.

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

La première version réaliste est **documentaire et locale** : périmètre annoncé,
recherche BGE sur index cohérent, passages complets avec références, dates et
réserves. Le modèle ne fournit ni analyse libre ni courrier juridique
automatique. Un canevas peut être rempli manuellement avec des champs connus,
après contrôle de sa date et de sa pagination. Les comptes personnels et la
file sont disponibles ; l'essai à cinq utilisateurs reste à mener. Les sources
dont l'automatisation n'est pas validée gardent un déclenchement explicite et
un état visible.

Cette version peut ensuite être enrichie par la recherche de jurisprudence à la demande, d’autres sources et d’autres canevas. Elle ne doit pas être présentée comme exhaustive ni comme un système qui valide seul les décisions administratives.

## Méthode de suivi

Chaque lot donne lieu à une branche, un changement relisible et une validation adaptée. Les demandes de fusion indiquent le problème corrigé, le comportement obtenu, les vérifications réalisées et les limites restantes. Les changements de données ou d’index disposent d’une sauvegarde et d’un retour arrière avant leur activation.

Les statuts sont : **à faire**, **en cours**, **à vérifier** et **validé**. Aucun
délai n'est fixé sans mesure. La livraison documentaire locale est en service,
avec sauvegarde et retour arrière conservés. Les prochaines priorités sont
les lacunes du corpus, les dates
et le rappel de recherche, les limites du canevas, puis la mesure à cinq
utilisateurs. La recherche réelle et l'index versionné sont déjà en place ;
l'analyse libre et l'accès Internet ne sont pas implicitement validés.
