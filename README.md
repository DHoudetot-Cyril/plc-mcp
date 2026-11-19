<div align="center">

# 🏭 plc-mcp

**Posez vos questions à un automate industriel en langage naturel.**

Un serveur [MCP](https://modelcontextprotocol.io) en Python qui se connecte à un automate en OPC UA et
expose ses données à n'importe quel assistant IA : Claude Desktop, Claude Code ou votre propre agent
LangGraph. Livré avec un simulateur de ligne de production, pour fonctionner sans vraie machine.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-SDK%20v2-000000)
![OPC UA](https://img.shields.io/badge/OPC%20UA-asyncua-0A7BBB)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)
![Type](https://img.shields.io/badge/type-IA%20%C3%97%20industrie-orange)

</div>

> « Quelle est la température du four 2 ? »
> « Pourquoi la ligne s'est-elle arrêtée cette nuit ? »
> « Génère la doc des variables de cet automate. »

<p align="center"><img src="docs/demo.gif" alt="Démo : trois questions à l'automate depuis Claude Code" width="800"></p>
<p align="center"><sub>Vraies sessions Claude Code branchées sur le simulateur, rejouées à partir du
<a href="docs/demo/transcript.json">transcript</a> : les appels d'outils et les réponses n'ont pas été retouchés.</sub></p>

---

## ✨ Fonctionnalités

- **Lecture en direct** des capteurs, compteurs et alarmes, avec l'unité, l'horodatage et la qualité OPC UA.
- **Diagnostic d'arrêt** : `journal_evenements` reconstruit chaque arrêt avec sa cause, sa durée,
  l'alarme déclenchante et les **variables à examiner**. L'assistant creuse ensuite avec `historique`
  pour remonter du symptôme (l'alarme) à la cause racine (la commande de chauffe saturée).
- **Historique résumé pour un LLM** : min, max et moyenne, plus une courbe sous-échantillonnée qui
  **garde les pics**. Pour un booléen ou un code, on obtient la liste des changements d'état.
  On ne renvoie jamais 10 000 points bruts.
- **Documentation automatique** : l'automate est parcouru (browse OPC UA) pour produire une
  [fiche Markdown](docs/variables.md) des variables (type, unité, plage, droits, valeur, description).
  Les variables mal documentées dans l'automate sont signalées.
- **Écriture sous garde-fous** : lecture seule par défaut, liste blanche, bornes, variation maximale,
  confirmation en deux temps et journal d'audit (détails plus bas).
- **Simulateur réaliste** : deux fours, un convoyeur, de l'air comprimé, des alarmes et
  **36 h d'historique déjà rejouées**, avec un incident la nuit dernière à expliquer.
- **Deux transports** : stdio (Claude Desktop, Claude Code) et Streamable HTTP (Docker, agents distants).

### Ce que voit l'assistant

| Type | Nom | Rôle |
|---|---|---|
| 🔧 tool | `lister_variables(dossier?)` | Catalogue découvert sur l'automate |
| 🔧 tool | `lire_variable(chemin)` · `lire_variables(chemins)` | Valeurs actuelles |
| 🔧 tool | `lister_alarmes()` | Alarmes actives et depuis quand |
| 🔧 tool | `historique(chemin, periode \| debut, fin)` | Historique résumé (`30min`, `8h`, `2j`, `nuit`, ou dates ISO) |
| 🔧 tool | `journal_evenements(periode)` | Arrêts, causes, durées et chronologie des alarmes |
| 🔧 tool | `ecrire_variable(chemin, valeur)` | **Prépare** une écriture et renvoie un jeton |
| 🔧 tool | `confirmer_ecriture(jeton)` · `annuler_ecriture(jeton)` | Exécute ou abandonne l'écriture |
| 🔧 tool | `generer_documentation()` | Fiche Markdown complète |
| 📄 resource | `plc://variables` · `plc://variables/{chemin}` | Catalogue et fiche d'une variable |
| 📄 resource | `plc://documentation` · `plc://politique-ecriture` | Doc générée, garde-fous en vigueur |
| 💬 prompt | `diagnostic_arret(periode)` | Méthode guidée pour expliquer un arrêt |

## 🧠 Comment ça marche

```mermaid
flowchart LR
    subgraph Clients["Assistants IA"]
        CD[Claude Desktop]
        CC[Claude Code]
        LG[Agent LangGraph]
    end
    subgraph MCP["plc-mcp (serveur MCP)"]
        T[Tools · Resources · Prompt]
        G{{Garde-fous<br/>écriture}}
        A[Analyse<br/>résumé · journal]
        D[Docgen]
        P[Client OPC UA<br/>browse · read · history]
    end
    subgraph PLC["Automate (ici : simulateur)"]
        S[(Espace d'adresses OPC UA<br/>21 variables + historique)]
        M[Modèle physique<br/>fours · convoyeur · alarmes]
    end
    CD & CC -- stdio --> T
    LG -- Streamable HTTP --> T
    T --> A --> P
    T --> D --> P
    T -- écriture --> G --> P
    P -- opc.tcp --> S
    M <--> S
```

**Pourquoi OPC UA plutôt que Modbus ?** En Modbus, un automate n'expose que des numéros de registres :
la signification de chaque registre vit dans un tableur à part. En OPC UA, l'automate décrit lui-même ses
variables (nom, description, unité, plage, droits, historisation). Le serveur MCP découvre donc tout par
browse, sans rien coder en dur, et la documentation automatique reflète la machine réelle. Un connecteur
Modbus reste possible, avec une table de correspondance en YAML (voir les pistes d'amélioration).

**Le serveur MCP ne connaît pas le simulateur.** Il n'importe rien de `plc_mcp.simulator` : il parcourt
l'espace d'adresses comme il le ferait sur un vrai automate. Les seules conventions sont réglables par
variables d'environnement : le dossier des alarmes, la variable de marche et le code d'arrêt. Les libellés
des codes d'arrêt sont même lus dans la description OPC UA de la variable.

### Le scénario rejoué par le simulateur

Au démarrage, le simulateur rejoue les 36 dernières heures pas à pas. L'historique OPC UA contient donc déjà :

| Quand | Événement |
|---|---|
| Veille, 12:00 → 12:30 | Pause déjeuner (arrêt opérateur) |
| Veille, ~16:25 | Bourrage du convoyeur : surintensité moteur, arrêt de 9 min |
| **Nuit, 03:05** | **Le relais de chauffe du four 2 colle. Le four atteint 225 °C, l'alarme se déclenche, la sécurité coupe la chauffe et la ligne s'arrête (03:07).** |
| Nuit, 03:45 | La maintenance remplace le relais. Le four remonte en température. |
| Nuit, 04:17 | Redémarrage par l'opérateur |

Si on demande « pourquoi la ligne s'est arrêtée cette nuit ? », l'assistant appelle `journal_evenements`
puis `historique` sur `Four2.Temperature` et `Four2.PuissanceChauffe`. Il voit la puissance bloquée à
100 % avant l'alarme et en déduit la cause racine.

## 🛡️ Garde-fous d'écriture

Laisser un LLM écrire dans un automate est risqué. Une écriture doit donc franchir **cinq contrôles**
([`guards.py`](src/plc_mcp/guards.py)) :

| # | Contrôle | Par défaut |
|---|---|---|
| 1 | Interrupteur général `PLC_MCP_WRITE_ENABLED` | **désactivé** : lecture seule stricte |
| 2 | Liste blanche [`config/ecriture.yaml`](config/ecriture.yaml) | 3 consignes, pas la commande de marche |
| 3 | Droit d'écriture déclaré **par l'automate** (AccessLevel OPC UA) | les mesures sont en lecture seule |
| 4 | Type, bornes `min`/`max` et variation maximale `max_step` | 230 °C au plus, ±10 °C par écriture |
| 5 | Confirmation : `ecrire_variable` ne fait que **préparer** la demande. `confirmer_ecriture` exécute un jeton à usage unique, valable 2 min. | — |

Après l'écriture, la valeur est relue dans l'automate. Chaque demande (refusée, confirmée, expirée,
échouée) est tracée dans `logs/audit-ecritures.jsonl`.

`Ligne.CommandeMarche` illustre la **défense en profondeur** : l'automate accepte qu'on l'écrive, mais
elle est volontairement absente de la liste blanche. Démarrer une ligne reste une action humaine.

> **Limite assumée.** La confirmation en deux temps ne garantit pas, à elle seule, qu'un humain a
> validé : un modèle mal aligné pourrait enchaîner les deux appels. Elle s'appuie donc sur les
> annotations MCP (`destructiveHint` sur `confirmer_ecriture`), qui poussent les clients comme Claude
> Desktop à demander l'accord de l'utilisateur avant chaque appel. Le vrai verrou reste l'ensemble
> liste blanche + bornes + droits automate. L'élicitation MCP figure dans les pistes d'amélioration.

## 🚀 Démarrage rapide

Prérequis : [uv](https://docs.astral.sh/uv/), ou Docker.

### Option A : Docker Compose (simulateur + serveur MCP en HTTP)

```bash
docker compose up --build
claude mcp add --transport http plc http://localhost:8000/mcp   # Claude Code
```

Si le port 8000 est déjà occupé : `PLC_MCP_PORT=8010 docker compose up --build`.
Pour autoriser les écritures de la liste blanche : `PLC_MCP_WRITE_ENABLED=true docker compose up`.

### Option B : en local avec Claude Desktop (stdio)

```bash
uv sync
uv run plc-sim                       # terminal 1 : l'automate simulé sur opc.tcp://localhost:4840
```

Puis, dans `claude_desktop_config.json` (menu Réglages > Développeur > Modifier la config) :

```json
{
  "mcpServers": {
    "automate": {
      "command": "uv",
      "args": ["--directory", "/chemin/absolu/vers/plc-mcp", "run", "plc-mcp"],
      "env": {
        "PLC_MCP_ENDPOINT": "opc.tcp://localhost:4840/plc-mcp/",
        "PLC_MCP_WRITE_ENABLED": "false"
      }
    }
  }
}
```

Le simulateur peut aussi tourner seul dans Docker : `docker compose up plc-sim`.

### Générer la fiche des variables

```bash
uv run plc-doc -o docs/variables.md
```

### Tests

```bash
uv run pytest        # 58 tests, dont un bout en bout : vrai simulateur OPC UA <-> client MCP
uv run ruff check .
```

La CI GitHub Actions lance le lint, les tests, puis démarre la stack Docker Compose et appelle le serveur
MCP en HTTP.

### Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `PLC_MCP_ENDPOINT` | `opc.tcp://localhost:4840/plc-mcp/` | Adresse de l'automate |
| `PLC_MCP_WRITE_ENABLED` | `false` | Interrupteur général des écritures |
| `PLC_MCP_WRITE_POLICY` | `config/ecriture.yaml` | Liste blanche |
| `PLC_MCP_CONFIRMATION_TTL_S` | `120` | Validité d'un jeton d'écriture |
| `PLC_MCP_TIMEZONE` | `Europe/Paris` | Fuseau de l'usine (affichage, « cette nuit ») |
| `PLC_MCP_MAX_HISTORY_POINTS` | `120` | Budget de points par historique |
| `PLC_MCP_NAMESPACE_URI` · `PLC_MCP_ROOT` | `urn:plc-mcp:ligne-production` · `LigneProduction` | Où explorer |
| `PLC_MCP_ALARM_FOLDER` · `PLC_MCP_RUN_VARIABLE` · `PLC_MCP_STOP_CODE_VARIABLE` | `Alarmes` · `Ligne.EnMarche` · `Ligne.CodeArret` | Signaux du journal d'arrêts |

### Avec Claude Code (le plus simple)

Le dépôt contient un [`.mcp.json`](.mcp.json) : lancé dans ce dossier, Claude Code propose
d'activer le serveur `automate`.

```bash
uv run plc-sim          # terminal 1
claude                  # terminal 2, dans le dossier plc-mcp : accepter le serveur « automate »
```

### Regénérer le GIF de démo

Le GIF n'est pas une capture d'écran : c'est le rendu de vraies sessions Claude Code, ce qui le rend
reproductible et léger (0,1 Mo).

```bash
uv run plc-sim &                                   # l'automate simulé
for q in "Quelle est la température du four 2 ?" "Pourquoi la ligne s'est arrêtée cette nuit ?"; do
  claude -p "$q" --strict-mcp-config --mcp-config .mcp.json --allowedTools mcp__automate \
    --output-format stream-json --verbose > "session-$((++i)).jsonl"
done
python scripts/extract_transcript.py session-*.jsonl -o docs/demo/transcript.json \
  --questions "Quelle est la température du four 2 ?" "Pourquoi la ligne s'est arrêtée cette nuit ?"
uv run scripts/render_demo.py                      # -> docs/demo.gif
```

Pour la démo, les sessions ont été lancées avec la consigne système « réponds de façon concise, 6 lignes
au maximum », afin que les réponses tiennent à l'écran.

Pour une vraie capture d'écran, sous Ubuntu : `Ctrl` + `Maj` + `Alt` + `R` pour enregistrer, puis
`scripts/make-gif.sh ~/Vidéos/Screencasts/<fichier>.webm` pour convertir la vidéo en GIF.

## 📁 Structure du projet

```
plc-mcp/
├── src/plc_mcp/
│   ├── server.py            # serveur MCP : tools, resources, prompt, transports
│   ├── plc.py               # client OPC UA : browse, lecture, historique, écriture, reconnexion
│   ├── guards.py            # garde-fous d'écriture + audit
│   ├── analysis.py          # périodes, résumés d'historique, journal des arrêts (fonctions pures)
│   ├── docgen.py            # fiche Markdown des variables (+ CLI plc-doc)
│   ├── config.py            # réglages PLC_MCP_*
│   └── simulator/
│       ├── model.py         # modèle physique de la ligne + scénario d'incidents
│       └── server.py        # serveur OPC UA : métadonnées, historique, rejeu (CLI plc-sim)
├── config/ecriture.yaml     # liste blanche d'écriture
├── scripts/
│   ├── extract_transcript.py  # session Claude Code -> transcript propre
│   ├── render_demo.py         # transcript -> docs/demo.gif
│   └── make-gif.sh            # capture d'écran -> GIF
├── .mcp.json                # déclaration du serveur pour Claude Code
├── docs/
│   ├── variables.md         # fiche générée automatiquement
│   ├── demo.gif             # démo
│   └── demo/transcript.json # sessions réelles utilisées pour la démo
├── tests/                   # modèle, garde-fous, analyse, docgen, bout en bout
├── Dockerfile               # une image pour les deux services
├── docker-compose.yml
└── .github/workflows/ci.yml
```

## 🗺️ Pistes d'amélioration

- **Confirmation par élicitation MCP** : le serveur demande l'accord directement à l'utilisateur, sans
  passer par le modèle, quand le client le permet.
- **Connecteur Modbus TCP** (pymodbus), avec une table de correspondance des registres en YAML, derrière
  la même interface que le client OPC UA.
- **Sécurité OPC UA** : certificats, `Basic256Sha256` et authentification utilisateur. Authentification
  OAuth sur le transport HTTP.
- **Alarmes OPC UA natives** (Alarms & Conditions) à la place des booléens, et historique d'événements.
- **Historien persistant** (SQLite ou TimescaleDB) pour garder l'historique au-delà d'un redémarrage.
- **Évaluation** : un jeu de questions annotées (« pourquoi l'arrêt ? ») pour mesurer la justesse des
  diagnostics de différents modèles, dont des modèles locaux.
- **Déploiement Kubernetes** (Helm) avec le simulateur en sidecar.

## 👤 Auteur

**Cyril D'Houdetot** · [GitHub](https://github.com/DHoudetot-Cyril)

Projet personnel, sous licence MIT.
