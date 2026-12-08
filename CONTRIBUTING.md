# Méthode de travail

## Principe

`main` contient toujours une version qui fonctionne. **Personne ne pousse directement sur `main`** : chaque changement passe par une Pull Request (PR). **Luciano approuve et fusionne toutes les PR**, les siennes comme celles de son binôme.

## Le cycle d'une tâche

1. **Prendre une issue** du sprint en cours (voir [`docs/SPRINTS.md`](docs/SPRINTS.md) et l'onglet *Issues*). S'assurer qu'elle vous est assignée.
2. **Créer une branche** depuis `main` à jour :
   ```bash
   git switch main && git pull
   git switch -c feat/14-edge-buffer
   ```
   Format : `<type>/<numéro-issue>-<description-courte>`. Types : `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`, `perf`, `exp`, `spike`.
3. **Travailler par petits commits** au format Conventional Commits :
   ```
   feat(edge): écrire les segments dans le buffer via .tmp puis renommage
   fix(cloud): rejeter un envoi dont le nœud ne correspond pas au certificat
   docs: compléter le protocole de mesure
   ```
   Pas de ligne `Co-Authored-By` ni de mention d'un assistant d'IA dans les commits ou les PR.
4. **Vérifier localement** avant d'ouvrir la PR :
   ```bash
   uv run ruff check .
   uv run pytest
   ```
5. **Ouvrir la PR** vers `main` en remplissant le modèle (ce qui change, comment tester, issue liée avec `Closes #14`).
6. **Approbation** : Luciano relit et approuve les PR de son binôme. Pour ses propres PR, il les fusionne lui-même une fois la CI verte (exception d'administrateur du ruleset). Le binôme peut lire les PR de Luciano et commenter : c'est le moyen de comprendre tout le système, mais ce n'est pas bloquant.
7. **Fusion par Luciano uniquement**, une fois l'intégration continue verte (et, pour les PR du binôme, après son approbation) (« Squash and merge » pour garder un historique lisible).

## Règles de la branche `main`

- PR obligatoire, avec une approbation, sauf pour l'administrateur du dépôt (Luciano), qui peut fusionner ses propres PR (ruleset `main`, exception « Repository admin », pour les PR uniquement).
- Seul Luciano fusionne : règle d'équipe (GitHub ne permet pas de l'imposer techniquement sur un dépôt personnel).
- Intégration continue verte obligatoire.
- Pas de force-push.

## Décisions d'architecture

Une PR qui change une décision du journal ([`docs/JOURNAL.md`](docs/JOURNAL.md)) doit :
- l'annoncer dans sa description ;
- mettre à jour le journal (décision, option écartée, raison, date) dans la même PR.

## Données et fichiers lourds

- Les vidéos de test et les modèles ne vont **pas** dans Git : trop lourds. Ils sont stockés à part (Releases GitHub ou espace partagé) et référencés par leur empreinte SHA-256 dans `donnees/videos/empreinte-sha-256.md`.
- Les données brutes d'expérience (CSV, JSON, exports de métriques) vont dans `experiments/runs/`, une fois compressées si besoin.
- Jamais de secret, de clé ou de certificat privé dans le dépôt.
