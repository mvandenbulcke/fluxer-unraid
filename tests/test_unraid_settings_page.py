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
        self.assertEqual(len(tables), 14)
        for table in tables:
            with self.subTest(table=table):
                self.assertIn('<table class="unraid" role="presentation">', table)
                self.assertIn('<td role="heading" aria-level="3">', table)

    def test_busy_state_uses_structured_fields(self):
        # The page and controller must not depend on the wording of the status text.
        self.assertNotIn("Operation in progress", self.script)
        self.assertIn("data.pending === true", self.script)
        control = CONTROL.read_text()
        self.assertIn("'pending' => statusPending($actionInfo, $upgrade ?? [], $restore ?? [], $container),", control)
        self.assertNotRegex(control, r"strpos\(\$text")

    def test_start_and_stop_results_show_fixed_messages_with_the_log_path(self):
        self.assertIn("var logPath = '/var/log/fluxer-unraid.log';", self.script)
        self.assertIn("if (info.state === 'failed') { value += ' Details are in ' + logPath + '.'; }", self.script)
        self.assertIn("'The controller did not report a result. Refresh the status and check ' + logPath + '.'", self.script)
        self.assertIn("var result = trackedResult(tracked.action, data, action);", self.script)
        self.assertIn("if (name === 'start' || name === 'stop') { return action; }", self.script)
        self.assertIn("if (name === 'upgrade' || name === 'restore') { return data[name] || {}; }", self.script)
        self.assertIn("return part('operation');", self.script)

    def test_a_request_that_the_lock_refused_reports_at_once(self):
        # The controller saves the refusal apart from operation.json, and container_info passes it on.
        self.assertIn("var refused = part('refused');", self.script)
        self.assertIn("} else if (tracked.id && refused.request_id === tracked.id) {", self.script)
        self.assertIn("showMessage(text(refused.message) || 'The controller did not run this request.', true, tracked.feedback);",
                      self.script)
        self.assertLess(self.script.index("refused.request_id === tracked.id"), self.script.index("Date.now() >= tracked.deadline"))

    def test_move_progress_names_each_step_in_words(self):
        move = (ROOT / "unraid-plugin/scripts/move.sh").read_text()
        run_move = re.search(r"\nrun_move\(\) \{\n(.*?)\n\}\n", move, re.DOTALL).group(1)
        phases = {"checking", *re.findall(r"operation_set_phase (\w+) ", run_move)}
        self.assertGreater(len(phases), 5)
        labels = re.search(r"var movePhases = \{(.*?)\};", self.script, re.DOTALL).group(1)
        self.assertEqual(set(re.findall(r"(\w+): '[A-Z][a-z]", labels)), phases)
        self.assertNotIn("text(operation.phase) || 'Starting'", self.script)
        self.assertIn("!phase ? 'Waiting to start'", self.script)
        # Undo after a stopped move also shows here, and its phases stopping and starting mean other steps.
        self.assertIn("var named = operation.operation === 'move' && Object.prototype.hasOwnProperty.call(movePhases, phase);",
                      self.script)
        self.assertIn("named ? movePhases[phase] : text(operation.message) || 'Running'", self.script)
        undo = re.search(r"\nmove_undo\(\) \{\n(.*?)\n\}\n", move, re.DOTALL).group(1)
        self.assertIn("operation_set_phase stopping 'Stopping Fluxer in the single container.'", undo)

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
        for identifier in ("fluxer-action-feedback", "fluxer-upgrade-feedback", "fluxer-restore-feedback", "fluxer-setup-token-feedback",
                           "fluxer-release-feedback", "fluxer-backup-now-feedback", "fluxer-backup-restore-feedback",
                           "fluxer-move-check-feedback", "fluxer-move-feedback", "fluxer-move-finish-feedback",
                           "fluxer-move-interrupted-feedback"):
            self.assertRegex(self.page, rf'<p id="{identifier}" class="fluxer-feedback" role="status"></p>')
            self.assertIn(f"'{identifier}'", self.script)
        for form in ("fluxer-configure", "fluxer-tokens", "fluxer-auto-upgrade", "fluxer-retention", "fluxer-backup-settings"):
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


    def section(self, identifier):
        """Returns a section element with its nested elements of the same tag."""
        start = re.search(rf'<(div|form) id="{identifier}"[^>]*>', self.page)
        tag, depth = start.group(1), 0
        for match in re.finditer(rf"<(/?){tag}\b", self.page[start.start():]):
            depth += -1 if match.group(1) else 1
            if depth == 0:
                return self.page[start.start():start.start() + match.end()]
        self.fail(f"{identifier} is not closed")

    def test_sections_follow_the_layout(self):
        body = re.search(r"var layoutSections = \{(.*?)\};", self.script, re.DOTALL).group(1)
        sections = {name: re.findall(r"'(\w+)'", layouts) for name, layouts in re.findall(r"'([\w-]+)': \[([^\]]*)\]", body)}
        self.assertEqual(sections, {
            "fluxer-configure": ["none"],
            "fluxer-move-progress": ["moving"],
            "fluxer-move-interrupted": ["move_interrupted"],
            "fluxer-move-finish": ["moved"],
            "fluxer-tunnel-route": ["classic", "container", "moved"],
            "fluxer-tokens": ["classic", "container", "moved"],
            "fluxer-move": ["classic"],
            "fluxer-release": ["container", "moved"],
            "fluxer-upgrade": ["classic"],
            "fluxer-auto-upgrade": ["classic", "container", "moved"],
            "fluxer-backups": ["container", "moved"],
            "fluxer-restore": ["classic"],
            "fluxer-retention": ["classic"],
            "fluxer-setup-token-section": ["classic", "container", "moved"],
        })
        for identifier in sections:
            with self.subTest(section=identifier):
                # Every section waits hidden for the first status, so a page never shows controls for the wrong layout.
                self.assertRegex(self.page, rf'<(?:div|form) id="{identifier}"[^>]* hidden>')
        self.assertIn("document.getElementById(id).hidden = !sectionVisible(id);", self.script)
        self.assertIn("layout = ['none', 'classic', 'container', 'moving', 'moved', 'move_interrupted'].indexOf(data.layout) !== -1", self.script)
        self.assertIn("document.getElementById('fluxer-layout-error').hidden = layout !== 'unavailable';", self.script)
        # The old containers can need recovery before any settings exist.
        self.assertIn("case 'fluxer-configure': return inLayout(id) && arrayStarted && !recovery;", self.script)
        self.assertIn("var leftOver = layout === 'none';", self.script)

    def test_setup_form_asks_for_the_single_container_settings(self):
        form = self.section("fluxer-configure")
        self.assertEqual(re.findall(r'<input id="[\w-]+" name="(\w+)"', form), ["domain", "data_folder", "nas_ip", "tunnel_token"])
        for label in ("Instance domain:", "Data folder:", "NAS LAN address:", "Cloudflare Tunnel token:"):
            self.assertIn(label, form)
        self.assertNotIn("email", form.lower())
        self.assertNotIn("dns", form.lower())
        self.assertIn('list="fluxer-pools"', form)
        self.assertIn("<p>Use a pool, such as an SSD. An array disk works but is slower. /mnt/user is not supported.</p>", form)
        self.assertIn('<datalist id="fluxer-pools"></datalist>', self.page)
        self.assertIn("option.value = '/mnt/' + pool + '/appdata/fluxer-data';", self.script)
        self.assertIn("if (suggested && !setupFolderEdited && !setupFolder.value) { setupFolder.value = suggested; }", self.script)

    def test_dns_token_stays_only_in_the_classic_token_form(self):
        self.assertEqual(self.page.count('name="dns_token"'), 1)
        self.assertIn('name="dns_token"', self.section("fluxer-tokens"))
        self.assertIn("savedDns.disabled = !classic;", self.script)
        self.assertIn("document.getElementById('fluxer-saved-dns-row').hidden = !classic;", self.script)

    def test_tunnel_route_follows_the_layout(self):
        self.assertIn("document.getElementById('fluxer-route-service').textContent = classic ? 'HTTPS' : text(route.service) || 'HTTP';", self.script)
        self.assertIn("document.getElementById('fluxer-route-url').textContent = classic ? 'traefik:443' : text(route.url) || 'fluxer:8080';", self.script)
        self.assertIn("document.getElementById('fluxer-route-origin-row').hidden = !classic;", self.script)

    def test_retention_text_names_the_default(self):
        self.assertIn("The default is 30 days. Use 0 to keep every backup.", self.section("fluxer-retention"))

    def test_destructive_actions_ask_first(self):
        for action in ("upgrade", "restore", "release_upgrade", "backup_restore", "move", "move_finish", "move_undo"):
            with self.subTest(action=action):
                self.assertRegex(self.script, rf"if \(window\.confirm\(prompt\)\) \{{ operate\('{action}'")
        self.assertRegex(self.script, r"(?s)'Undo the move\?.*Anything posted after the move is gone\. ")
        self.assertIn("Anything posted after this backup is gone.", self.script)

    def test_move_waits_for_a_ready_check_of_the_same_folder(self):
        self.assertIn(
            "return moveCheck !== null && moveCheck.ready === true && moveCheckFolder === folder && moveCheck.data_folder === folder;",
            self.script,
        )
        self.assertIn("moveButton.disabled = busy || !classic || !ready || !moveReady(folder);", self.script)
        self.assertIn("if (busy || !classic || !moveReady(folder)) { return; }", self.script)
        self.assertIn("if (moveCheck !== null && moveFolder.value.trim() !== moveCheckFolder) { setMoveCheck('', null); }", self.script)
        result = self.section("fluxer-move")
        for identifier in ("fluxer-move-problems", "fluxer-move-notes", "fluxer-move-space", "fluxer-move-copied", "fluxer-move-left-out"):
            self.assertIn(f'id="{identifier}"', result)

    def test_page_requests_only_known_actions(self):
        control = CONTROL.read_text()
        actions = set(re.findall(r"\b(?:request|operate)\('(\w+)'", self.script))
        actions |= set(re.findall(r"\bsave\(event\.currentTarget, '(\w+)'\)", self.script))
        self.assertEqual(actions, {
            "status", "setup_token", "start", "stop", "upgrade", "restore", "release_upgrade", "backup_now", "backup_restore",
            "move_check", "move", "move_finish", "move_undo", "configure", "save_tokens", "retention_set", "auto_upgrade_set",
            "backup_settings",
        })
        lib = (ROOT / "unraid-plugin/include/lib.php").read_text()
        listed = re.search(r"function fluxerActions\(\): array\n\{\n\s*return \[(.*?)\];", lib, re.DOTALL).group(1)
        self.assertEqual(actions, set(re.findall(r"'(\w+)'", listed)))
        self.assertIn("fluxerActions()", control)

    def test_page_writes_data_as_text_only(self):
        self.assertNotRegex(self.script, r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write)\b")
        self.assertNotRegex(self.script, r"\beval\(|new Function\(")

    def test_container_times_use_the_local_time_formatter(self):
        for expression in ("localTime(operation.started_at)", "localTime(move.moved_at)",
                           "localTime(info.state === 'running' ? info.started_at : info.finished_at || info.started_at)"):
            self.assertIn(expression, self.script)
        self.assertNotRegex(self.script, r"\+\s*(?:info|operation|move|check)\.(?:started_at|finished_at|moved_at)")

    def test_user_text_uses_no_em_dashes(self):
        self.assertNotIn("—", self.page)


if __name__ == "__main__":
    unittest.main()
