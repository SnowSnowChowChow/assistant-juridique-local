# Architecture

Le navigateur communique uniquement avec Caddy en HTTPS. Caddy transmet au backend FastAPI lié à
`127.0.0.1`. FastAPI contrôle l'identité et l'autorisation avant tout accès à SQLite, Qdrant, aux
fichiers chiffrés, au worker Word ou à `llama-server`.

Le cœur ne dépend d'aucun framework d'agents. Les interfaces de `app/providers/interfaces.py`
isolent le LLM, les embeddings, le reranker, la base vectorielle, les extracteurs et le moteur de
canevas. Le passage futur à PostgreSQL/Qdrant serveur ne doit donc modifier ni les routes ni
l'orchestrateur.

## Flux d'une question

1. La route vérifie la session, le CSRF, le propriétaire de la conversation et des pièces.
2. Une tâche persistante est créée. Un seul runner traite les générations GPU à la fois.
3. La recherche FTS5 et Qdrant ramène deux ensembles de 50 résultats.
4. RRF conserve 30 candidats ; le reranker en sélectionne 10, au plus 15.
5. Le LLM reçoit seulement la question, les pièces autorisées et ces passages numérotés.
6. Le validateur refuse toute citation inconnue et tout paragraphe juridique substantiel non
   sourcé, effectue une correction au plus, puis remplace les points non démontrés par un
   avertissement explicite.
7. La réponse et ses sources sont enregistrées dans la conversation.

## Limites connues de la V1

- Le fournisseur `hash` sert aux tests hors ligne. Activer BGE-M3 pour une recherche réelle.
- La synchronisation Légifrance indexe des instantanés datés des codes. La chronologie fine de
  chaque article sera complétée avec les endpoints de versions lors de la phase suivante.
- La justice administrative est synchronisée depuis les archives XML open data officielles, avec
  une fenêtre et un plafond configurables. Ce premier flux privilégie les thèmes RH ; il ne vise pas
  l'exhaustivité historique de toutes les décisions.
- Word doit s'exécuter dans une session Windows interactive pour l'export PDF.

Le convertisseur PDF lance pour chaque export un processus Python isolé et une instance Word
`DispatchEx`. En cas de dépassement du délai, il termine uniquement le PID Word enregistré par ce
worker ; les autres instances Word de l'utilisateur ne sont jamais ciblées.
