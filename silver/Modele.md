# Modèle Silver

Schéma PostgreSQL : `silver`. Modèle en 3FN (troisième forme normale) : chaque information est rangée
une seule fois, dans la table de l'objet qu'elle décrit.

Règles générales, valables pour toutes les tables :

- Aucune imputation : une valeur absente dans le Bronze reste `NULL` dans le Silver (jamais remplacée par 0).
- Une valeur qui ne se convertit pas (ex. `"abc"` dans une colonne numérique) n'est pas inventée :
  elle est notée dans `silver.conversion_issue`.
- Les tables sont créées par Alembic (migration `9c7dca11afbf_create_silver.py`), jamais par `create_all()`.

Vue d'ensemble :

| Famille       | Tables                                                                                  |
|---------------|-----------------------------------------------------------------------------------------|
| Entités       | machine, telemetry, operator, incident, incident_type, maintenance_action, maintenance  |
| Traçabilité   | build_run, machine_source, telemetry_source, incident_source, maintenance_source        |
| Journaux      | transformation_log, conversion_issue, duplicate_register                                |

Liens entre entités (FK = clé étrangère, une colonne qui pointe vers la clé d'une autre table) :

```text
machine 1 ──< telemetry
machine 1 ──< incident >── 1 operator
                 │
                 1
                 └──< incident_type
machine 1 ──< maintenance >── 1 maintenance_action
```

---

## 1. Entités

### Table silver.machine

Une ligne = une machine. Clé primaire : `machine_code`. Source Bronze : `bronze.machine`.

| Colonne Bronze             | Colonne Silver             | Type Silver | Obligatoire ? | Exemple      |
|----------------------------|----------------------------|-------------|---------------|--------------|
| machine_code               | machine_code               | VARCHAR(16) | oui           | MACH-01      |
| commissioning_date         | commissioning_date         | DATE        | oui           | 2021-05-12   |
| max_daily_capacity         | max_daily_capacity         | INTEGER     | oui           | 770          |
| max_hourly_capacity_pieces | max_hourly_capacity_pieces | INTEGER     | oui           | 48           |
| model                      | model                      | VARCHAR(32) | oui           | InduPress-X2 |
| production_line            | production_line            | VARCHAR(16) | oui           | Ligne-A      |
| location                   | location                   | VARCHAR(16) | oui           | Atelier-2    |
| criticality                | criticality                | VARCHAR(8)  | oui           | MEDIUM       |

Contraintes : `max_daily_capacity > 0`, `max_hourly_capacity_pieces > 0`,
`criticality` ∈ {LOW, MEDIUM, HIGH}.

Transformations : conversion de type uniquement (TEXT → DATE, TEXT → INTEGER), aucun nettoyage.

### Table silver.telemetry

Une ligne = une mesure d'une machine à un instant. Clé primaire : `telemetry_id`
(clé technique, numéro auto-incrémenté). Source Bronze : `bronze.telemetry`.

Pourquoi pas `(machine_code, observed_at_local)` comme clé ? Parce que ce couple **n'est pas unique**
dans la source (1 340 groupes répétés, ex. deux mesures de MACH-01 à 2025-06-01 00:00:00).
Tant que le métier n'a pas décidé quoi faire des doublons, on ne pose pas de contrainte d'unicité.

| Colonne Bronze    | Colonne Silver    | Type Silver   | Obligatoire ? | Exemple             |
|-------------------|-------------------|---------------|---------------|---------------------|
| —                 | telemetry_id      | INTEGER       | oui (auto)    | 1                   |
| machine_id        | machine_code      | VARCHAR(16)   | oui           | MACH-01             |
| timestamp         | observed_at_local | TIMESTAMP     | oui           | 2025-06-01 00:00:00 |
| temperature_c     | temperature_c     | NUMERIC(10,3) | non           | 46.348              |
| pressure_bar      | pressure_bar      | NUMERIC(10,3) | non           | 198.203             |
| voltage_mean_v    | voltage_mean_v    | NUMERIC(10,3) | non           | 227.568             |
| rotation_mean_rpm | rotation_mean_rpm | NUMERIC(10,3) | non           | 1541.787            |
| pieces_produced   | pieces_produced   | INTEGER       | non           | 4                   |

Contraintes : `machine_code` → FK vers `silver.machine.machine_code`.

Transformations :

- Renommage : `machine_id` → `machine_code` (même nom que dans `machine`), `timestamp` → `observed_at_local`.
- Conversion de type : TEXT → TIMESTAMP, TEXT → NUMERIC, TEXT → INTEGER.
- `observed_at_local` est un TIMESTAMP **sans fuseau** : la source ne donne pas de fuseau, on n'en invente pas.
- Mesures non obligatoires : un capteur absent ne doit pas faire perdre les autres mesures de la ligne.

### Table silver.operator

Une ligne = un opérateur. Clé primaire : `operator_id` (clé technique). Source Bronze :
`bronze.releves_incidents` (colonnes `operator_name`, `operator_badge`, dédoublonnées).

⚠ Données personnelles : accès restreint.

| Colonne Bronze | Colonne Silver | Type Silver | Obligatoire ? | Exemple       |
|----------------|----------------|-------------|---------------|---------------|
| —              | operator_id    | INTEGER     | oui (auto)    | 1             |
| operator_name  | operator_name  | VARCHAR(64) | oui (unique)  | Prénom Nom (fictif) |
| operator_badge | operator_badge | VARCHAR(16) | oui           | OP0000 (fictif)     |

Pourquoi pas le badge comme clé ? Observation sur les données : un nom a toujours un seul badge,
mais 5 badges sont partagés par 2 noms différents. Le badge n'identifie donc pas une personne.

Transformations : extraction des couples (nom, badge) distincts depuis les relevés d'incidents.

### Table silver.incident

Une ligne = un incident rapporté. Clé primaire : `incident_id` (unique dans la source).
Source Bronze : `bronze.releves_incidents`.

| Colonne Bronze       | Colonne Silver    | Type Silver | Obligatoire ? | Exemple             |
|----------------------|-------------------|-------------|---------------|---------------------|
| incident_id          | incident_id       | VARCHAR(16) | oui           | INC-000001          |
| machine_id           | machine_code      | VARCHAR(16) | oui           | MACH-06             |
| date + time          | occurred_at_local | TIMESTAMP   | oui           | 2025-06-01 05:42:00 |
| severity             | severity          | SMALLINT    | oui           | 4                   |
| shift                | shift             | VARCHAR(16) | oui           | nuit                |
| operator_name        | operator_id       | INTEGER     | oui           | 1                   |
| comment              | comment           | TEXT        | non           | chauffe anormale    |

Contraintes : `severity` entre 1 et 5 ; `machine_code` → FK vers `silver.machine` ;
`operator_id` → FK vers `silver.operator`.

Transformations :

- Fusion : `date` + `time` → `occurred_at_local` (sans fuseau, comme la télémétrie).
- Renommage : `machine_id` → `machine_code`.
- Remplacement : le nom de l'opérateur est remplacé par son `operator_id` (le nom et le badge
  ne sont plus répétés dans chaque incident : ils vivent dans `operator`).
- Les 9 colonnes `type_*` ne sont **pas** ici : elles partent dans `incident_type`.

### Table silver.incident_type

Une ligne = un type coché pour un incident. Clé primaire : `(incident_id, type_code)`.
Source Bronze : les 9 colonnes `type_*` de `bronze.releves_incidents`.

| Colonne Bronze                  | Colonne Silver | Type Silver | Obligatoire ? | Exemple    |
|---------------------------------|----------------|-------------|---------------|------------|
| incident_id                     | incident_id    | VARCHAR(16) | oui           | INC-000001 |
| nom de la colonne `type_*` à 1  | type_code      | VARCHAR(32) | oui           | surchauffe |

`type_code` ∈ {surchauffe, baisse_pression, vibration, bruit_mecanique, surconsommation,
blocage_mecanique, alarme_capteur, arret_urgence, defaut_qualite}.

Pourquoi une table à part ? 9 colonnes du même genre (`type_xxx` = 0 ou 1) forment un « groupe
répétitif », interdit en 1FN. 1 230 incidents ont 1 type, 15 en ont 2 : on range chaque type coché
sur sa propre ligne.

Transformations : pivot (colonnes → lignes). Exemple : INC-000001 a `type_surchauffe = 1`
→ une ligne `(INC-000001, surchauffe)`. Les colonnes à 0 ne produisent aucune ligne.

### Table silver.maintenance_action

Une ligne = un type d'action et le type de maintenance qu'il implique. Clé primaire : `action_type`.
Source Bronze : `bronze.maintenance` (couples `action_type`, `maintenance_type` distincts).

| Colonne Bronze   | Colonne Silver   | Type Silver | Obligatoire ? | Exemple              |
|------------------|------------------|-------------|---------------|----------------------|
| action_type      | action_type      | VARCHAR(32) | oui           | changement_programme |
| maintenance_type | maintenance_type | VARCHAR(16) | oui           | proactive            |

Contrainte : `maintenance_type` ∈ {proactive, reactive}.

Pourquoi une table à part ? Dépendance transitive observée : `action_type` décide toujours de
`maintenance_type` (changement_programme → proactive, changement_suite_panne → reactive).
Garder `maintenance_type` dans `maintenance` répéterait la même information sur chaque ligne (interdit en 3FN).

### Table silver.maintenance

Une ligne = une intervention de maintenance. Clé primaire : `maintenance_id` (identifiant de la source).
Source Bronze : `bronze.maintenance`.

| Colonne Bronze      | Colonne Silver      | Type Silver  | Obligatoire ? | Exemple                |
|---------------------|---------------------|--------------|---------------|------------------------|
| maintenance_id      | maintenance_id      | INTEGER      | oui           | 1                      |
| machine_code        | machine_code        | VARCHAR(16)  | oui           | MACH-01                |
| maintenance_at      | maintenance_at      | TIMESTAMPTZ  | oui           | 2025-06-03 08:00:00+00 |
| action_type         | action_type         | VARCHAR(32)  | oui           | changement_programme   |
| maintenance_type    | — (dans maintenance_action) | —    | —             | —                      |
| component           | component           | VARCHAR(64)  | oui           | (texte de la source)   |
| description         | description         | TEXT         | oui           | (texte de la source)   |
| related_incident_id | related_incident_id | VARCHAR(16)  | non           | INC-000002             |
| duration_hours      | duration_hours      | NUMERIC(6,2) | oui           | 1.50                   |

Contraintes : `duration_hours > 0` ; `machine_code` → FK vers `silver.machine` ;
`action_type` → FK vers `silver.maintenance_action`.

Transformations :

- Conversion de type : TEXT → INTEGER, TEXT → TIMESTAMPTZ, TEXT → NUMERIC.
- `maintenance_at` est un TIMESTAMP **avec fuseau** : la source porte un décalage explicite (`+00`),
  l'instant est donc fiable (contrairement à la télémétrie et aux incidents).
- `maintenance_type` retiré (il se retrouve via `action_type` → `maintenance_action`).
- `related_incident_id` : **pas de FK** vers `incident`. Sur 25 liens, 24 pointent vers un incident
  d'une **autre** machine : lien gardé tel quel, en attente de confirmation métier.

---

## 2. Traçabilité

Objectif : pour chaque ligne Silver, pouvoir retrouver la ou les lignes Bronze exactes d'où elle vient.

### Table silver.build_run

Une ligne = une construction du Silver à partir d'un lot Bronze. Clé primaire : `silver_run_id`.

| Colonne Silver  | Type Silver | Obligatoire ? | Exemple                              |
|-----------------|-------------|---------------|--------------------------------------|
| silver_run_id   | UUID        | oui           | 3f2a…-…                              |
| bronze_batch_id | UUID        | oui           | id du lot dans bronze.ingestion_batch |
| rules_version   | VARCHAR(32) | oui           | v1                                   |
| code_version    | VARCHAR(64) | non           | 6052476 (commit git)                 |
| started_at      | TIMESTAMPTZ | oui           | 2026-12-11 15:00:00+01               |
| ended_at        | TIMESTAMPTZ | non           | 2026-12-11 15:02:10+01               |
| status          | VARCHAR(16) | oui           | succes                               |

`bronze_batch_id` → FK vers `bronze.ingestion_batch.batch_id`.

### Tables silver.*_source (machine_source, telemetry_source, incident_source, maintenance_source)

Une ligne = le lien entre une ligne Bronze et la ligne Silver qu'elle a alimentée.
Clé primaire : `(batch_id, source_record_index)` = l'adresse exacte de la ligne Bronze.

Colonnes communes :

| Colonne Silver      | Type Silver | Obligatoire ? | Rôle                                              |
|---------------------|-------------|---------------|---------------------------------------------------|
| batch_id            | UUID        | oui           | lot Bronze                                        |
| source_record_index | INTEGER     | oui           | numéro de la ligne dans ce lot                    |
| row_checksum        | CHAR(64)    | oui           | empreinte de la ligne Bronze (vérifie qu'elle n'a pas changé) |
| silver_run_id       | UUID        | oui           | construction qui a fait le lien (FK build_run)    |

Colonne propre à chaque table, qui pointe vers la ligne Silver :

| Table              | Table Bronze lue           | Colonne cible  | FK vers                      |
|--------------------|----------------------------|----------------|------------------------------|
| machine_source     | bronze.machine             | machine_code   | silver.machine               |
| telemetry_source   | bronze.telemetry           | telemetry_id   | silver.telemetry             |
| incident_source    | bronze.releves_incidents   | incident_id    | silver.incident              |
| maintenance_source | bronze.maintenance         | maintenance_id | silver.maintenance           |

`(batch_id, source_record_index)` est aussi une FK vers la table Bronze : impossible de pointer
vers une ligne Bronze qui n'existe pas. Une ligne Bronze alimente au plus une ligne Silver ;
une ligne Silver peut venir de plusieurs lignes Bronze (cas des doublons consolidés).

---

## 3. Journaux

### Table silver.transformation_log

Une ligne = une règle appliquée pendant une construction, avec ses comptages. Clé primaire : `log_id`.

| Colonne Silver | Type Silver | Obligatoire ? | Exemple                         |
|----------------|-------------|---------------|---------------------------------|
| log_id         | INTEGER     | oui (auto)    | 1                               |
| silver_run_id  | UUID        | oui           | FK build_run                    |
| rule_id        | VARCHAR(64) | oui           | TEL-CAST-TEMP                   |
| rule_version   | VARCHAR(16) | oui           | v1                              |
| source_table   | VARCHAR(64) | oui           | bronze.telemetry                |
| source_column  | VARCHAR(64) | non           | temperature_c                   |
| target_table   | VARCHAR(64) | oui           | silver.telemetry                |
| target_column  | VARCHAR(64) | non           | temperature_c                   |
| action         | VARCHAR(32) | oui           | conversion_type                 |
| rows_in        | INTEGER     | oui           | 10000                           |
| rows_changed   | INTEGER     | oui           | 9990                            |
| rows_failed    | INTEGER     | oui           | 10                              |
| example_before | TEXT        | non           | "46.348"                        |
| example_after  | TEXT        | non           | 46.348                          |
| justification  | TEXT        | oui           | Mesure numérique stockée en texte dans le Bronze |

`action` : conversion_type, vide_vers_null, renommage, fusion, pivot, exclusion…

### Table silver.conversion_issue

Une ligne = une valeur Bronze qui n'a pas pu être convertie. Clé primaire : `issue_id`.

| Colonne Silver      | Type Silver | Obligatoire ? | Exemple                     |
|---------------------|-------------|---------------|-----------------------------|
| issue_id            | INTEGER     | oui (auto)    | 1                           |
| silver_run_id       | UUID        | oui           | FK build_run                |
| source_table        | VARCHAR(64) | oui           | bronze.telemetry            |
| batch_id            | UUID        | oui           | lot Bronze                  |
| source_record_index | INTEGER     | oui           | 1234                        |
| source_column       | VARCHAR(64) | oui           | pressure_bar                |
| source_value        | TEXT        | non           | abc                         |
| rule_id             | VARCHAR(64) | oui           | TEL-CAST-PRESSURE           |
| reason              | TEXT        | oui           | Valeur non numérique        |
| status              | VARCHAR(16) | oui           | a_examiner (valeur par défaut) |

### Table silver.duplicate_register

Une ligne = une ligne Bronze concernée par un doublon, avec la décision prise et son motif.
Clé primaire : `entry_id`.

| Colonne Silver      | Type Silver | Obligatoire ? | Exemple                        |
|---------------------|-------------|---------------|--------------------------------|
| entry_id            | INTEGER     | oui (auto)    | 1                              |
| silver_run_id       | UUID        | oui           | FK build_run                   |
| source_table        | VARCHAR(64) | oui           | bronze.telemetry               |
| batch_id            | UUID        | oui           | lot Bronze                     |
| source_record_index | INTEGER     | oui           | 2                              |
| row_checksum        | CHAR(64)    | oui           | empreinte de la ligne          |
| group_type          | VARCHAR(16) | oui           | conflit_cle                    |
| group_key           | TEXT        | oui           | MACH-01\|2025-06-01 00:00:00   |
| decision            | VARCHAR(16) | oui           | en_attente                     |
| motif               | TEXT        | oui           | Deux mesures à la même heure, valeurs différentes |
| rule_version        | VARCHAR(16) | oui           | v1                             |
| decided_at          | TIMESTAMPTZ | oui           | 2026-12-11 15:01:00+01         |
| decided_by          | VARCHAR(64) | non           | nom de la personne             |

- `group_type` ∈ {copie_exacte, conflit_cle} :
  - `copie_exacte` = même checksum, la ligne est identique (ex. lot ingéré deux fois) ;
  - `conflit_cle` = même clé métier mais valeurs différentes (ex. MACH-01 à 00:00:00, 46.348 °C et 46.332 °C).
- `decision` ∈ {retenu, consolide, en_attente, exclu}.
