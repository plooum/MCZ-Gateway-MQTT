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

## Ce que tu obtiens dans Home Assistant

Un appareil avec :

- un **thermostat** (climate) : température actuelle et cible, marche/arrêt,
  preset `eco`, activité (chauffe, allumage, en pause) ;
- des **interrupteurs** : marche, mode éco, mode automatique, chrono, mode silence, sons ;
- le **niveau de puissance** (1 à 5) ;
- des **réglages** : hystérésis de redémarrage éco (°C sous la consigne qui rallument le poêle après un arrêt éco) et délai d'arrêt éco ;
- des **capteurs** : températures ambiante, des fumées et de la carte mère, état,
  erreur, ventilateurs, heures de fonctionnement, heures avant
  entretien, nombre d'allumages.

La passerelle n'envoie que des commandes connues pour être sûres. Les commandes de
diagnostic (qui pilotent directement la vis, l'allumeur ou les ventilateurs) ne
sont jamais envoyées.

## Prérequis

- Une machine Linux avec **Ethernet et Wi-Fi** (un Raspberry Pi 3B ou plus récent
  suffit largement), à portée du Wi-Fi du poêle. Raspberry Pi OS Lite 64 bits est
  conseillé.
- NetworkManager (par défaut sur Raspberry Pi OS) pour rejoindre le Wi-Fi du poêle.
- Python 3.11 ou plus récent.
- Un broker MQTT, par exemple le module complémentaire Mosquitto de Home Assistant,
  et l'intégration MQTT dans Home Assistant.
- Le nom (`MCZ-…`) et la clé du Wi-Fi du poêle, sur son module Wi-Fi ou dans sa notice.

## Installation

Sur le Raspberry Pi (relié à ton réseau en Ethernet) :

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

### Mise à jour

```bash
cd MCZ-Gateway-MQTT && git pull && sudo ./install.sh
```

La configuration est conservée.

### Désinstallation

```bash
sudo ./uninstall.sh            # garde /etc/mcz-gateway
sudo ./uninstall.sh --purge    # supprime aussi la configuration et l'utilisateur du service
```

### Docker

```bash
docker build -t mcz-gateway .
docker run -d --name mcz-gateway --restart unless-stopped --network host \
  -v /etc/mcz-gateway/config.toml:/etc/mcz-gateway/config.toml:ro mcz-gateway
```

La machine hôte doit elle-même être connectée au Wi-Fi du poêle.

## Configuration

`/etc/mcz-gateway/config.toml`, voir [config.example.toml](config.example.toml).
Redémarre le service après une modification : `sudo systemctl restart mcz-gateway`.

## Topics MQTT

Avec `base_topic = "mcz_gateway"` (valeur par défaut) :

| Topic | Contenu |
| :--- | :--- |
| `mcz_gateway/status` | `online` / `offline` (passerelle, retenu, dernière volonté) |
| `mcz_gateway/stove` | `online` / `offline` (lien websocket avec le poêle, retenu) |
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

Les commandes sont ignorées tant que le poêle n'est pas connecté.

`eco_stop_hysteresis` et `eco_stop_delay` sont enregistrés dans la mémoire du poêle :
change-les à la main de temps en temps, pas depuis une automatisation qui les écrirait en boucle.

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
- Certains poêles n'acceptent peut-être qu'un client à la fois : ferme l'appli MCZ
  si la passerelle se reconnecte sans arrêt.

## Crédits et licence

Connaissance du protocole issue de [Chibald/maestrogateway](https://github.com/Chibald/maestrogateway).
Ce projet a été écrit par une IA (Claude, Anthropic) et relu par son propriétaire.

GPL-3.0 ou ultérieure. Sans lien avec MCZ. À utiliser à tes risques : tu pilotes
un appareil de chauffage.
