# Publish the Unraid plugin

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

The public source repository is [mvandenbulcke/fluxer-unraid](https://github.com/mvandenbulcke/fluxer-unraid). This unofficial beta plugin supports Unraid 7 only.

Community Applications received the submission on November 3, 2026. Its status is **submitted**, pending manual review. The repository has no approved Apps listing yet. GitHub releases distribute the beta through **Plugins > Install Plugin**. A GitHub release does not create an Unraid Apps entry.

Beta `2026.11.03.5` installed on Unraid 7.3.4. The Settings page and 21 container health checks passed. The public HTTPS setup wizard loads. Instance discovery, API health, app readiness, and the Gateway WebSocket handshake passed. The operator reported successful voice and video calls. Text chat remains unconfirmed after a possible desktop delay. Certificate renewal through the VPN alone remains untested.

## Package version

Beta `2026.11.03.6` is public. It adds documentation, package checks, and catalog metadata. [CHANGELOG.md](CHANGELOG.md) records those changes. It keeps the runtime behavior from beta `2026.11.03.5`. The management update installed on Unraid 7.3.4. Its Settings page and 21 container health checks passed. Release builds and Apps submission use the steps below. The GitHub release page records the current public version.

## Prepare a Fluxer upgrade

1. Get the target Compose archive from Fluxer. Check its SHA256 against the release asset metadata.
2. Update the upstream deployment files and `UPSTREAM.json`. Keep the local overrides separate.
3. In `unraid-plugin/upgrade.tsv`, put the source and target releases on the first line, separated by a tab.
4. List each deployment path, source SHA256, and target SHA256, separated by tabs. Use the files from the shipped source release to get its checksums.
5. Test the upgrade and backup recovery on a separate Unraid system before publishing.

The builder checks the target files against the manifest. The guided upgrade checks the installed files before it stops the stack. If the layout or source release needs manual steps, document those steps before publishing.

## Change the managed ingress file

The plugin manages `compose.ingress.yml` in each project. **Start Fluxer** replaces a project file whose SHA256 is in `unraid-plugin/managed-ingress.txt` with the bundled file. It stops for a manual merge on any other change. The guided upgrade accepts the source file, a listed file, or the bundled file. If a listed file has another Compose layout, the upgrade asks for **Start Fluxer** first.

1. Before you change `compose.ingress.yml`, add the SHA256 of the shipped file to `unraid-plugin/managed-ingress.txt`. Put one checksum on each line.
2. In `unraid-plugin/upgrade.tsv`, keep the shipped checksum as the source and use the new file for the target. The builder fails when the source checksum is missing from the managed list.
3. Run the package tests. They check every committed version of `compose.ingress.yml` against the list.

## Beta release

1. Add the matching `## YYYY.MM.DD.N` section to [CHANGELOG.md](CHANGELOG.md) before a release build or tag. Set `DEFAULT_VERSION` in `tools/build-unraid-plugin.py` to the same version.
2. Run the checks in [CONTRIBUTING.md](CONTRIBUTING.md) for the final commit. Use the intended version for the package build:

   ```text
   python3 tools/build-unraid-plugin.py --version YYYY.MM.DD.N --repository mvandenbulcke/fluxer-unraid
   ```

   Replace `YYYY.MM.DD.N` with a new version, with `N` from 1 to 9. Unraid compares plugin versions as text, so `2026.11.03.10` would sort before `2026.11.03.9`. Use the next date for more releases.
3. Complete the package review below.
4. Push the tested commit to `main`. Then push a new `vYYYY.MM.DD.N` tag for that commit. The version must match the package build and changelog entry.
5. Download the release artifacts. Check their SHA256 checksums before installation.

The manifest uses the changelog section for the exact package version as its release notes. A release build also includes the sections of unpublished versions after the latest release. The release workflow runs the required checks on Ubuntu 24.04 and the latest Ubuntu. It refuses a tag that is not on `main` or a version that does not sort after the latest release. It builds three artifacts: the versioned archive, `fluxer.plg`, and `SHA256SUMS`. Only the final publish job can write to the repository. The manifest downloads that exact archive. The stable install URL points to the latest release manifest:

```text
https://github.com/mvandenbulcke/fluxer-unraid/releases/latest/download/fluxer.plg
```

GitHub excludes prereleases from this URL. Beta releases therefore use the regular release channel. The package and Community Applications template must retain the unofficial beta label.

## Package review

- [ ] Archive paths remain inside `/usr/local/emhttp/plugins/fluxer`. Scripts are executable, and the package contains no instance data or credentials.
- [ ] The manifest version, archive URL, SHA256 checksum, supported Unraid version, and project links match the release.
- [ ] A separate Unraid 7 test system passes installation, plugin update, start, stop, Docker restart, and plugin removal checks.
- [ ] The update preserves application keys, tokens, and data. Custom ingress files remain unchanged, and the controller requests a manual merge.
- [ ] Test notes record public HTTPS checks, authenticated chat, voice, video, and certificate renewal results, including any incomplete checks.

Keep the beta label while tests remain incomplete. Record operator reports separately from checks that a maintainer completes.

## Community Applications submission

The owner authorized submission of this beta. Complete the package checks before the portal scan.

- Check `ca_profile.xml` and `templates/fluxer.xml` against the [repository XML rules](https://ca.unraid.net/submit/help/repository-xml).
- Keep `<PluginURL>` pointed at the public manifest. Include working support and project links.
- Keep the overview clear about Unraid 7, the Compose dependency, public web access, call ports, and the beta status.
- Review the submission terms and the recorded test limits before submission.
- Run **Validate**, then **Scan**, in the [submission portal](https://ca.unraid.net/submit).
- Review the listing preview before the final submission.

The submission portal requires manual review for plugins. A successful submission does not mean approval. The portal confirmed receipt on November 3, 2026. Its final scan found one plugin with no errors or warnings. GitHub Issues supplies the support link. No separate forum thread is required by the current field rules.

The [naming policy](https://unraid.net/policies) requires the trademark attribution in the public description and documentation. Keep that notice near the first Unraid reference.

## Support and maintenance

Use [GitHub Issues](https://github.com/mvandenbulcke/fluxer-unraid/issues) for package support. Request versions, reproduction steps, service health, and short redacted log excerpts. Never request `.env`, token files, setup keys, full Compose output, or Docker inspect output.

Installing a plugin package makes its bundled release available. Use **Upgrade Fluxer** to apply a supported release pair. See the [manual deployment guide](docs/manual-deployment.md#storage-and-updates) for other deployments.

Plugin removal keeps application data and containers. Stop Fluxer before removing its management plugin.
