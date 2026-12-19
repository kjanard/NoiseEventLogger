<?php
declare(strict_types=1);

/**
 * Shared helpers for NoiseEventLogger PHP sync & viewer endpoints.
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

function nl_require_token(array $cfg, array $allowedKeys): void
{
    $provided = nl_extract_bearer_token();
    if ($provided === '' && isset($_GET['token']) && is_string($_GET['token'])) {
        // Allowed only for direct GET CSV download links when header cannot be attached
        if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'GET') {
            $provided = trim($_GET['token']);
        }
    }
    if ($provided === '') {
        nl_json_response(401, ['ok' => false, 'error' => 'missing_token']);
    }
    foreach ($allowedKeys as $key) {
        $expected = (string)($cfg[$key] ?? '');
        if ($expected !== '' && !str_starts_with($expected, 'CHANGE_ME_') && hash_equals($expected, $provided)) {
            return;
        }
    }
    nl_json_response(403, ['ok' => false, 'error' => 'invalid_token']);
}

function nl_sanitize_device(string $device, array $cfg): string
{
    $device = trim($device);
    if (!preg_match('/^[A-Za-z0-9_-]{1,32}$/', $device)) {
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
