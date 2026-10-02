# Sécurité et exploitation

- Ne jamais placer de secrets, documents ou modèles dans Git.
- Configurer PISTE avec `scripts/set-piste-secret.ps1`. Le secret est chiffré par DPAPI pour le
  compte Windows courant.
- Exécuter l'application sous un compte de service dédié et protéger `data/` par ACL NTFS et
  BitLocker. Les fichiers bruts sont chiffrés en AES-256-GCM ; l'index doit rester sur un volume
  chiffré pour permettre la recherche.
- Les cookies de production sont `Secure`, `HttpOnly` pour la session et protégés par un jeton
  CSRF distinct. Les sessions sont stockées côté serveur et révocables.
- Seuls les hôtes PISTE officiels et le portail open data officiel de la justice administrative sont
  autorisés par les connecteurs. Les requêtes de jurisprudence sont dépersonnalisées avant de quitter
  la machine.
- Les formats exécutables, fichiers polyglottes et documents Office avec macros sont refusés.
  Chaque import est en plus analysé par Microsoft Defender avant extraction et chiffrement. La
  désactivation de cet adaptateur est réservée aux tests automatisés explicitement isolés.
- L'automatisation Office non interactive n'est pas prise en charge par Microsoft. Le worker Word
  doit rester isolé, sérialisé et surveillé dans une session dédiée.
