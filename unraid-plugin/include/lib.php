<?php
declare(strict_types=1);

// Helpers for control.php without side effects. tests/test_unraid_php.py runs them with the PHP command line.

const FLUXER_COMPOSE_MINIMUM = '2.24.4';
const FLUXER_BUSY = 'Another Fluxer operation is in progress. Wait for it to finish.';
const FLUXER_MOVE_INTERRUPTED = 'The move stopped before it finished. Select Undo the move in Settings > Fluxer.';
const FLUXER_LAYOUTS = ['none', 'classic', 'container', 'moving', 'moved', 'move_interrupted'];
// Fluxer cannot keep its data on these mounts: user shares use FUSE, and the others are not pools or array disks.
const FLUXER_UNSUPPORTED_MOUNTS = ['user', 'user0', 'rootshare', 'remotes', 'addons', 'disks'];

function releaseValue(mixed $value): ?string
{
    return is_string($value) && preg_match('/\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z/', $value) ? $value : null;
}

function backupId(mixed $value): ?string
{
    return is_string($value) && preg_match('/\Abackup-[A-Za-z0-9]{6}\z/', $value) ? $value : null;
}

function requestId(mixed $value): ?string
{
    return is_string($value) && preg_match('/\A[a-f0-9]{32}\z/', $value) ? $value : null;
}

function isoTime(mixed $value): bool
{
    return is_string($value) && preg_match('/\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\z/', $value) === 1;
}

// Keeps only the expected fields of upgrade_info or restore_info.
function normaliseOperationInfo(string $action, mixed $info): array
{
    $states = ['idle', 'unavailable', 'ready', 'running', 'completed', 'failed', 'interrupted'];
    if (!is_array($info) || !in_array($info['state'] ?? null, $states, true)) {
        $info = [
            'state' => 'unavailable',
            'message' => $action === 'upgrade' ? 'The upgrade status is not available.' : 'The controller cannot read the restore status.',
        ];
    }
    $status = [
        'available' => ($info['available'] ?? false) === true,
        'state' => $info['state'],
        'message' => is_string($info['message'] ?? null) ? $info['message'] : '',
        'phase' => is_string($info['phase'] ?? null) ? $info['phase'] : null,
        'request_id' => requestId($info['request_id'] ?? null),
    ];
    if ($action === 'upgrade') {
        $status['installed'] = releaseValue($info['installed'] ?? null);
        $status['target'] = releaseValue($info['target'] ?? null);
        $status['backup'] = is_string($info['backup'] ?? null) ? $info['backup'] : null;
        $status['available'] = $status['available'] && $status['target'] !== null;
        return $status;
    }

    $backups = [];
    $usable = false;
    foreach (is_array($info['backups'] ?? null) ? $info['backups'] : [] as $backup) {
        if (!is_array($backup)) {
            continue;
        }
        $id = backupId($backup['id'] ?? null);
        $release = releaseValue($backup['release'] ?? null);
        $time = $backup['created_at'] ?? null;
        if ($id !== null && $release !== null && isoTime($time)) {
            $available = ($backup['available'] ?? false) === true;
            $reason = is_string($backup['reason'] ?? null) ? $backup['reason'] : null;
            $backups[] = ['id' => $id, 'release' => $release, 'created_at' => $time, 'available' => $available, 'reason' => $reason];
            $usable = $usable || $available;
        }
    }
    $preserved = [];
    $origins = ['restore', 'failed_restore', 'failed_upgrade', 'recovery', 'unknown'];
    foreach (is_array($info['preserved_projects'] ?? null) ? $info['preserved_projects'] : [] as $project) {
        if (!is_array($project)) {
            continue;
        }
        $path = $project['path'] ?? null;
        $origin = $project['origin'] ?? null;
        $time = $project['created_at'] ?? null;
        if (is_string($path) && preg_match('#/displaced-[A-Za-z0-9]{6}/project\z#', $path) && in_array($origin, $origins, true) && isoTime($time)) {
            $preserved[] = [
                'path' => $path,
                'origin' => $origin,
                'restore_id' => backupId($project['restore_id'] ?? null),
                'replaced_id' => backupId($project['replaced_id'] ?? null),
                'created_at' => $time,
            ];
        }
    }
    $status['backups'] = $backups;
    $status['available'] = $status['available'] && $usable;
    $status['preserved'] = is_string($info['preserved'] ?? null) ? $info['preserved'] : null;
    $status['preserved_projects'] = $preserved;
    return $status;
}

// Keeps only the expected fields of action_info: the lock state and the last Start or Stop result.
function normaliseActionInfo(mixed $info): array
{
    $info = is_array($info) ? $info : [];
    $action = in_array($info['action'] ?? null, ['start', 'stop', 'autostart'], true) ? $info['action'] : null;
    $state = in_array($info['state'] ?? null, ['running', 'completed', 'failed'], true) ? $info['state'] : 'idle';
    $exit = $info['exit_code'] ?? null;
    $known = $action !== null && $state !== 'idle';
    return [
        'locked' => ($info['locked'] ?? false) === true,
        'action' => $known ? $action : null,
        'state' => $known ? $state : 'idle',
        'message' => $known && is_string($info['message'] ?? null) ? $info['message'] : '',
        'request_id' => $known ? requestId($info['request_id'] ?? null) : null,
        'started_at' => $known && isoTime($info['started_at'] ?? null) ? $info['started_at'] : null,
        'finished_at' => $known && isoTime($info['finished_at'] ?? null) ? $info['finished_at'] : null,
        'exit_code' => $known && is_int($exit) && $exit >= 0 && $exit <= 255 ? $exit : null,
    ];
}

// Settings polls and disables its actions while this is true.
function statusPending(array $action, array $upgrade, array $restore, array $container = []): bool
{
    return ($action['locked'] ?? false) === true || ($action['state'] ?? null) === 'running'
        || ($upgrade['state'] ?? null) === 'running' || ($restore['state'] ?? null) === 'running'
        || ($container['operation']['state'] ?? null) === 'running' || ($container['layout'] ?? null) === 'moving';
}

function upgradeNeedsRecovery(array $info): bool
{
    return $info['phase'] === 'recovery' || $info['state'] === 'interrupted';
}

// Maps the result of docker compose version --short to missing, outdated, or ok.
function composeStatus(?int $code, string $version): string
{
    if ($code !== 0) {
        return 'missing';
    }
    $version = ltrim(trim($version), 'vV');
    if (!preg_match('/\A\d+\.\d+\.\d+/', $version)) {
        return 'outdated';
    }
    return version_compare($version, FLUXER_COMPOSE_MINIMUM, '>=') ? 'ok' : 'outdated';
}

function validDomain(string $value): bool
{
    if (strlen($value) > 253 || strpos($value, '.') === false) {
        return false;
    }
    foreach (explode('.', $value) as $label) {
        if (!preg_match('/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/D', $label)) {
            return false;
        }
    }
    return true;
}

function validEmail(string $value): bool
{
    return filter_var($value, FILTER_VALIDATE_EMAIL) !== false && preg_match('/^[a-zA-Z0-9@._+%\-]+$/D', $value) === 1;
}

function validNasAddress(string $value): bool
{
    if (!filter_var($value, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4)) {
        return false;
    }
    $octets = array_map('intval', explode('.', $value));
    return $octets[0] === 10
        || ($octets[0] === 172 && $octets[1] >= 16 && $octets[1] <= 31)
        || ($octets[0] === 192 && $octets[1] === 168)
        || ($octets[0] === 100 && $octets[1] >= 64 && $octets[1] <= 127);
}

// Reads a setting like Docker Compose and fluxerctl: the last assignment wins, without one pair of outer quotes.
function savedValue(string $name, string $envPath): ?string
{
    if (!in_array($name, ['FLUXER_DOMAIN', 'FLUXER_SETUP_TOKEN'], true)) {
        return null;
    }
    $file = @fopen($envPath, 'r');
    if ($file === false) {
        return null;
    }
    $value = null;
    while (($line = fgets($file)) !== false) {
        if (str_starts_with($line, $name . '=')) {
            $candidate = trim(substr($line, strlen($name) + 1));
            if (strlen($candidate) >= 2 && (($candidate[0] === "'" && substr($candidate, -1) === "'") || ($candidate[0] === '"' && substr($candidate, -1) === '"'))) {
                $candidate = substr($candidate, 1, -1);
            }
            $value = $candidate;
        }
    }
    fclose($file);
    return $value;
}

// Cloudflare shows the connector token inside an install command. Keep only the token.
function tunnelTokenFromCommand(string $value): string
{
    if (preg_match('/\bcloudflared\b.*(?:\s--token(?:=|\s+)|\sservice\s+install\s+)([A-Za-z0-9_+\/=.-]+)\z/Ds', $value, $match)) {
        return $match[1];
    }
    return $value;
}

function tokenError(string $label, string $value, bool $required): ?string
{
    if ($value === '') {
        return $required ? "Enter the $label before you save setup." : null;
    }
    if (preg_match('/\s/', $value)) {
        return "The $label contains spaces. Paste only the token value.";
    }
    if (strlen($value) < 20) {
        return "The $label is too short. Paste the whole token value.";
    }
    if (strlen($value) > 8192) {
        return "The $label is too long. Paste only the token value.";
    }
    if (!preg_match('/\A[A-Za-z0-9_+\/=.-]+\z/', $value)) {
        return "The $label contains characters that Cloudflare tokens do not use. Paste only the token value.";
    }
    return null;
}

// Every action that control.php accepts.
function fluxerActions(): array
{
    return [
        'configure', 'save_tokens', 'start', 'stop', 'status', 'setup_token', 'upgrade', 'restore', 'retention_set',
        'auto_upgrade_set', 'release_upgrade', 'backup_now', 'backup_settings', 'backup_restore', 'move_check', 'move',
        'move_finish', 'move_undo',
    ];
}

// The actions that fluxerctl runs in the background. Settings follows them with a request ID.
function backgroundActions(): array
{
    return ['start', 'stop', 'upgrade', 'restore', 'release_upgrade', 'backup_now', 'backup_restore', 'move', 'move_finish', 'move_undo'];
}

function layoutValue(mixed $value): ?string
{
    return in_array($value, FLUXER_LAYOUTS, true) ? $value : null;
}

// Says why an action cannot run in this layout, or returns null when it can.
function layoutRefusal(string $action, string $layout): ?string
{
    $running = ['classic', 'container', 'moved'];
    $allowed = [
        'status' => [...FLUXER_LAYOUTS, 'unavailable'],
        'configure' => ['none'],
        'save_tokens' => $running,
        'start' => $running,
        'stop' => $running,
        'setup_token' => $running,
        'auto_upgrade_set' => $running,
        'upgrade' => ['classic'],
        // Without settings, the old containers can still need a restore to recover.
        'restore' => ['classic', 'none'],
        'retention_set' => ['classic', 'none'],
        'release_upgrade' => ['container', 'moved'],
        'backup_now' => ['container', 'moved'],
        'backup_settings' => ['container', 'moved'],
        'backup_restore' => ['container', 'moved'],
        'move_check' => ['classic'],
        'move' => ['classic'],
        'move_finish' => ['moved'],
        'move_undo' => ['moved', 'move_interrupted'],
    ];
    if (!isset($allowed[$action])) {
        return 'The requested action is not available.';
    }
    if (in_array($layout, $allowed[$action], true)) {
        return null;
    }
    if (layoutValue($layout) === null) {
        return 'Settings cannot read the Fluxer layout. Refresh the status before you try again.';
    }
    if ($layout === 'moving') {
        return FLUXER_BUSY;
    }
    if ($layout === 'move_interrupted') {
        return FLUXER_MOVE_INTERRUPTED;
    }
    if ($action === 'configure') {
        return 'Fluxer already has settings. Use the token form to change the Cloudflare Tunnel token.';
    }
    if ($layout === 'none') {
        return $action === 'start' ? 'Save setup before you start Fluxer.' : 'Save setup before you continue.';
    }
    return match ($action) {
        'move_check', 'move' => 'Fluxer already runs in the single container.',
        'move_finish' => 'There is no move to finish.',
        'move_undo' => 'There is no move to undo.',
        'release_upgrade', 'backup_now', 'backup_settings', 'backup_restore' => 'Move Fluxer to the single container before you use this action.',
        default => 'This action is only for the old containers. Fluxer now runs in the single container.',
    };
}

// Checks the form of a folder path. fluxerctl checks pools, mounts, file systems, and shares.
function folderPathError(string $value, string $label): ?string
{
    if ($value === '') {
        return "Enter the $label.";
    }
    if (strlen($value) > 255) {
        return "The $label path is too long. Use at most 255 characters.";
    }
    if (!preg_match('#\A/[A-Za-z0-9._/-]+\z#', $value)) {
        return "Enter the $label as a path that starts with /mnt/ and uses only letters, digits, dots, dashes, underscores, and slashes.";
    }
    $parts = explode('/', substr($value, 1));
    if (in_array('', $parts, true) || in_array('.', $parts, true) || in_array('..', $parts, true)) {
        return "Enter the $label path without //, /./, /../, or a slash at the end.";
    }
    return null;
}

// Checks a data folder for a new instance or a move. PostgreSQL needs a pool or an array disk, not a user share.
function dataFolderError(string $value): ?string
{
    $error = folderPathError($value, 'data folder');
    if ($error !== null) {
        return $error;
    }
    $parts = explode('/', substr($value, 1));
    if ($parts[0] !== 'mnt' || count($parts) < 3) {
        return 'Use a folder inside a pool or array disk, such as /mnt/cache/appdata/fluxer-data.';
    }
    if (in_array($parts[1], FLUXER_UNSUPPORTED_MOUNTS, true)) {
        return "Fluxer cannot keep its data in /mnt/{$parts[1]}. Use a pool, such as /mnt/cache, or an array disk.";
    }
    return null;
}

function dataFolderValue(mixed $value): ?string
{
    return is_string($value) && dataFolderError($value) === null ? $value : null;
}

// An empty copy folder turns backup copies off. A copy folder can also be in a user share.
function copyFolderError(string $value): ?string
{
    if ($value === '') {
        return null;
    }
    $error = folderPathError($value, 'copy folder');
    if ($error !== null) {
        return $error;
    }
    $parts = explode('/', substr($value, 1));
    if ($parts[0] !== 'mnt' || count($parts) < 3 || in_array($parts[1], array_diff(FLUXER_UNSUPPORTED_MOUNTS, ['user']), true)) {
        return 'Use a copy folder in a share, pool, or array disk, such as /mnt/user/backups/fluxer.';
    }
    return null;
}

// Backups of the single container: data/<file> in the data folder or copy/<file> in the copy folder.
function containerBackupId(mixed $value): ?string
{
    return is_string($value) && preg_match('#\A(?:data|copy)/fluxer-[a-z0-9.-]+-[0-9]{8}-[0-9]{6}(?:-[0-9]+)?\.tar\.zst\z#', $value) ? $value : null;
}

function settingName(mixed $value): ?string
{
    return is_string($value) && preg_match('/\A[A-Za-z_][A-Za-z0-9_]{0,127}\z/', $value) ? $value : null;
}

function poolName(mixed $value): ?string
{
    return is_string($value) && preg_match('/\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\z/', $value) && !in_array($value, FLUXER_UNSUPPORTED_MOUNTS, true) ? $value : null;
}

function boundedInt(mixed $value, int $minimum, int $maximum): ?int
{
    return is_int($value) && $value >= $minimum && $value <= $maximum ? $value : null;
}

// Keeps the valid, unique entries of a list.
function validList(mixed $values, callable $valid, int $limit): array
{
    $result = [];
    foreach (is_array($values) && array_is_list($values) ? $values : [] as $value) {
        $value = $valid($value);
        if ($value !== null && !in_array($value, $result, true)) {
            $result[] = $value;
        }
        if (count($result) >= $limit) {
            break;
        }
    }
    return $result;
}

function messageValue(mixed $value): ?string
{
    return is_string($value) && trim($value) !== '' ? trim($value) : null;
}

// Keeps only the expected fields of the last background operation of the single container.
function normaliseContainerOperation(mixed $info): array
{
    $info = is_array($info) ? $info : [];
    $operations = ['upgrade', 'restore', 'backup', 'move', 'move_finish', 'move_undo'];
    $operation = in_array($info['operation'] ?? null, $operations, true) ? $info['operation'] : null;
    $state = in_array($info['state'] ?? null, ['running', 'completed', 'failed', 'interrupted'], true) ? $info['state'] : 'idle';
    $known = $operation !== null && $state !== 'idle';
    $phase = $info['phase'] ?? null;
    return [
        'operation' => $known ? $operation : null,
        'state' => $known ? $state : 'idle',
        'phase' => $known && is_string($phase) && preg_match('/\A[^\x00-\x1f\x7f]{1,200}\z/u', $phase) ? $phase : null,
        'message' => $known && is_string($info['message'] ?? null) ? $info['message'] : '',
        'request_id' => $known ? requestId($info['request_id'] ?? null) : null,
        'started_at' => $known && isoTime($info['started_at'] ?? null) ? $info['started_at'] : null,
        'finished_at' => $known && isoTime($info['finished_at'] ?? null) ? $info['finished_at'] : null,
    ];
}

// Keeps only the expected fields of fluxerctl container_info, with the types that Settings expects.
function normaliseContainerInfo(mixed $info): array
{
    $info = is_array($info) ? $info : [];
    $layout = layoutValue($info['layout'] ?? null) ?? 'unavailable';
    $operation = normaliseContainerOperation($info['operation'] ?? null);

    $setup = is_array($info['setup'] ?? null) ? $info['setup'] : [];
    $release = is_array($info['release'] ?? null) ? $info['release'] : [];
    $installed = releaseValue($release['installed'] ?? null);
    $bundled = releaseValue($release['bundled'] ?? null);

    $backups = is_array($info['backups'] ?? null) ? $info['backups'] : [];
    $list = [];
    $seen = [];
    foreach (is_array($backups['list'] ?? null) && array_is_list($backups['list']) ? $backups['list'] : [] as $backup) {
        if (!is_array($backup)) {
            continue;
        }
        $id = containerBackupId($backup['id'] ?? null);
        $time = $backup['created_at'] ?? null;
        if ($id === null || !isoTime($time) || isset($seen[$id])) {
            continue;
        }
        $seen[$id] = true;
        $list[] = [
            'id' => $id,
            'created_at' => $time,
            'size' => boundedInt($backup['size'] ?? null, 0, PHP_INT_MAX),
            'made_by_plugin' => ($backup['made_by_plugin'] ?? false) === true,
        ];
        if (count($list) >= 2000) {
            break;
        }
    }
    // Newest first. The ISO times sort as text.
    usort($list, fn (array $a, array $b): int => strcmp($b['created_at'], $a['created_at']));
    $copyFolder = $backups['copy_folder'] ?? null;

    $move = is_array($info['move'] ?? null) ? $info['move'] : [];
    $moveStates = ['none', 'running', 'moved', 'finished', 'failed', 'undone', 'interrupted'];
    $route = is_array($info['tunnel_route'] ?? null) ? $info['tunnel_route'] : [];
    $routeValid = in_array($route['service'] ?? null, ['HTTP', 'HTTPS'], true)
        && is_string($route['url'] ?? null) && preg_match('/\A[a-z0-9.-]{1,253}:[0-9]{1,5}\z/', $route['url']);
    $autoUpgrade = is_array($info['auto_upgrade'] ?? null) ? $info['auto_upgrade'] : [];
    $domain = $info['domain'] ?? null;
    // A background request that the controller lock refused. Settings matches it to its request ID.
    $refused = is_array($info['refused'] ?? null) ? $info['refused'] : [];
    $refusedId = requestId($refused['request_id'] ?? null);
    $refusedAction = $refused['action'] ?? null;
    $refusedValid = $refusedId !== null && in_array($refusedAction, backgroundActions(), true)
        && messageValue($refused['message'] ?? null) !== null;

    return [
        'layout' => $layout,
        'setup' => [
            'pools' => validList($setup['pools'] ?? null, 'poolName', 64),
            'suggested' => dataFolderValue($setup['suggested'] ?? null),
        ],
        'data_folder' => dataFolderValue($info['data_folder'] ?? null),
        'domain' => is_string($domain) && validDomain($domain) ? $domain : null,
        'release' => [
            'installed' => $installed,
            'bundled' => $bundled,
            'available' => ($release['available'] ?? false) === true && $installed !== null && $bundled !== null
                && $installed !== $bundled && $operation['state'] !== 'running',
            'message' => is_string($release['message'] ?? null) ? $release['message'] : '',
        ],
        'operation' => $operation,
        'backups' => [
            'schedule' => in_array($backups['schedule'] ?? null, ['daily', 'weekly', 'off'], true) ? $backups['schedule'] : null,
            'keep' => boundedInt($backups['keep'] ?? null, 1, 365),
            'copy_folder' => is_string($copyFolder) && copyFolderError($copyFolder) === null ? $copyFolder : '',
            'copy_keep' => boundedInt($backups['copy_keep'] ?? null, 1, 365),
            'list' => $list,
        ],
        'move' => [
            'state' => in_array($move['state'] ?? null, $moveStates, true) ? $move['state'] : 'none',
            'available' => ($move['available'] ?? false) === true && $layout === 'classic',
            'message' => is_string($move['message'] ?? null) ? $move['message'] : '',
            'data_folder' => dataFolderValue($move['data_folder'] ?? null),
            'moved_at' => isoTime($move['moved_at'] ?? null) ? $move['moved_at'] : null,
            'left_out_settings' => validList($move['left_out_settings'] ?? null, 'settingName', 500),
        ],
        'tunnel_route' => $routeValid ? ['service' => $route['service'], 'url' => $route['url']] : null,
        'auto_upgrade' => is_bool($autoUpgrade['enabled'] ?? null)
            ? ['enabled' => $autoUpgrade['enabled'], 'last_attempt' => releaseValue($autoUpgrade['last_attempt'] ?? null)]
            : null,
        'refused' => $refusedValid ? [
            'action' => $refusedAction,
            'request_id' => $refusedId,
            'message' => messageValue($refused['message']),
            'finished_at' => isoTime($refused['finished_at'] ?? null) ? $refused['finished_at'] : null,
        ] : null,
    ];
}

// Keeps only the expected fields of fluxerctl move_check. The move starts only when this says ready.
function normaliseMoveCheck(mixed $info, int $code = 0): array
{
    $info = is_array($info) ? $info : [];
    $check = [
        'ready' => false,
        'problems' => validList($info['problems'] ?? null, 'messageValue', 50),
        'notes' => validList($info['notes'] ?? null, 'messageValue', 50),
        'release' => releaseValue($info['release'] ?? null),
        'target' => releaseValue($info['target'] ?? null),
        'data_folder' => dataFolderValue($info['data_folder'] ?? null),
        'space_needed' => boundedInt($info['space_needed'] ?? null, 0, PHP_INT_MAX),
        'space_free' => boundedInt($info['space_free'] ?? null, 0, PHP_INT_MAX),
        // Only names: a setting value never reaches Settings.
        'copied_settings' => validList($info['copied_settings'] ?? null, 'settingName', 500),
        'left_out_settings' => validList($info['left_out_settings'] ?? null, 'settingName', 500),
    ];
    $check['ready'] = ($info['ready'] ?? false) === true && $code === 0 && $check['problems'] === []
        && $check['release'] !== null && $check['target'] !== null && $check['data_folder'] !== null;
    if (!$check['ready'] && $check['problems'] === []) {
        $check['problems'][] = 'The move check did not finish. Check /var/log/fluxer-unraid.log, then try again.';
    }
    return $check;
}

// Says why the single container cannot upgrade to the target, or returns null when it can.
function releaseUpgradeError(array $container, ?string $target): ?string
{
    $release = $container['release'] ?? [];
    if ($target === null || $target !== ($release['bundled'] ?? null)) {
        return 'The bundled release changed. Refresh the status before you try again.';
    }
    if (($container['operation']['state'] ?? null) === 'running') {
        return FLUXER_BUSY;
    }
    if (($release['available'] ?? false) !== true) {
        if (($release['installed'] ?? null) === $target) {
            return 'Fluxer already runs the bundled release.';
        }
        $message = $release['message'] ?? '';
        return is_string($message) && $message !== '' ? $message : 'The upgrade is not available. Refresh the status before you try again.';
    }
    return null;
}

function backupSettingsError(string $schedule, string $keep, string $copyKeep, string $copyFolder): ?string
{
    if (!in_array($schedule, ['daily', 'weekly', 'off'], true)) {
        return 'Select daily, weekly, or off for scheduled backups.';
    }
    if (!preg_match('/\A[1-9][0-9]{0,2}\z/', $keep) || (int) $keep > 365) {
        return 'Keep from 1 to 365 scheduled backups.';
    }
    if (!preg_match('/\A[1-9][0-9]{0,2}\z/', $copyKeep) || (int) $copyKeep > 365) {
        return 'Keep from 1 to 365 backup copies.';
    }
    return copyFolderError($copyFolder);
}

// The address that opens Fluxer, from the domain of the active layout.
function instanceUrl(string $layout, ?string $classicDomain, array $container): ?string
{
    $domain = match ($layout) {
        'classic' => $classicDomain,
        'container', 'moved' => $container['domain'] ?? null,
        default => null,
    };
    return is_string($domain) && validDomain($domain) ? 'https://' . $domain : null;
}
