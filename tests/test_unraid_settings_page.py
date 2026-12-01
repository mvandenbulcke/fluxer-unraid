from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "unraid-plugin/Fluxer.page"
CONTROL = ROOT / "unraid-plugin/include/control.php"
DOCS_URL = "https://github.com/mvandenbulcke/fluxer-unraid/blob/main/docs/"


def github_anchor(heading):
    return re.sub(r"[^a-z0-9 -]", "", heading.strip().lower()).replace(" ", "-")


class UnraidSettingsPageTests(unittest.TestCase):
    def setUp(self):
        self.page = PAGE.read_text()
        self.script = self.page.split("<script>", 1)[1]

    def test_page_loads_no_external_scripts_or_styles(self):
        self.assertNotRegex(self.page, r"<script[^>]*\bsrc=")
        self.assertNotRegex(self.page, r"<link\b")
        self.assertNotIn("@import", self.page)

    def test_section_titles_are_headings(self):
        tables = re.findall(r"<table\b[^>]*>.*?</table>", self.page)
        self.assertEqual(len(tables), 8)
        for table in tables:
            with self.subTest(table=table):
                self.assertIn('<table class="unraid" role="presentation">', table)
                self.assertIn('<td role="heading" aria-level="3">', table)

    def test_busy_state_uses_structured_fields(self):
        # The page and controller must not depend on the wording of the status text.
        self.assertNotIn("Operation in progress", self.script)
        self.assertIn("data.pending === true", self.script)
        control = CONTROL.read_text()
        self.assertIn("'pending' => statusPending($actionInfo, $upgrade, $restore),", control)
        self.assertNotRegex(control, r"strpos\(\$text")

    def test_start_and_stop_results_show_fixed_messages_with_the_log_path(self):
        self.assertIn("var logPath = '/var/log/fluxer-unraid.log';", self.script)
        self.assertIn("if (info.state === 'failed') { value += ' Details are in ' + logPath + '.'; }", self.script)
        self.assertIn("'The controller did not report a result. Refresh the status and check ' + logPath + '.'", self.script)
        self.assertIn("tracked.action === 'start' || tracked.action === 'stop' ? action : data[tracked.action]", self.script)

    def test_a_refused_start_hides_the_previous_result(self):
        # The check refuses a Start before it runs. The line below the buttons must not show an older result.
        self.assertIn("if (action === 'start' && lastAction.state !== 'running') {", self.script)
        self.assertIn("hiddenAction = actionKey(lastAction);", self.script)
        self.assertIn("if (hiddenAction !== null && actionKey(info) !== hiddenAction) { hiddenAction = null; }", self.script)
        self.assertIn("if (labels[info.action] && info.state !== 'idle' && hiddenAction === null) {", self.script)

    def test_times_use_the_local_time_formatter(self):
        for expression in ("localTime(backup.created_at)", "localTime(project.created_at)"):
            self.assertIn(expression, self.script)
        self.assertNotRegex(self.script, r"\+\s*(backup|project)\.created_at")
        self.assertNotRegex(self.script, r"text\((backup|project)\.created_at\)\)")

    def test_each_action_reports_next_to_its_control(self):
        for identifier in ("fluxer-action-feedback", "fluxer-upgrade-feedback", "fluxer-restore-feedback", "fluxer-setup-token-feedback"):
            self.assertRegex(self.page, rf'<p id="{identifier}" class="fluxer-feedback" role="status"></p>')
        for form in ("fluxer-tokens", "fluxer-auto-upgrade", "fluxer-retention"):
            with self.subTest(form=form):
                body = re.search(rf'<form id="{form}".*?</form>', self.page, re.DOTALL).group(0)
                self.assertIn('class="fluxer-feedback" role="status"', body)
        self.assertNotRegex(self.page, r'<pre id="fluxer-status"[^>]*aria-live')

    def test_every_guide_named_in_messages_has_a_page_link(self):
        sources = [*sorted((ROOT / "unraid-plugin/scripts").iterdir()), CONTROL]
        guides = set()
        for source in sources:
            guides.update(match.lower() for match in re.findall(r"(?:manual upgrade|manual restore|recovery) guide", source.read_text()))
        self.assertTrue(guides)
        links = {label.lower() for label in re.findall(r'<a href="[^"]+"[^>]*>([^<]+)</a>', self.page)}
        for guide in sorted(guides):
            with self.subTest(guide=guide):
                self.assertIn(guide, links)

    def test_setup_message_names_start_before_the_tunnel_route(self):
        # Cloudflare can ask for a connected connector before it accepts a route. Start runs the connector.
        message = re.search(r"'(Setup saved\.[^']*)'", CONTROL.read_text()).group(1)
        self.assertLess(message.index("Start Fluxer"), message.index("Cloudflare Tunnel route"))
        self.assertIn('<td role="heading" aria-level="3">Cloudflare Tunnel route</td>', self.page)

    def test_documentation_links_point_to_existing_sections(self):
        links = re.findall(rf'href="{re.escape(DOCS_URL)}([^"#]+)(?:#([^"]+))?"', self.page)
        self.assertGreaterEqual(len(links), 3)
        for name, anchor in links:
            with self.subTest(link=f"{name}#{anchor}"):
                document = ROOT / "docs" / name
                self.assertTrue(document.is_file())
                if anchor:
                    headings = re.findall(r"^#+\s+(.+)$", document.read_text(), re.MULTILINE)
                    self.assertIn(anchor, {github_anchor(heading) for heading in headings})


if __name__ == "__main__":
    unittest.main()
