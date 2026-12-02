from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "unraid-plugin/scripts/redact.sh"


class RedactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def redact(self, text, *files):
        result = subprocess.run(
            ["bash", "-c", 'source "$1"; shift; redact_output "$@"', "redact", str(LIBRARY), *map(str, files)],
            input=text, capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def test_hides_secret_settings_and_keeps_the_others(self):
        env = self.base / ".env"
        env.write_text(
            "FLUXER_DOMAIN=chat.example.com\n"
            "POSTGRES_PASSWORD='0123456789abcdef'\n"
            'export FLUXER_SMTP_TOKEN="token-value-1"\n'
            "FLUXER_ADMIN_SECRET_KEY_BASE = spaced-secret-value \n"
            "LIVEKIT_API_KEY=fluxer\n"
            "# FLUXER_OLD_SECRET=commented-secret\n")
        output = self.redact(
            "host chat.example.com\npassword 0123456789abcdef\ntoken token-value-1\nbase spaced-secret-value\n"
            "image ghcr.io/fluxerapp/fluxer\nold commented-secret\n", env)
        self.assertEqual(output, "host chat.example.com\npassword [hidden]\ntoken [hidden]\nbase [hidden]\n"
                                 "image ghcr.io/fluxerapp/fluxer\nold commented-secret\n")

    def test_hides_the_whole_content_of_a_secret_file(self):
        token = self.base / "cloudflare-tunnel-token"
        token.write_text("eyJhIjoiYmMiLCJ0IjoiZGVmIn0=\n")
        self.assertEqual(self.redact("cloudflared --token eyJhIjoiYmMiLCJ0IjoiZGVmIn0= failed\n", token),
                         "cloudflared --token [hidden] failed\n")

    def test_longer_values_go_first_and_equal_lengths_all_go(self):
        env = self.base / "fluxer.env"
        env.write_text("A_SECRET=abcdefgh\nB_SECRET=abcdefgh-ijkl\nC_SECRET=zyxwvuts\n")
        self.assertEqual(self.redact("abcdefgh-ijkl abcdefgh zyxwvuts\n", env), "[hidden] [hidden] [hidden]\n")

    def test_short_values_missing_files_and_the_last_line_without_a_newline(self):
        env = self.base / "secrets.env"
        env.write_text("SHORT_KEY=abc1234\nLONG_KEY=abcdefghij")
        self.assertEqual(self.redact("abc1234 abcdefghij", env, self.base / "missing"), "abc1234 [hidden]\n")
        self.assertEqual(self.redact("nothing to hide\n"), "nothing to hide\n")


if __name__ == "__main__":
    unittest.main()
