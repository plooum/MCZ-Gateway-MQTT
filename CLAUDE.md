# CLAUDE.md

Consignes pour Claude Code dans ce dépôt.

## Le projet

Passerelle locale entre un poêle à pellets MCZ Maestro (websocket `ws://192.168.120.1:81`
sur le point d'accès Wi-Fi du poêle) et un broker MQTT, avec la découverte MQTT de
Home Assistant. Python ≥ 3.11, asyncio, `websockets` + `aiomqtt`.

- [src/mcz_gateway/protocol.py](src/mcz_gateway/protocol.py) : décodage des trames et encodage des commandes (pur, testé).
- [src/mcz_gateway/stove.py](src/mcz_gateway/stove.py) : connexion websocket, sondage, file de commandes, reconnexion.
- [src/mcz_gateway/gateway.py](src/mcz_gateway/gateway.py) : pont MQTT.
- [src/mcz_gateway/wifi.py](src/mcz_gateway/wifi.py) : surveillance et réparation du lien Wi-Fi avec le poêle (lecture dans `/proc` et `/sys`, contrôle par `nmcli` grâce à la règle polkit [scripts/50-mcz-gateway.rules](scripts/50-mcz-gateway.rules) ; jamais de modification du profil NetworkManager, jamais de redémarrage de la machine).
- [src/mcz_gateway/discovery.py](src/mcz_gateway/discovery.py) : entités Home Assistant.
- [src/mcz_gateway/__main__.py](src/mcz_gateway/__main__.py) : commandes `run` et `probe` (lecture seule).
- [install.sh](install.sh), [uninstall.sh](uninstall.sh), [scripts/](scripts/) : installation clé en main (venv dans `/opt/mcz-gateway`, configuration `/etc/mcz-gateway/config.toml`, service systemd).
- [docs/protocol.md](docs/protocol.md) : ce qu'on sait du protocole, écarts avec maestrogateway, questions ouvertes.

## Commandes

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/pytest -q
```

## Sécurité du poêle

- On n'envoie au poêle **que** des commandes de `COMMANDS` (protocol.py), avec vérification des bornes. Jamais de `C|Diagnostica|…`, jamais de commande dont l'effet n'a pas été vérifié sur un vrai poêle.
- L'exploration passe par `mcz-gateway probe` : lectures seulement (`C|Recupero…`).
- Les réglages de la base du poêle (`C|WriteBancaDati`, `DATABASE_COMMANDS`) sont probablement en mémoire permanente : jamais d'écriture répétée ni automatique ; tester une nouvelle cellule avec le propriétaire, en relisant la trame `03` et l'appli MCZ.
- Le poêle répond mal aux pings websocket (pong masqué) : laisser `ping_interval=None`.

## Conventions

- Code, commentaires, textes affichés et README.md / docs en anglais ; README.fr.md en français, mis à jour dans la même PR que README.md.
- Ce fichier, les messages de commit, titres et descriptions de PR, notes de release : en français.
- Toute modification passe par une branche `feature/<nom>` et une PR, fusionnée (squash) seulement après l'approbation du propriétaire.
- Tags `V<major>.<minor>.<patch>` ; la version du paquet est `__version__` dans `src/mcz_gateway/__init__.py`.
