# Metric Evidence

**Le taux de conversion a baissé. Peut-on vérifier les chiffres avant de décider quoi changer ?**

Metric Evidence compare deux périodes autorisées, mesure le taux de conversion des sessions et distingue les variations au sein des créneaux AM/PM de celles liées à la répartition des visites entre ces créneaux. Le résultat est un dossier de preuves vérifiable par un analyste ou un agent IA. Les calculs ne nécessitent aucun modèle. Une comparaison invalide est refusée plutôt que complétée par une estimation.

[Présentation du produit](https://syedtashfin.github.io/Cloud-Analytics-ML-Pipeline/) · [Rejouer une analyse enregistrée](https://syedtashfin.github.io/Cloud-Analytics-ML-Pipeline/workbench.html) · [Exemple JSON vérifié](reports/evidence-packs/synthetic/conversion-decline.json) · [Guide technique (EN)](README.md)

La démonstration publique utilise des données synthétiques enregistrées ; elle n'accepte aucun fichier et n'exécute aucun modèle. Les données réelles restent dans l'environnement local de l'opérateur. Ce projet complète les outils d'analytics existants, sans les remplacer.

## Essayer sans modèle, ni Spark

Depuis un clone du dépôt, avec Python 3.11 :

```sh
git clone https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline.git
cd Cloud-Analytics-ML-Pipeline
python3.11 scripts/investigation_pack.py list --registry examples/registry.frozen.json
mkdir -p .investigation-runs
python3.11 scripts/investigation_pack.py run --registry examples/registry.frozen.json \
  --investigation conversion-decline --export .investigation-runs/decline.evidence-pack.json
python3.11 scripts/investigation_pack.py verify .investigation-runs/decline.evidence-pack.json \
  --check-source --registry examples/registry.frozen.json
```

L'exemple synthétique passe de 41 % à 22 % de sessions converties : −19 points de pourcentage, dont −10 liés aux variations des taux au sein des créneaux et −9 liés à la répartition du trafic. Il s'agit d'une décomposition arithmétique, pas d'une preuve de causalité.

## Données locales et intégration

Pour importer un fichier réel, installer et activer l’environnement isolé du [guide de démonstration locale](README.md#run-the-complete-local-demo).

- [Importer un CSV normalisé](docs/normalized-event-import.md) : identifiant opaque de session, horodatage UTC, événement `purchase` ou `other` ; sessions complètes, plafond de 10 000 sessions.
- [Exécuter des comparaisons récurrentes et connecter MCP/Hermes](docs/local-evidence-packs.md) : registre approuvé, exécution locale et sortie agrégée, sans SQL arbitraire ni choix de fichier par l'agent.
- [Profil Parquet expérimental](docs/large-parquet-profile.md) : jusqu'à 100 000 sessions sélectionnées, sans collecte des identifiants de session dans le processus Python ; format v2 distinct, CLI uniquement. L'import CSV et MCP conservent leurs limites v1.
- [Image Docker CLI facultative](docs/local-cli-container.md) : Linux amd64, exécution sans réseau et montage des données en lecture seule. Pas de service hébergé.

## Preuves techniques

Le jeu de données synthétique de 959 événements a produit 400 sessions ; trois comparaisons ont renvoyé exactement les mêmes dossiers via CLI, MCP et HTTP local (9/9). Deux mesures exploratoires du traitement batch ont confirmé la parité avec l'exécution séquentielle. Sur un nouveau jeu de 32 cas, les deux modes d'agents ont correctement vérifié 20 cas valides et refusé 12 cas invalides, sans publication erronée : le duo a sélectionné les références requises dans 32/32 cas contre 20/32 avec un seul agent, au prix de deux fois plus d'appels. Cela ne démontre aucun gain de précision numérique. Les [résultats bruts et scripts](reports/) sont consultables ; `python scripts/audit_release_evidence.py` vérifie les artefacts enregistrés.

**Limites** : prototype local validé avec des jeux synthétiques, sans preuve d'adoption ni garantie de débit ou de fiabilité en production. Utiliser uniquement des données approuvées, fiables et produites par l'opérateur. Les agrégats peuvent être sensibles ; un condensat cryptographique n'établit ni l'authenticité ni l'autorisation de la source. Voir [sécurité](SECURITY.md) et [hypothèse produit](docs/product-hypothesis.md).
