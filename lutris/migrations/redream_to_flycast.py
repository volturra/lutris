"""Migrate Redream games to the Flycast libretro core; the Redream runner was removed."""

import os

from lutris import settings
from lutris.database.games import get_games_by_runner, update_existing
from lutris.util.log import logger
from lutris.util.yaml import read_yaml_from_file, write_yaml_to_file

REDREAM_RUNNER = "redream"
LIBRETRO_RUNNER = "libretro"
FLYCAST_CORE = "flycast"


def migrate():
    """Run migration"""
    for pga_game in get_games_by_runner(REDREAM_RUNNER):
        logger.info("Migrating %s from Redream to the Flycast libretro core", pga_game["name"])
        try:
            _migrate_game(pga_game)
        except Exception as ex:
            # The migration runs at startup, and only once: a game that can't be migrated
            # must not keep Lutris from starting. It is left untouched for the user to fix.
            logger.error("Could not migrate %s to the Flycast core: %s", pga_game["name"], ex)


def _migrate_game(pga_game):
    if pga_game["configpath"]:
        config_path = os.path.join(settings.GAME_CONFIG_DIR, pga_game["configpath"] + ".yml")
        config = read_yaml_from_file(config_path)
        if not config and os.path.isfile(config_path) and os.path.getsize(config_path):
            raise ValueError("the configuration file %s could not be read" % config_path)
        if not isinstance(config, dict) or not isinstance(config.setdefault("game", {}), dict):
            raise ValueError("the configuration file %s is not a valid game configuration" % config_path)
        # Redream's options have no equivalent in the libretro runner
        config.pop(REDREAM_RUNNER, None)
        config["game"]["core"] = FLYCAST_CORE
        write_yaml_to_file(config, filepath=config_path)
    update_existing(id=pga_game["id"], runner=LIBRETRO_RUNNER)
