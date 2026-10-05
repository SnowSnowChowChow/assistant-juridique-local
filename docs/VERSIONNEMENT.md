# Conserver les versions et intégrer les changements

Le dépôt `SnowSnowChowChow/assistant-juridique-local` est privé. Il conserve le
code et la documentation technique. Les clés PISTE, documents métier, comptes,
conversations, bases, modèles et sauvegardes locales restent hors du dépôt.

La reprise Docker est publiée dans la [demande de fusion nº 1](https://github.com/SnowSnowChowChow/assistant-juridique-local/pull/1),
sur la branche `codex/docker-clean-foundation`. Le commit `2f7880c` conserve les
évolutions existantes et ajoute cette fondation ; `main` conserve la version
précédente jusqu'à la fusion.

La première version de cette fondation est repérée par le tag
`v0.1.0-docker-dev`. Ce nom indique une version de développement, avec les
limites décrites dans `VERIFICATION.md`.

La tranche suivante est préparée dans la [demande de fusion nº 2](https://github.com/SnowSnowChowChow/assistant-juridique-local/pull/2),
avec la fondation comme base. Elle porte la reprise du corpus, la recherche
BGE-M3 et le mode documentaire. **Aucune de ces demandes n'est fusionnée dans
le cadre de cette livraison.** La construction, la recette documentaire et la
bascule du nouveau profil local sur 8010 sont vérifiées. Les analyses rédigées
et les courriers automatiques sont reportés à une tranche suivante, conformément
au choix de livraison documentaire.

## Une branche par lot du plan

Chaque lot de `PLAN_ACTION.md` se réalise sur une branche `codex/...`. Une pull
request décrit le résultat et les vérifications. Les tests GitHub Actions
contrôlent le frontend, le backend et la construction de l'image Docker depuis
le seul contenu du dépôt, sans corpus, GPU ni accès PISTE.

La validation technique ne démontre pas la qualité juridique. Les cas métiers,
la recherche réelle et les canevas font l'objet de validations distinctes dans
le plan. Les demandes de fusion passent par la pull request ; la branche `main`
représente la version intégrée. Aucun déploiement Internet n'est déclenché par
les tests.

## Repérer une version utilisable

Le repère de cette livraison est **`v0.2.0-rag-dev`**. Cette version de
développement ne doit pas être présentée comme juridiquement validée : les
deux recettes 9B et les deux réponses comparées avec le 27B en analyse libre
ont révélé des erreurs matérielles. Le profil Docker livre désormais le rendu
documentaire de passages complets, vérifié sur six thèmes ; cela ne
valide pas leur pertinence ni leur applicabilité à un dossier.

Les dépendances Python sont verrouillées par `backend/uv.lock`, celles du
frontend par `frontend/package-lock.json`. Ne pas supprimer ces fichiers lors
du nettoyage. Les migrations SQLite restent versionnées avec le code.

## Sauvegarder les données séparément

```powershell
.\scripts\backup-project.ps1
.\scripts\clean-workspace.ps1 -WhatIf
```

La sauvegarde locale utilise l'API de sauvegarde SQLite pour prendre en compte
les transactions du journal WAL. Elle conserve les fichiers de travail,
l'historique Git, les pièces, canevas et clés. Elle contient des secrets : elle
reste dans `data/backups/`, exclu du dépôt et des images Docker. Node.js 22.16 ou
plus récent est nécessaire pour cette sauvegarde.

L'index et les modèles restent en place et ne sont pas dupliqués. La restauration
Windows conserve les clés DPAPI sous le même compte Windows. La migration
sélective Docker et la reconstruction de 18 988 passages sont réalisées sur un
volume distinct ; voir `MISE_EN_SERVICE_DOCKER.md` pour la procédure et le
retour arrière.

La sauvegarde protégée de ce volume, application arrêtée, est
`data/backups/docker-20261005-143349/volume.tar.gz` : **103198539 octets**, avec
l'empreinte SHA-256
`d12896d0fc3b41f46a2bfc96bb7aacdd41c7a5740a29b9cbc4d8e7b4db4af46a`.
Elle inclut la base, l'index, les pièces et la clé Linux ; les identifiants PISTE
hôte et les modèles restent séparés. Cette archive contient des secrets et ne
doit jamais être ajoutée à la pull request ou au dépôt.

Le script de nettoyage cible uniquement les caches et anciens répertoires de
tests identifiés. Il ignore les liens et les dossiers inaccessibles ; il ne
modifie pas les droits Windows. La base, les clés, les documents et les modèles
ne sont pas supprimés.

## Git sur ce poste

Un Git portable complet a été installé dans `tools/git/`, hors du dépôt, pour
permettre les échanges HTTPS. Dans PowerShell, les commandes peuvent être
lancées avec `& .\tools\git\cmd\git.exe ...` si le Git du PATH ne comporte pas
le module HTTPS. Ce dossier est facultatif et ne fait pas partie du conteneur.
