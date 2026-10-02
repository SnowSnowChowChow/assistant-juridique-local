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

Créer un tag après une validation correspondant à l'usage annoncé, par exemple
`v0.2.0-dev` pour une étape de développement. Une version de développement ne
doit pas être présentée comme une version juridiquement validée.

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
Windows conserve les clés DPAPI sous le même compte Windows. Pour Docker, voir
la procédure de migration prévue dans `PLAN_ACTION.md` et `DOCKER.md`.

Le script de nettoyage cible uniquement les caches et anciens répertoires de
tests identifiés. Il ignore les liens et les dossiers inaccessibles ; il ne
modifie pas les droits Windows. La base, les clés, les documents et les modèles
ne sont pas supprimés.

## Git sur ce poste

Un Git portable complet a été installé dans `tools/git/`, hors du dépôt, pour
permettre les échanges HTTPS. Dans PowerShell, les commandes peuvent être
lancées avec `& .\tools\git\cmd\git.exe ...` si le Git du PATH ne comporte pas
le module HTTPS. Ce dossier est facultatif et ne fait pas partie du conteneur.
