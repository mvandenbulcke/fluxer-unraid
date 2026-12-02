<?php
declare(strict_types=1);

const FLUXER_PLUGIN = '/usr/local/emhttp/plugins/fluxer';
const FLUXER_PROJECT = '/mnt/user/appdata/fluxer';
const FLUXER_CONTAINER = '/mnt/user/appdata/fluxer-container';
const FLUXER_LOG = '/var/log/fluxer-unraid.log';
const FLUXER_UPGRADE_PENDING = FLUXER_PROJECT . '-upgrades/pending';

require __DIR__ . '/lib.php';

ini_set('display_errors', '0');
header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
header('Pragma: no-cache');

function reply(array $body, int $status = 200): never
{
    http_response_code($status);
    echo json_encode($body, JSON_INVALID_UTF8_SUBSTITUTE | JSON_UNESCAPED_SLASHES);
    exit;
}

if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
    header('Allow: POST');
    reply(['ok' => false, 'message' => 'This endpoint accepts POST requests only.'], 405);
}

$prepend = realpath('/usr/local/emhttp/webGui/include/local_prepend.php');
$included = array_filter(array_map('realpath', get_included_files()));
if (PHP_SAPI === 'cli' || !is_file('/etc/unraid-version') || $prepend === false || !in_array($prepend, $included, true)) {
    reply(['ok' => false, 'message' => 'This endpoint requires the Unraid web interface.'], 503);
}
// Unraid's auto-prepend validates CSRF before this file and removes the token.
if ((int) ($_SERVER['CONTENT_LENGTH'] ?? 0) > 32768) {
    reply(['ok' => false, 'message' => 'The request is too large.'], 413);
}

function field(string $name): string
{
    $value = $_POST[$name] ?? '';
    if (!is_string($value)) {
        reply(['ok' => false, 'message' => 'The request contains an invalid field.'], 400);
    }
    return trim($value);
}

// Returns the exit code, the end of the combined output for messages, and standard output for JSON.
function command(array $arguments, int $timeout = 30): array
{
    $descriptors = [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']];
    $process = proc_open($arguments, $descriptors, $pipes, FLUXER_PLUGIN, null, ['bypass_shell' => true]);
    if (!is_resource($process)) {
        return [1, 'The controller could not start.', ''];
    }
    fclose($pipes[0]);
    stream_set_blocking($pipes[1], false);
    stream_set_blocking($pipes[2], false);
    $deadline = microtime(true) + $timeout;
    $text = '';
    $stdout = '';
    $overflow = false;
    $exit = -1;
    // A long backup list is larger than the message limit. Standard output over 1 MiB is not read.
    $read = function () use ($pipes, &$text, &$stdout, &$overflow): void {
        $out = (string) stream_get_contents($pipes[1]);
        $text = substr($text . $out . stream_get_contents($pipes[2]), -32768);
        $overflow = $overflow || strlen($stdout) + strlen($out) > 1048576;
        $stdout = $overflow ? '' : $stdout . $out;
    };
    do {
        $read();
        $state = proc_get_status($process);
        if (!$state['running']) {
            $exit = $state['exitcode'];
            break;
        }
        if (microtime(true) >= $deadline) {
            proc_terminate($process);
            usleep(100000);
            $state = proc_get_status($process);
            if ($state['running']) {
                proc_terminate($process, 9);
            }
            $exit = 124;
            $text = "The controller did not respond within $timeout seconds.";
            $stdout = '';
            break;
        }
        usleep(50000);
    } while (true);
    if ($exit !== 124) {
        $read();
    }
    fclose($pipes[1]);
    fclose($pipes[2]);
    $closed = proc_close($process);
    return [$exit >= 0 ? $exit : $closed, trim(substr($text, -32768)), $stdout];
}

function helper(array $arguments, int $timeout = 30): array
{
    $path = FLUXER_PLUGIN . '/scripts/fluxerctl';
    if (!is_file($path) || !is_executable($path)) {
        return [1, 'The controller is not installed.', ''];
    }
    return command(array_merge([$path], $arguments), $timeout);
}

// Decodes the JSON that a successful controller call printed on standard output.
function helperJson(array $arguments, int $timeout = 30): mixed
{
    [$code, , $stdout] = helper($arguments, $timeout);
    return $code === 0 ? json_decode($stdout, true) : null;
}

function operationInfo(string $action): array
{
    return normaliseOperationInfo($action, helperJson([$action . '_info']));
}

function actionInfo(): array
{
    return normaliseActionInfo(helperJson(['action_info']));
}

function containerInfo(): array
{
    return normaliseContainerInfo(helperJson(['container_info']));
}

function retentionInfo(): ?array
{
    $info = helperJson(['retention_info']);
    $days = is_array($info) ? $info['days'] ?? null : null;
    return is_int($days) && $days >= 0 && $days <= 3650 ? ['days' => $days] : null;
}

function prerequisites(): array
{
    $docker = null;
    foreach (['/usr/bin/docker', '/usr/local/bin/docker', '/usr/local/sbin/docker'] as $path) {
        if (is_executable($path)) {
            $docker = $path;
            break;
        }
    }
    [$code, $version] = $docker !== null ? command([$docker, 'compose', 'version', '--short'], 5) : [null, ''];
    $compose = composeStatus($code, $version);
    $var = @parse_ini_file('/var/local/emhttp/var.ini', false, INI_SCANNER_RAW) ?: [];
    return [
        'compose' => $compose === 'ok',
        'compose_status' => $compose,
        'array_started' => ($var['mdState'] ?? '') === 'STARTED',
    ];
}

function requireReady(array $ready): void
{
    if ($ready['compose_status'] === 'outdated') {
        reply(['ok' => false, 'message' => 'Update Docker Compose to version 2.24.4 or newer.'], 409);
    }
    if (!$ready['compose']) {
        reply(['ok' => false, 'message' => 'Install Compose Manager Plus from Apps before you continue.'], 409);
    }
    if (!$ready['array_started']) {
        reply(['ok' => false, 'message' => 'Start the Unraid array before you continue.'], 409);
    }
}

function requireArrayStarted(string $message): void
{
    if (!prerequisites()['array_started']) {
        reply(['ok' => false, 'message' => $message], 409);
    }
}

function requireIdle(?array $container = null): void
{
    if (actionInfo()['locked'] || ($container['operation']['state'] ?? null) === 'running') {
        reply(['ok' => false, 'message' => FLUXER_BUSY], 409);
    }
}

function token(string $name, bool $required): string
{
    $value = field($name);
    $label = 'Cloudflare DNS token';
    if ($name === 'tunnel_token') {
        $value = tunnelTokenFromCommand($value);
        $label = 'Cloudflare Tunnel token';
    }
    $error = tokenError($label, $value, $required);
    if ($error !== null) {
        reply(['ok' => false, 'message' => $error], 400);
    }
    return $value;
}

// Saves the token files of a project under the controller lock, then writes the marker that Start reads.
function saveTokens(string $project, array $tokens, string $marker): void
{
    $directory = $project . '/secrets';
    if (is_link($project) || !is_dir($directory) || is_link($directory) || !is_dir(dirname($marker)) || is_link(dirname($marker))) {
        reply(['ok' => false, 'message' => 'The token folder is not available.'], 500);
    }
    umask(0077);
    $lock = @fopen('/var/lock/fluxer-unraid.lock', 'c');
    if ($lock === false || !flock($lock, LOCK_EX | LOCK_NB)) {
        if (is_resource($lock)) {
            fclose($lock);
        }
        reply(['ok' => false, 'message' => 'Operation in progress. Refresh the status before you save tokens.'], 409);
    }
    if ($project === FLUXER_PROJECT && (file_exists(FLUXER_UPGRADE_PENDING) || is_link(FLUXER_UPGRADE_PENDING))) {
        reply(['ok' => false, 'message' => 'Follow the recovery steps before you save tokens.'], 409);
    }
    $changed = false;
    foreach ($tokens as $name => $value) {
        if ($value === '') {
            continue;
        }
        $temporary = tempnam($directory, '.token-');
        if ($temporary === false) {
            reply(['ok' => false, 'message' => 'The token file could not be saved.'], 500);
        }
        $saved = file_put_contents($temporary, $value) === strlen($value) && chmod($temporary, 0600) && rename($temporary, $directory . '/' . $name);
        if (!$saved) {
            @unlink($temporary);
            reply(['ok' => false, 'message' => 'The token file could not be saved.'], 500);
        }
        $changed = true;
    }
    if ($changed) {
        if (is_link($marker) || file_put_contents($marker, "1\n", LOCK_EX) === false || !chmod($marker, 0600)) {
            reply(['ok' => false, 'message' => 'The token change could not be saved.'], 500);
        }
    }
    flock($lock, LOCK_UN);
    fclose($lock);
}

// Runs the move check. It reads the old data sizes, so it can take a few minutes.
function moveCheck(string $folder): array
{
    set_time_limit(300);
    [$code, $text, $stdout] = helper(['move_check', $folder], 180);
    $info = json_decode($stdout, true);
    if (!is_array($info)) {
        $message = $code !== 0 && $text !== '' ? $text : 'The move check did not return a result. Check /var/log/fluxer-unraid.log, then try again.';
        reply(['ok' => false, 'message' => $message], 409);
    }
    return normaliseMoveCheck($info, $code);
}

$action = field('action');
if (!in_array($action, fluxerActions(), true)) {
    reply(['ok' => false, 'message' => 'The requested action is not available.'], 400);
}
$container = containerInfo();
$layout = $container['layout'];
if ($action === 'status') {
    $ready = prerequisites();
    [$code, $text] = helper(['status']);
    $actionInfo = actionInfo();
    // The old containers can need a restore or recovery before any settings exist.
    $classic = in_array($layout, ['classic', 'none'], true);
    $upgrade = $classic ? operationInfo('upgrade') : null;
    $restore = $classic ? operationInfo('restore') : null;
    $domain = $layout === 'classic' ? savedValue('FLUXER_DOMAIN', FLUXER_PROJECT . '/.env') : null;
    reply([
        'ok' => true,
        'layout' => $layout,
        'configured' => !in_array($layout, ['none', 'unavailable'], true),
        'prerequisites' => $ready,
        'exit_code' => $code,
        'status' => $text,
        'pending' => statusPending($actionInfo, $upgrade ?? [], $restore ?? [], $container),
        'action' => $actionInfo,
        'upgrade' => $upgrade,
        'restore' => $restore,
        'retention' => $classic ? retentionInfo() : null,
        'auto_upgrade' => $container['auto_upgrade'],
        'container' => $container,
        'url' => instanceUrl($layout, $domain, $container),
    ]);
}

$refusal = layoutRefusal($action, $layout);
if ($refusal !== null) {
    reply(['ok' => false, 'message' => $refusal], 409);
}

if ($action === 'setup_token') {
    if ($layout === 'classic') {
        $value = savedValue('FLUXER_SETUP_TOKEN', FLUXER_PROJECT . '/.env');
    } else {
        [$code, $text, $stdout] = helper(['setup_token']);
        if ($code !== 0) {
            reply(['ok' => false, 'message' => $text !== '' ? $text : 'The setup token is not available.'], 409);
        }
        $value = trim(explode("\n", $stdout, 2)[0]);
    }
    if ($value === null || !preg_match('/^[A-Za-z0-9_-]{32,256}$/D', $value)) {
        reply(['ok' => false, 'message' => 'The setup token is not available.'], 409);
    }
    reply(['ok' => true, 'token' => $value]);
}

if ($action === 'configure') {
    $domain = strtolower(field('domain'));
    $folder = field('data_folder');
    $nas = field('nas_ip');
    if (!validDomain($domain)) {
        reply(['ok' => false, 'message' => 'Enter a domain without a scheme, port, or path.'], 400);
    }
    $error = dataFolderError($folder);
    if ($error !== null) {
        reply(['ok' => false, 'message' => $error], 400);
    }
    if (!validNasAddress($nas)) {
        reply(['ok' => false, 'message' => 'Enter the private IPv4 address of the NAS on your local network.'], 400);
    }
    $tunnel = token('tunnel_token', true);
    requireReady(prerequisites());
    if (file_exists(FLUXER_UPGRADE_PENDING) || is_link(FLUXER_UPGRADE_PENDING)) {
        reply(['ok' => false, 'message' => 'Follow the recovery steps before you save setup.'], 409);
    }
    [$code, $text] = helper(['setup', $domain, $folder, $nas], 60);
    if ($code !== 0) {
        reply(['ok' => false, 'message' => $text !== '' ? $text : 'The setup command failed.', 'exit_code' => $code], 409);
    }
    saveTokens(FLUXER_CONTAINER, ['cloudflare-tunnel-token' => $tunnel], FLUXER_CONTAINER . '/.unraid/tunnel-token-changed');
    reply(['ok' => true, 'message' => 'Setup saved. Select Start Fluxer, then add the public hostname shown under Cloudflare Tunnel route.']);
}

if ($action === 'retention_set') {
    $days = field('days');
    if (!preg_match('/\A(?:0|[1-9][0-9]{0,3})\z/', $days) || (int) $days > 3650) {
        reply(['ok' => false, 'message' => 'Enter a retention period from 0 to 3650 days.'], 400);
    }
    requireArrayStarted('Start the Unraid array before you save retention settings.');
    [$code, $text] = helper(['retention_set', $days]);
    if ($code !== 0) {
        reply(['ok' => false, 'message' => $text !== '' ? $text : 'The controller could not save retention settings.'], 409);
    }
    reply(['ok' => true, 'message' => 'Backup retention saved. The daily job applies this setting.']);
}

if ($action === 'auto_upgrade_set') {
    $enabled = $_POST['enabled'] ?? null;
    if (!in_array($enabled, ['on', 'off'], true)) {
        reply(['ok' => false, 'message' => 'Select on or off for automatic upgrades.'], 400);
    }
    requireArrayStarted('Start the Unraid array before you save automatic upgrades.');
    [$code, $text] = helper(['auto_upgrade_set', $enabled]);
    if ($code !== 0) {
        reply(['ok' => false, 'message' => $text !== '' ? $text : 'The controller could not save automatic upgrades.'], 409);
    }
    reply(['ok' => true, 'message' => 'Automatic upgrade setting saved.']);
}

if ($action === 'backup_settings') {
    $schedule = field('schedule');
    $keep = field('keep');
    $copyKeep = field('copy_keep');
    $copyFolder = field('copy_folder');
    $error = backupSettingsError($schedule, $keep, $copyKeep, $copyFolder);
    if ($error !== null) {
        reply(['ok' => false, 'message' => $error], 400);
    }
    requireArrayStarted('Start the Unraid array before you save backup settings.');
    $arguments = ['backup_settings', $schedule, $keep, $copyKeep];
    if ($copyFolder !== '') {
        $arguments[] = $copyFolder;
    }
    [$code, $text] = helper($arguments, 60);
    if ($code !== 0) {
        reply(['ok' => false, 'message' => $text !== '' ? $text : 'The controller could not save backup settings.'], 409);
    }
    reply(['ok' => true, 'message' => 'Backup settings saved. Fluxer uses the new schedule after its next restart.']);
}

if ($action === 'save_tokens') {
    $tunnel = token('tunnel_token', false);
    if ($layout === 'classic') {
        $dns = token('dns_token', false);
        if ($dns === '' && $tunnel === '') {
            reply(['ok' => false, 'message' => 'Enter a new token in at least one field.'], 400);
        }
        saveTokens(FLUXER_PROJECT, ['cloudflare-dns-token' => $dns, 'cloudflare-tunnel-token' => $tunnel], FLUXER_PROJECT . '/.cloudflare-tokens-changed');
        reply(['ok' => true, 'message' => 'Tokens saved. Select Start Fluxer to apply them.']);
    }
    if (field('dns_token') !== '') {
        reply(['ok' => false, 'message' => 'Fluxer no longer uses the Cloudflare DNS token. Leave that field empty.'], 400);
    }
    if ($tunnel === '') {
        reply(['ok' => false, 'message' => 'Enter a new Cloudflare Tunnel token.'], 400);
    }
    saveTokens(FLUXER_CONTAINER, ['cloudflare-tunnel-token' => $tunnel], FLUXER_CONTAINER . '/.unraid/tunnel-token-changed');
    reply(['ok' => true, 'message' => 'Token saved. Select Start Fluxer to apply it.']);
}

if ($action === 'move_check') {
    $folder = field('data_folder');
    $error = dataFolderError($folder);
    if ($error !== null) {
        reply(['ok' => false, 'message' => $error], 400);
    }
    requireReady(prerequisites());
    requireIdle($container);
    reply(['ok' => true, 'check' => moveCheck($folder)]);
}

$arguments = [];
$requestId = bin2hex(random_bytes(16));
if ($action === 'start') {
    requireReady(prerequisites());
    // The check also refuses while another operation holds the lock.
    [$code, $text] = helper(['check'], 60);
    if ($code !== 0) {
        reply(['ok' => false, 'message' => $text !== '' ? $text : 'Fluxer is not ready to start.'], 409);
    }
}
if ($action === 'stop') {
    requireIdle($container);
}
if ($action === 'upgrade') {
    requireReady(prerequisites());
    requireIdle();
    $target = releaseValue(field('target'));
    $upgrade = operationInfo('upgrade');
    if ($target === null || $target !== $upgrade['target']) {
        reply(['ok' => false, 'message' => 'The bundled release changed. Refresh the status before you try again.'], 409);
    }
    if (!$upgrade['available'] || $upgrade['state'] === 'running' || upgradeNeedsRecovery($upgrade)) {
        $message = $upgrade['message'] ?: 'The upgrade status is not available.';
        reply(['ok' => false, 'message' => $message], 409);
    }
    $arguments = [$target];
}
if ($action === 'restore') {
    $id = backupId(field('backup_id'));
    if ($id === null) {
        reply(['ok' => false, 'message' => 'Select a valid backup.'], 400);
    }
    requireReady(prerequisites());
    requireIdle();
    $restore = operationInfo('restore');
    $selected = array_values(array_filter($restore['backups'], fn (array $backup): bool => $backup['id'] === $id));
    if ($selected === []) {
        reply(['ok' => false, 'message' => 'The selected backup is unavailable. Refresh the status and select a backup.'], 409);
    }
    if (!$selected[0]['available']) {
        reply(['ok' => false, 'message' => $selected[0]['reason'] ?? 'The selected backup is unavailable.'], 409);
    }
    if (!$restore['available'] || $restore['state'] === 'running') {
        $message = $restore['message'] ?: 'The controller cannot read the restore status.';
        reply(['ok' => false, 'message' => $message], 409);
    }
    $arguments = [$id];
}
if ($action === 'release_upgrade') {
    $target = releaseValue(field('target'));
    requireReady(prerequisites());
    requireIdle($container);
    $error = releaseUpgradeError($container, $target);
    if ($error !== null) {
        reply(['ok' => false, 'message' => $error], 409);
    }
    $arguments = [$target];
}
if ($action === 'backup_restore') {
    $id = containerBackupId(field('backup_id'));
    if ($id === null) {
        reply(['ok' => false, 'message' => 'Select a valid backup.'], 400);
    }
    requireReady(prerequisites());
    requireIdle($container);
    if (!in_array($id, array_column($container['backups']['list'], 'id'), true)) {
        reply(['ok' => false, 'message' => 'The selected backup is unavailable. Refresh the status and select a backup.'], 409);
    }
    $arguments = [$id];
}
if ($action === 'move') {
    $folder = field('data_folder');
    $error = dataFolderError($folder);
    if ($error !== null) {
        reply(['ok' => false, 'message' => $error], 400);
    }
    requireReady(prerequisites());
    requireIdle($container);
    $check = moveCheck($folder);
    if (!$check['ready'] || $check['data_folder'] !== $folder) {
        reply(['ok' => false, 'message' => 'The move check found problems. Fix them, then check the move again.', 'check' => $check], 409);
    }
    $arguments = [$folder];
}
if (in_array($action, ['backup_now', 'move_finish', 'move_undo'], true)) {
    requireReady(prerequisites());
    requireIdle($container);
}
if (in_array($action, backgroundActions(), true)) {
    $helper = FLUXER_PLUGIN . '/scripts/fluxerctl';
    if (!is_executable($helper) || is_link(FLUXER_LOG)) {
        reply(['ok' => false, 'message' => 'The controller could not start.'], 500);
    }
    umask(0077);
    $log = @fopen(FLUXER_LOG, 'a');
    if ($log === false) {
        reply(['ok' => false, 'message' => 'The controller could not start.'], 500);
    }
    fclose($log);
    chmod(FLUXER_LOG, 0600);
    // Background actions take the request ID last. Settings matches the saved result to it.
    $background = 'nohup ' . implode(' ', array_map('escapeshellarg', [$helper, $action, ...$arguments, $requestId]))
        . ' </dev/null >>' . escapeshellarg(FLUXER_LOG) . ' 2>&1 &';
    exec($background, $unused, $code);
    if ($code !== 0) {
        reply(['ok' => false, 'message' => 'The controller could not start.'], 500);
    }
    $message = match ($action) {
        'start' => 'Start requested. The first download can take several minutes.',
        'stop' => 'Stop requested.',
        'upgrade', 'release_upgrade' => 'Upgrade requested. The status refreshes while the upgrade runs.',
        'restore', 'backup_restore' => 'Restore requested. The status refreshes while the restore runs.',
        'backup_now' => 'Backup requested. The status refreshes while the backup runs.',
        'move' => 'Move requested. Fluxer is offline while it moves. The status refreshes while the move runs.',
        'move_finish' => 'Finish requested. The status refreshes while it runs.',
        'move_undo' => 'Undo requested. The status refreshes while it runs.',
    };
    reply(['ok' => true, 'pending' => true, 'message' => $message, 'request_id' => $requestId]);
}
reply(['ok' => false, 'message' => 'The requested action is not available.'], 400);
