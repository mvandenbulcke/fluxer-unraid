<?php
declare(strict_types=1);

// Helpers for control.php without side effects. tests/test_unraid_php.py runs them with the PHP command line.

const FLUXER_COMPOSE_MINIMUM = '2.24.4';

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
function statusPending(array $action, array $upgrade, array $restore): bool
{
    return ($action['locked'] ?? false) === true || ($action['state'] ?? null) === 'running'
        || ($upgrade['state'] ?? null) === 'running' || ($restore['state'] ?? null) === 'running';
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
        return $required ? 'Enter both Cloudflare tokens before you save setup.' : null;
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
