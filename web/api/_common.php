<?php
declare(strict_types=1);

/**
 * Shared helpers for NoiseEventLogger PHP sync & viewer endpoints.
 *
 * Security model:
 *   - Master 'upload_token' has role='admin' (full ingest/upload + read scope).
 *   - 'viewer_tokens' registry entries have role='viewer' (strictly read-only GET).
 *     Any viewer token hitting an ingest/write endpoint receives 403 Forbidden.
 *   - All token comparisons use constant-time hash_equals().
 *   - Viewer token requests append a JSONL audit record (timestamp +07:00, label,
 *     action, date_requested, ip, user_agent, status) to a protected audit log.
 */

function nl_load_config(): array
{
    $cfgPath = dirname(__DIR__) . '/config.php';
    if (!is_file($cfgPath)) {
        nl_json_response(503, [
            'ok' => false,
            'error' => 'server_not_configured',
            'message' => 'Copy config.example.php to config.php and set tokens.',
        ]);
    }
    $cfg = require $cfgPath;
    if (!is_array($cfg)) {
        nl_json_response(500, ['ok' => false, 'error' => 'invalid_config']);
    }
    return $cfg;
}

function nl_json_response(int $status, array $payload): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store, no-cache, must-revalidate');
    echo json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    exit;
}

function nl_extract_bearer_token(): string
{
    $auth = $_SERVER['HTTP_AUTHORIZATION']
        ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION']
        ?? '';
    if ($auth === '' && function_exists('apache_request_headers')) {
        $hdrs = apache_request_headers();
        if (is_array($hdrs)) {
            foreach ($hdrs as $k => $v) {
                if (strcasecmp((string)$k, 'Authorization') === 0) {
                    $auth = (string)$v;
                    break;
                }
            }
        }
    }
    if ($auth !== '' && preg_match('/^\s*Bearer\s+(.+?)\s*$/i', $auth, $m)) {
        return $m[1];
    }
    // Fallback header immune to Apache CGI/FastCGI Authorization stripping
    if (!empty($_SERVER['HTTP_X_SYNC_TOKEN'])) {
        return trim((string)$_SERVER['HTTP_X_SYNC_TOKEN']);
    }
    return '';
}

function nl_client_ip(): string
{
    if (!empty($_SERVER['HTTP_CF_CONNECTING_IP'])) {
        return trim((string)$_SERVER['HTTP_CF_CONNECTING_IP']);
    }
    if (!empty($_SERVER['HTTP_X_FORWARDED_FOR'])) {
        $parts = explode(',', (string)$_SERVER['HTTP_X_FORWARDED_FOR']);
        $first = trim((string)($parts[0] ?? ''));
        if ($first !== '') {
            return $first;
        }
    }
    return trim((string)($_SERVER['REMOTE_ADDR'] ?? 'unknown'));
}

function nl_audit_log_path(array $cfg): string
{
    if (!empty($cfg['audit_log']) && is_string($cfg['audit_log'])) {
        return $cfg['audit_log'];
    }
    $dataDir = rtrim((string)($cfg['data_dir'] ?? (dirname(__DIR__) . '/data')), '/\\');
    return $dataDir . '/_audit/viewer_access.jsonl';
}

function nl_audit_log(
    array $cfg,
    string $label,
    string $action,
    int $status,
    ?string $dateRequested = null
): void {
    $path = nl_audit_log_path($cfg);
    $dir = dirname($path);
    if (!is_dir($dir)) {
        @mkdir($dir, 0750, true);
    }
    $htaccess = $dir . '/.htaccess';
    if (is_dir($dir) && !is_file($htaccess)) {
        @file_put_contents(
            $htaccess,
            "<IfModule mod_authz_core.c>\n    Require all denied\n</IfModule>\n" .
            "<IfModule !mod_authz_core.c>\n    Order allow,deny\n    Deny from all\n</IfModule>\n"
        );
    }

    try {
        $tz = new DateTimeZone('Asia/Bangkok');
        $ts = (new DateTimeImmutable('now', $tz))->format('c');
    } catch (Throwable $e) {
        $ts = gmdate('c');
    }

    $ua = (string)($_SERVER['HTTP_USER_AGENT'] ?? '');
    if (strlen($ua) > 256) {
        $ua = substr($ua, 0, 256);
    }

    $record = [
        'ts' => $ts,
        'label' => $label,
        'action' => $action,
        'date_requested' => $dateRequested,
        'ip' => nl_client_ip(),
        'user_agent' => $ua,
        'status' => $status,
    ];
    $line = json_encode($record, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    if ($line !== false) {
        @file_put_contents($path, $line . "\n", FILE_APPEND | LOCK_EX);
    }
}

/**
 * Authenticate caller with constant-time comparison and enforce scope separation.
 *
 * @param array  $cfg           Loaded config array
 * @param string $requiredScope 'ingest' (master admin/upload token only) or 'read' (admin or valid viewer token)
 * @return array{role:string,label:string,expires_at:?string,audit:bool}
 */
function nl_authenticate(array $cfg, string $requiredScope): array
{
    $provided = nl_extract_bearer_token();
    if ($provided === '') {
        nl_json_response(401, ['ok' => false, 'error' => 'missing_token']);
    }

    // 1. Check master admin/ingest token (always full scope; ESP32 firmware compatible)
    $master = (string)($cfg['upload_token'] ?? '');
    $isMaster = ($master !== '' && !str_starts_with($master, 'CHANGE_ME_') && hash_equals($master, $provided));

    // 2. Scan all registered viewer tokens in constant time (no early-exit timing leak)
    $matchedViewer = null;
    $viewerList = $cfg['viewer_tokens'] ?? [];
    if (is_array($viewerList)) {
        foreach ($viewerList as $entry) {
            if (!is_array($entry)) {
                continue;
            }
            $cand = (string)($entry['token'] ?? '');
            if ($cand === '' || str_starts_with($cand, 'CHANGE_ME_')) {
                continue;
            }
            if (hash_equals($cand, $provided)) {
                $matchedViewer = $entry;
            }
        }
    }

    // 3. Check optional legacy scalar viewer_token (read-only if distinct from master)
    $legacyViewer = (string)($cfg['viewer_token'] ?? '');
    $isLegacyViewer = (
        !$isMaster
        && $matchedViewer === null
        && $legacyViewer !== ''
        && !str_starts_with($legacyViewer, 'CHANGE_ME_')
        && hash_equals($legacyViewer, $provided)
    );

    if ($isMaster) {
        return [
            'role' => 'admin',
            'label' => 'master_admin',
            'expires_at' => null,
            'audit' => false,
        ];
    }

    if ($matchedViewer !== null) {
        $label = trim((string)($matchedViewer['label'] ?? 'viewer'));
        if ($label === '') {
            $label = 'viewer';
        }
        $role = (string)($matchedViewer['role'] ?? 'viewer');
        $enabled = (bool)($matchedViewer['enabled'] ?? false);
        $expiresAt = isset($matchedViewer['expires_at']) && is_string($matchedViewer['expires_at']) && trim($matchedViewer['expires_at']) !== ''
            ? trim($matchedViewer['expires_at'])
            : null;

        // Strictly reject non-read scopes (POST/PUT/DELETE/upload/admin) with 403 Forbidden
        if ($requiredScope !== 'read' || $role !== 'viewer') {
            nl_audit_log($cfg, $label, 'scope_denied:' . $requiredScope . ':' . ($_SERVER['REQUEST_METHOD'] ?? 'UNKNOWN'), 403, null);
            nl_json_response(403, [
                'ok' => false,
                'error' => 'insufficient_scope',
                'message' => 'Read-only viewer tokens cannot access upload or write endpoints.',
            ]);
        }

        if (!$enabled) {
            nl_audit_log($cfg, $label, 'token_revoked', 403, null);
            nl_json_response(403, [
                'ok' => false,
                'error' => 'token_revoked',
                'message' => 'This viewer token has been revoked.',
            ]);
        }

        if ($expiresAt !== null) {
            $expTs = strtotime($expiresAt);
            if ($expTs !== false && time() > $expTs) {
                nl_audit_log($cfg, $label, 'token_expired', 401, null);
                nl_json_response(401, [
                    'ok' => false,
                    'error' => 'token_expired',
                    'message' => 'This viewer token has expired.',
                ]);
            }
        }

        return [
            'role' => 'viewer',
            'label' => $label,
            'expires_at' => $expiresAt,
            'audit' => true,
        ];
    }

    if ($isLegacyViewer) {
        if ($requiredScope !== 'read') {
            nl_audit_log($cfg, 'legacy_viewer', 'scope_denied:' . $requiredScope, 403, null);
            nl_json_response(403, [
                'ok' => false,
                'error' => 'insufficient_scope',
                'message' => 'Read-only viewer tokens cannot access upload or write endpoints.',
            ]);
        }
        return [
            'role' => 'viewer',
            'label' => 'legacy_viewer',
            'expires_at' => null,
            'audit' => true,
        ];
    }

    nl_json_response(403, ['ok' => false, 'error' => 'invalid_token']);
}

function nl_sanitize_device(string $device, array $cfg): string
{
    $device = trim($device);
    if (!preg_match('/^[A-Za-z0-9_-]{1,32}$/', $device) || str_starts_with($device, '_')) {
        nl_json_response(400, ['ok' => false, 'error' => 'invalid_device_id']);
    }
    $allowed = $cfg['allowed_devices'] ?? [];
    if (is_array($allowed) && count($allowed) > 0 && !in_array($device, $allowed, true)) {
        nl_json_response(403, ['ok' => false, 'error' => 'device_not_allowed']);
    }
    return $device;
}

function nl_sanitize_filename(string $name): string
{
    $name = trim($name);
    if (str_contains($name, '/') || str_contains($name, '\\') || str_contains($name, '..')) {
        nl_json_response(400, ['ok' => false, 'error' => 'invalid_filename']);
    }
    if (!preg_match('/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.csv$/', $name)) {
        nl_json_response(400, ['ok' => false, 'error' => 'invalid_filename']);
    }
    return $name;
}

function nl_ensure_dir(string $dir): void
{
    if (!is_dir($dir) && !@mkdir($dir, 0750, true) && !is_dir($dir)) {
        nl_json_response(500, ['ok' => false, 'error' => 'mkdir_failed']);
    }
}
