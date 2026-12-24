import os
import tempfile
from unittest.mock import patch

from lutris import settings
from lutris.database import games as games_db
from lutris.migrations import redream_to_flycast
from lutris.util.test_config import setup_test_environment
from lutris.util.yaml import read_yaml_from_file, write_yaml_to_file
from tests._test_pga import DatabaseTester

setup_test_environment()

ROM = "/roms/shenmue.chd"


class RedreamToFlycastTest(DatabaseTester):
    def setUp(self):
        super().setUp()
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        self.config_dir = config_dir.name
        patcher = patch.object(settings, "GAME_CONFIG_DIR", self.config_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_game(self, name, runner, config):
        configpath = name.lower() + "-1"
        write_yaml_to_file(config, filepath=os.path.join(self.config_dir, configpath + ".yml"))
        return games_db.add_game(name=name, runner=runner, configpath=configpath, installed=1)

    def read_config(self, game_id):
        game = games_db.get_game_by_field(game_id, "id")
        return game["runner"], read_yaml_from_file(os.path.join(self.config_dir, game["configpath"] + ".yml"))

    def test_redream_games_use_the_flycast_core(self):
        game_id = self.add_game("Shenmue", "redream", {"game": {"main_file": ROM}, "redream": {"fs": True}})
        redream_to_flycast.migrate()
        runner, config = self.read_config(game_id)
        self.assertEqual(runner, "libretro")
        self.assertEqual(config, {"game": {"main_file": ROM, "core": "flycast"}})

    def test_other_games_are_left_alone(self):
        config = {"game": {"main_file": ROM, "core": "mgba"}}
        game_id = self.add_game("Other", "libretro", config)
        redream_to_flycast.migrate()
        self.assertEqual(self.read_config(game_id), ("libretro", config))

    def test_game_without_a_config_is_migrated(self):
        game_id = games_db.add_game(name="Bare", runner="redream")
        redream_to_flycast.migrate()
        self.assertEqual(games_db.get_game_by_field(game_id, "id")["runner"], "libretro")

    def write_config(self, name, text):
        configpath = name.lower() + "-1"
        with open(os.path.join(self.config_dir, configpath + ".yml"), "w", encoding="utf-8") as config_file:
            config_file.write(text)
        return games_db.add_game(name=name, runner="redream", configpath=configpath, installed=1)

    def test_broken_configs_are_skipped_and_kept(self):
        """A config that can't be migrated must not stop Lutris from starting."""
        texts = {
            "Empty": "game:\n",
            "List": "- a\n",
            "Unsafe": "game: !!python/tuple [1, 2]\n",
            "Unparsable": "game: {main_file: /roms/a.chd\n",
        }
        game_ids = {name: self.write_config(name, text) for name, text in texts.items()}
        good_id = self.add_game("Shenmue", "redream", {"game": {"main_file": ROM}})
        redream_to_flycast.migrate()
        for name, text in texts.items():
            game = games_db.get_game_by_field(game_ids[name], "id")
            with open(os.path.join(self.config_dir, game["configpath"] + ".yml"), encoding="utf-8") as config_file:
                self.assertEqual(config_file.read(), text, name)
        self.assertEqual(self.read_config(good_id), ("libretro", {"game": {"main_file": ROM, "core": "flycast"}}))
