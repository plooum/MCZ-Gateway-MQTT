# MCZ-Gateway-MQTT

[English version](README.md)

Piloter un **poêle à pellets MCZ Maestro en local**, sans le cloud MCZ : un petit
service, en général sur un Raspberry Pi, se connecte au Wi-Fi du poêle, le lit
toutes les quelques secondes et relaie ses données vers un **broker MQTT**. Home
Assistant trouve le poêle tout seul grâce à la découverte MQTT.

```
 Poêle MCZ  ── Wi-Fi (point d'accès du poêle) ──  Raspberry Pi  ── Ethernet ──  Broker MQTT ── Home Assistant
192.168.120.1        ws://…:81                      mcz-gateway                    (Mosquitto)
```

C'est une réécriture de [Chibald/maestrogateway](https://github.com/Chibald/maestrogateway),
avec ses défauts connus corrigés (sondes absentes affichées à 127,5 °C, pause éco
vue comme « éteint », commandes non testées envoyables…) et des outils en lecture
seule pour trouver les réglages qu'elle ne décode pas encore. Voir
[docs/protocol.md](docs/protocol.md) (en anglais).

> [!WARNING]
> Logiciel non officiel, fourni sans garantie : l'auteur n'est pas responsable de
> l'utilisation qui en est faite. Lis l'[avertissement](#avertissement).

## Ce que tu obtiens dans Home Assistant

Un appareil avec :

- un **thermostat** (climate) : température actuelle et cible, marche/arrêt,
  preset `eco`, activité (chauffe, allumage, en pause) ;
- des **interrupteurs** : marche, mode éco, mode automatique, chrono, mode silence, sons ;
- le **niveau de puissance** (1 à 5) ;
- des **réglages** : hystérésis de redémarrage éco (°C sous la consigne qui rallument le poêle après un arrêt éco) et délai d'arrêt éco ;
- des **capteurs** : températures ambiante, des fumées et de la carte mère, état,
  erreur, ventilateurs, heures de fonctionnement, heures avant
  entretien, nombre d'allumages ;
- le **lien Wi-Fi** avec le poêle : connecté ou non, signal, état du lien, et des
  commandes pour le libérer ou laisser la passerelle le réparer (voir [Lien Wi-Fi](#lien-wi-fi)).

La passerelle n'envoie que des commandes connues pour être sûres. Les commandes de
diagnostic (qui pilotent directement la vis, l'allumeur ou les ventilateurs) ne
sont jamais envoyées.

## Prérequis

- Une machine Linux avec **Ethernet et Wi-Fi** (un Raspberry Pi 3B ou plus récent
  suffit largement), à portée du Wi-Fi du poêle. Raspberry Pi OS Lite 64 bits est
  conseillé.
- NetworkManager (par défaut sur Raspberry Pi OS) pour rejoindre le Wi-Fi du poêle.
- Python 3.11 ou plus récent (mode systemd), ou Docker avec le module Compose (mode Docker).
- Un broker MQTT, par exemple le module complémentaire Mosquitto de Home Assistant,
  et l'intégration MQTT dans Home Assistant.
- Le nom (`MCZ-…`) et la clé du Wi-Fi du poêle, sur son module Wi-Fi ou dans sa notice.

## Installation

La passerelle peut **fonctionner de deux façons**. Les deux lisent le même fichier de
configuration et se comportent pareil : choisis-en une.

| | **Service systemd** (conseillé sur un Raspberry Pi) | **Conteneur Docker** |
| :--- | :--- | :--- |
| Pour | une petite machine dédiée comme un Raspberry Pi | une machine qui fait déjà tourner Docker |
| Poids | environ 30 Mo de mémoire, rien d'autre à installer | Docker lui-même, plus une image d'environ 200 Mo |
| Installé par | `sudo ./install.sh` | `docker compose up -d --build` |
| Configuration | `/etc/mcz-gateway/config.toml` | `config.toml` à côté de `compose.yaml` |
| Journal | `journalctl -u mcz-gateway -f` | `docker logs -f mcz-gateway` |
| Lire le poêle | `mcz-gateway probe read` | `docker compose run --rm mcz-gateway probe read` |

Dans les deux cas, **la machine elle-même** doit être connectée au Wi-Fi du poêle
(`sudo scripts/setup-stove-wifi.sh`, voir plus bas) : le conteneur utilise le réseau
de la machine.

### Mode 1 : service systemd

Le mode le plus léger, conseillé sur un Raspberry Pi. Sur le Pi (relié à ton réseau
en Ethernet) :

```bash
sudo apt install -y git
git clone https://github.com/plooum/MCZ-Gateway-MQTT
cd MCZ-Gateway-MQTT
sudo ./install.sh
```

Le script :

1. installe la passerelle dans `/opt/mcz-gateway` (environnement Python isolé) et
   une commande `mcz-gateway` ;
2. propose de se connecter au Wi-Fi du poêle si celui-ci ne répond pas
   (`scripts/setup-stove-wifi.sh` : Internet continue de passer par l'Ethernet) ;
3. demande le broker MQTT (adresse, port, utilisateur, mot de passe) et écrit
   `/etc/mcz-gateway/config.toml` ;
4. installe et démarre le service systemd `mcz-gateway`, lancé par un utilisateur
   sans privilèges.

Le poêle apparaît ensuite dans Home Assistant, dans **Paramètres › Appareils et services › MQTT**.

Installation sans questions :

```bash
sudo MQTT_HOST=192.168.1.10 MQTT_USER=mcz MQTT_PASSWORD=secret ./install.sh --yes
```

Mise à jour (la configuration est conservée) :

```bash
cd MCZ-Gateway-MQTT && git pull && sudo ./install.sh
```

Désinstallation :

```bash
sudo ./uninstall.sh            # garde /etc/mcz-gateway
sudo ./uninstall.sh --purge    # supprime aussi la configuration et l'utilisateur du service
```

### Mode 2 : conteneur Docker

Pour une machine qui fait déjà tourner Docker (avec le module Compose) et dont le
Wi-Fi est à portée du poêle.

```bash
git clone https://github.com/plooum/MCZ-Gateway-MQTT
cd MCZ-Gateway-MQTT
sudo scripts/setup-stove-wifi.sh          # connecte la machine au Wi-Fi du poêle
cp config.example.toml config.toml        # puis renseigne la section [mqtt]
sudo chown 10001 config.toml && sudo chmod 600 config.toml   # lisible par l'utilisateur du conteneur seulement
docker compose up -d --build
```

Le conteneur tourne avec un utilisateur sans privilèges (uid 10001), sur le réseau de
la machine (`network_mode: host`) et avec `restart: unless-stopped` ; voir
[compose.yaml](compose.yaml).

Mise à jour :

```bash
git pull && docker compose up -d --build
```

Désinstallation : `docker compose down`, puis supprime le dossier.

## Configuration

Voir [config.example.toml](config.example.toml). Redémarre après une modification :
`sudo systemctl restart mcz-gateway` (systemd) ou `docker compose restart` (Docker).

## Topics MQTT

Avec `base_topic = "mcz_gateway"` (valeur par défaut) :

| Topic | Contenu |
| :--- | :--- |
| `mcz_gateway/status` | `online` / `offline` (passerelle, retenu, dernière volonté) |
| `mcz_gateway/stove` | `online` / `offline` (lien websocket avec le poêle, retenu) |
| `mcz_gateway/wifi` | JSON avec l'état du lien Wi-Fi (retenu) |
| `mcz_gateway/state` | JSON avec toutes les valeurs décodées (retenu) |
| `mcz_gateway/raw/<type>` | trames brutes du poêle, pour la recherche (`publish_raw`) |
| `mcz_gateway/set/<commande>` | commandes, voir ci-dessous |

| Commande | Valeur |
| :--- | :--- |
| `power` | `ON` / `OFF` |
| `hvac_mode` | `heat` / `off` |
| `target_temperature` | 5 à 40, pas de 0,5 |
| `preset_mode` | `eco` / `none` |
| `eco_mode`, `control_mode` (automatique), `chronostat`, `silent_mode`, `sound_effects`, `active_mode` | `ON` / `OFF` |
| `power_level` | 1 à 5 (en mode automatique, le poêle peut la changer lui-même) |
| `eco_stop_hysteresis` | 0 à 5 (°C) |
| `eco_stop_delay` | 1 à 30 (minutes) |
| `front_fan`, `ducted_fan_1`, `ducted_fan_2` | 0 à 6 |

| `wifi_link` | `ON` (rester connecté) / `OFF` (libérer le Wi-Fi du poêle) |
| `wifi_auto_reconnect` | `ON` / `OFF` |
| `wifi_reconnect` | `PRESS` |

Les commandes du poêle sont ignorées tant que le poêle n'est pas connecté ; pas celles du Wi-Fi.

`eco_stop_hysteresis` et `eco_stop_delay` sont enregistrés dans la mémoire du poêle :
change-les à la main de temps en temps, pas depuis une automatisation qui les écrirait en boucle.

## Lien Wi-Fi

La passerelle vérifie le lien Wi-Fi avec le poêle toutes les 15 secondes et le publie
sur `mcz_gateway/wifi`. Ces entités restent disponibles quand le poêle ne l'est plus :
un lien perdu se voit dans Home Assistant.

| Entité | Contenu |
| :--- | :--- |
| **Stove Wi-Fi** | connecté ou non au point d'accès du poêle (attributs : interface, connexion, dernière réparation…) |
| **Wi-Fi signal** | niveau du signal en dBm |
| **Stove link** | `ok`, `released` (libéré), `wifi_down` (pas associé : poêle coupé au secteur ou hors de portée), `stove_unreachable` (associé, le poêle ne répond pas), `websocket_down` (le poêle répond, pas son websocket) |
| **Wi-Fi repairs** | nombre de réparations du lien par la passerelle |
| **Stove Wi-Fi link** (interrupteur) | éteint, il libère le Wi-Fi du poêle : la passerelle se déconnecte et ne parle plus au poêle jusqu'à ce qu'on le rallume |
| **Wi-Fi auto-reconnect** (interrupteur) | allumé : la passerelle répare seule un lien perdu ; éteint : ni la passerelle ni NetworkManager ne le reconnectent |
| **Reconnect Wi-Fi** (bouton) | se connecte tout de suite, même libéré ou sans reconnexion automatique |

Quand la reconnexion automatique est active et que le lien est coupé depuis 60 secondes,
la passerelle réactive la connexion ; si ça ne suffit pas, elle déconnecte d'abord
l'interface, puis éteint et rallume la radio Wi-Fi. L'attente entre deux essais grandit
jusqu'à 5 minutes, au cas où le poêle serait simplement éteint. Elle ne redémarre jamais la machine.

Les deux choix sont gardés dans le broker et réappliqués après un redémarrage ; rien
n'est écrit dans la connexion NetworkManager elle-même. Réglages : `[wifi]` dans
[config.example.toml](config.example.toml).

Les interrupteurs et le bouton demandent NetworkManager et la règle polkit installée
par `install.sh` ([scripts/50-mcz-gateway.rules](scripts/50-mcz-gateway.rules) :
l'utilisateur du service peut activer et déconnecter les connexions réseau et
allumer ou éteindre la radio Wi-Fi). En mode Docker, la passerelle surveille seulement le lien.

## Explorer le poêle

```bash
mcz-gateway probe read      # décode une trame d'informations, champ par champ
mcz-gateway probe watch     # affiche les champs qui changent : change un réglage et regarde
mcz-gateway probe listen    # affiche toutes les trames envoyées par le poêle
```

Ces outils ne font que lire. Détails dans [docs/protocol.md](docs/protocol.md).

## Dépannage

- `journalctl -u mcz-gateway -f` : journal de la passerelle.
- `ping 192.168.120.1` : le poêle répond-il ? Sinon, `sudo scripts/setup-stove-wifi.sh`.
- `ip route` : la route `default` doit passer par l'Ethernet (`eth0`), pas par le Wi-Fi du poêle.
- `Wi-Fi ...: monitoring only` dans les journaux : la règle polkit manque (relance `sudo ./install.sh`)
  ou aucune connexion NetworkManager vers un réseau `MCZ-...` n'a été trouvée (renseigne `[wifi] connection`).
- Certains poêles n'acceptent peut-être qu'un client à la fois : ferme l'appli MCZ
  si la passerelle se reconnecte sans arrêt.

## Crédits

Cette passerelle existe grâce à la rétro-ingénierie partagée par deux projets :

- [Chibald/maestrogateway](https://github.com/Chibald/maestrogateway) (GPL-3.0) : le
  websocket local du poêle, les champs de la trame d'informations, les états du poêle
  et les commandes.
- [pvillmann/mcz-maestro-esphome](https://github.com/pvillmann/mcz-maestro-esphome)
  (GPL-3.0) : la trame des paramètres supplémentaires et l'écriture dans la base du
  poêle, utilisées ici pour l'hystérésis de redémarrage éco et le délai d'arrêt éco.

Assisté par IA.

## Avertissement

Ce logiciel est fourni « tel quel », sans aucune garantie, comme le prévoit la
[GPL-3.0](LICENSE) (articles 15 et 16). Il n'est ni affilié à MCZ, ni approuvé, ni
soutenu par MCZ. Le protocole utilisé n'est pas documenté par MCZ et peut varier
selon les modèles et les versions du logiciel du poêle.

**L'auteur n'est pas responsable de l'utilisation qui est faite de ce système**, ni
des dommages qu'il pourrait causer, directement ou indirectement : au poêle, au
logement, aux personnes ou aux biens. Tu pilotes un appareil de chauffage à
combustible : tu décides seul de l'usage que tu fais de cette passerelle et tu en
assumes l'entière responsabilité. Ne laisse jamais un poêle fonctionner sans les
mesures de sécurité exigées par sa notice et par la réglementation en vigueur.

## Licence

[GPL-3.0 ou ultérieure](LICENSE).
