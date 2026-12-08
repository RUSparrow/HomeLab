import os, re, stat, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import baitguard as bg  # noqa: E402


class PlantTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        if os.geteuid() == 0:
            os.chown(self.home, 1000, 1000)
        self.baits = bg.load_baits(HERE / "baits.toml")

    def test_loads_all_baits_from_config(self):
        kinds = {b.kind for b in self.baits}
        self.assertEqual(kinds, {"ssh_key", "aws", "gcloud", "wallet_seed", "env", "firefox_logins", "bitwarden"})

    def test_plant_creates_every_bait_with_mode_600(self):
        created = bg.plant(self.baits, self.home)
        self.assertEqual(len(created), len(self.baits))
        for b in self.baits:
            p = Path(bg.resolve(b, self.home))
            self.assertTrue(p.is_file(), p)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertGreater(p.stat().st_size, 20)

    def test_second_plant_changes_nothing(self):
        bg.plant(self.baits, self.home)
        before = {b.path: Path(bg.resolve(b, self.home)).read_bytes() for b in self.baits}
        self.assertEqual(bg.plant(self.baits, self.home), [])
        after = {b.path: Path(bg.resolve(b, self.home)).read_bytes() for b in self.baits}
        self.assertEqual(before, after)

    def test_aws_bait_looks_real(self):
        text = bg.render("aws").decode()
        self.assertRegex(text, r"aws_access_key_id = AKIA[A-Z0-9]{16}")

    def test_content_is_random_per_install(self):
        self.assertNotEqual(bg.render("wallet_seed"), bg.render("wallet_seed"))

    def test_cli_plant(self):
        self.assertEqual(bg.main(["plant", "--home", self.home]), 0)
        self.assertTrue(Path(self.home, ".aws/credentials").is_file())


if __name__ == "__main__":
    unittest.main()
