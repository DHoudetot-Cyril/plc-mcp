# Fiche des variables : LigneProduction

> Document généré automatiquement par `plc-mcp` en parcourant l'automate (OPC UA browse).
> Ne pas modifier à la main : relancer `plc-doc` ou l'outil MCP `generer_documentation`.

| | |
|---|---|
| Automate | `opc.tcp://localhost:4840/plc-mcp/` |
| Généré le | 2026-11-19T23:41:48+01:00 |
| Variables | 21 dans 6 groupes |
| Inscriptibles par l'automate | 4 |
| Inscriptibles via MCP | 0 (serveur en lecture seule) |
| Alarmes actives | 0 |

## Sommaire

- [Alarmes](#alarmes) (5)
- [Convoyeur](#convoyeur) (3)
- [Four1](#four1) (3)
- [Four2](#four2) (3)
- [Ligne](#ligne) (6)
- [Utilites](#utilites) (1)

## Alarmes

| Variable | Type | Unité | Plage | Accès | Valeur actuelle | Description |
|---|---|---|---|---|---|---|
| `Alarmes.ArretUrgence` | Boolean | – | – | lecture | faux | Bouton d'arrêt d'urgence enclenché. |
| `Alarmes.Convoyeur_Bourrage` | Boolean | – | – | lecture | faux | Surintensité moteur convoyeur : bourrage détecté. |
| `Alarmes.Four1_SurTemperature` | Boolean | – | – | lecture | faux | Four 1 au-delà de consigne + 15 °C. |
| `Alarmes.Four2_SurTemperature` | Boolean | – | – | lecture | faux | Four 2 au-delà de consigne + 15 °C. |
| `Alarmes.PressionAirBasse` | Boolean | – | – | lecture | faux | Pression d'air comprimé inférieure à 5 bar. |

## Convoyeur

| Variable | Type | Unité | Plage | Accès | Valeur actuelle | Description |
|---|---|---|---|---|---|---|
| `Convoyeur.ConsigneVitesse` | Double | m/min | 0 … 25 | écriture (liste blanche) | 12 | Consigne de vitesse du convoyeur. |
| `Convoyeur.CourantMoteur` | Double | A | 0 … 20 | lecture | 5.64 | Courant absorbé par le moteur du convoyeur. |
| `Convoyeur.Vitesse` | Double | m/min | 0 … 30 | lecture | 12 | Vitesse mesurée du convoyeur. |

## Four1

| Variable | Type | Unité | Plage | Accès | Valeur actuelle | Description |
|---|---|---|---|---|---|---|
| `Four1.Consigne` | Double | °C | 150 … 240 | écriture (liste blanche) | 180 | Consigne de température du four 1. |
| `Four1.PuissanceChauffe` | Double | % | 0 … 100 | lecture | 54 | Puissance de chauffe appliquée au four 1. |
| `Four1.Temperature` | Double | °C | 0 … 300 | lecture | 179.8 | Température mesurée dans le four 1 (préchauffage). |

## Four2

| Variable | Type | Unité | Plage | Accès | Valeur actuelle | Description |
|---|---|---|---|---|---|---|
| `Four2.Consigne` | Double | °C | 150 … 240 | écriture (liste blanche) | 210 | Consigne de température du four 2. |
| `Four2.PuissanceChauffe` | Double | % | 0 … 100 | lecture | 63.3 | Puissance de chauffe appliquée au four 2. |
| `Four2.Temperature` | Double | °C | 0 … 300 | lecture | 210.3 | Température mesurée dans le four 2 (cuisson). |

## Ligne

| Variable | Type | Unité | Plage | Accès | Valeur actuelle | Description |
|---|---|---|---|---|---|---|
| `Ligne.Cadence` | Double | pièces/min | 0 … 120 | lecture | 48 | Cadence instantanée de production. |
| `Ligne.CodeArret` | Int32 | – | 0 … 5 | lecture | 0 | Cause de l'arrêt en cours. Codes : 0 = aucun (ligne en marche), 1 = arrêt opérateur, 2 = sur-température four, 3 = bourrage convoyeur, 4 = arrêt d'urgence, 5 = pression d'air basse. |
| `Ligne.CommandeMarche` | Boolean | – | – | écriture automate, bloquée MCP | vrai | Commande de marche de la ligne (vrai = demande de démarrage). Inscriptible par l'automate, volontairement absente de la liste blanche MCP. |
| `Ligne.CompteurPieces` | Int32 | pièces | – | lecture | 98460 | Nombre de pièces produites depuis la mise en route. |
| `Ligne.CompteurRebuts` | Int32 | pièces | – | lecture | 1491 | Nombre de pièces rejetées par le contrôle qualité. |
| `Ligne.EnMarche` | Boolean | – | – | lecture | vrai | Ligne en production (vrai) ou à l'arrêt (faux). |

## Utilites

| Variable | Type | Unité | Plage | Accès | Valeur actuelle | Description |
|---|---|---|---|---|---|---|
| `Utilites.PressionAir` | Double | bar | 0 … 10 | lecture | 6.22 | Pression du réseau d'air comprimé. |

## Politique d'écriture

Interrupteur général : **désactivé (lecture seule)**. Chaque écriture autorisée doit en plus être confirmée par un jeton à usage unique.

| Variable | Min | Max | Pas max | Raison |
|---|---|---|---|---|
| `Convoyeur.ConsigneVitesse` | 4 | 20 | 3 | Ajustement de cadence. |
| `Four1.Consigne` | 160 | 220 | 10 | Réglage de préchauffage, sans risque pour la sécurité. |
| `Four2.Consigne` | 180 | 230 | 10 | Réglage de cuisson. Au-delà de 230 °C, le produit brûle. |

Inscriptibles par l'automate mais **bloquées par le serveur MCP** : `Ligne.CommandeMarche`.
