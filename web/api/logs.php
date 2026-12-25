<?php
declare(strict_types=1);

/**
 * Authenticated Log Listing & CSV Download Endpoint for Web Dashboard & PC Sync.
 *
 * Accepts either the master admin/ingest token OR any valid, enabled, non-expired
 * Read-Only viewer token from config.php['viewer_tokens'].
 *
 * - GET ?action=list[&device=<id>]
 * - GET ?action=download&device=<id>&file=<name.csv>[&download=1]
 * - GET ?action=audit[&limit=500]  (strictly master admin token only; 403 for viewers)
 */

require_once __DIR__ . '/_common.php';

$cfg = nl_load_config();
$auth = nl_authenticate($cfg, 'read');

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
if ($method !== 'GET') {
    if ($auth['audit']) {
        nl_audit_log($cfg, $auth['label'], 'method_denied:' . $method, 403, null);
        nl_json_response(403, [
            'ok' => false,
            'error' => 'insufficient_scope',
            'message' => 'Viewer tokens are strictly read-only (GET only).',
        ]);
    }
    nl_json_response(405, ['ok' => false, 'error' => 'method_not_allowed']);
}

$action = (string)($_GET['action'] ?? 'list');
$dataDir = rtrim((string)($cfg['data_dir'] ?? (dirname(__DIR__) . '/data')), '/\\');

if ($action === 'list') {
    $filterDev = isset($_GET['device']) && trim((string)$_GET['device']) !== ''
        ? nl_sanitize_device((string)$_GET['device'], $cfg)
        : null;

    $devices = [];
    $files = [];
    if (is_dir($dataDir)) {
        $entries = scandir($dataDir) ?: [];
        foreach ($entries as $dev) {
            if (
                $dev === '.'
                || $dev === '..'
                || str_starts_with($dev, '_')
                || !preg_match('/^[A-Za-z0-9_-]{1,32}$/', $dev)
            ) {
                continue;
            }
            $devPath = $dataDir . '/' . $dev;
            if (!is_dir($devPath)) {
                continue;
            }
            $devices[] = $dev;
            if ($filterDev !== null && $dev !== $filterDev) {
                continue;
            }
            $csvs = scandir($devPath) ?: [];
            foreach ($csvs as $fn) {
                if (!preg_match('/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.csv$/', $fn)) {
                    continue;
                }
                $fp = $devPath . '/' . $fn;
                if (!is_file($fp)) {
                    continue;
                }
                $size = (int)filesize($fp);
                $mtime = (int)filemtime($fp);
                $dateMatch = preg_match('/^(\d{4}-\d{2}-\d{2})/', $fn, $dm) ? $dm[1] : '';
                $files[] = [
                    'device' => $dev,
                    'file' => $fn,
                    'date' => $dateMatch,
                    'size_bytes' => $size,
                    'mtime' => $mtime,
                    'mtime_iso' => gmdate('c', $mtime),
                ];
            }
        }
    }

    sort($devices);
    usort($files, static function (array $a, array $b): int {
        $cmp = strcmp($b['file'], $a['file']);
        return $cmp !== 0 ? $cmp : ($b['mtime'] <=> $a['mtime']);
    });

    if ($auth['audit']) {
        nl_audit_log($cfg, $auth['label'], 'list', 200, null);
    }

    nl_json_response(200, [
        'ok' => true,
        'auth' => [
            'role' => $auth['role'],
            'label' => $auth['label'],
            'expires_at' => $auth['expires_at'],
        ],
        'devices' => $devices,
        'files' => $files,
        'server_time' => gmdate('c'),
    ]);
}

if ($action === 'download') {
    $device = nl_sanitize_device((string)($_GET['device'] ?? ''), $cfg);
    $file = nl_sanitize_filename((string)($_GET['file'] ?? ''));
    $isAttachment = (($_GET['download'] ?? '') === '1');
    $auditAction = $isAttachment ? 'download_csv' : 'view_csv';
    $path = $dataDir . '/' . $device . '/' . $file;
    if (!is_file($path)) {
        if ($auth['audit']) {
            nl_audit_log($cfg, $auth['label'], $auditAction, 404, $file);
        }
        nl_json_response(404, ['ok' => false, 'error' => 'file_not_found']);
    }

    if ($auth['audit']) {
        nl_audit_log($cfg, $auth['label'], $auditAction, 200, $file);
    }

    $size = (int)filesize($path);
    $mtime = (int)filemtime($path);
    $etag = '"' . md5($path . ':' . $size . ':' . $mtime) . '"';

    header('Content-Type: text/csv; charset=utf-8');
    header('Content-Length: ' . $size);
    header('ETag: ' . $etag);
    header('Cache-Control: no-cache');
    if ($isAttachment) {
        header('Content-Disposition: attachment; filename="' . $file . '"');
    }
    readfile($path);
    exit;
}

if ($action === 'audit') {
    if ($auth['role'] !== 'admin') {
        if ($auth['audit']) {
            nl_audit_log($cfg, $auth['label'], 'scope_denied:audit', 403, null);
        }
        nl_json_response(403, [
            'ok' => false,
            'error' => 'insufficient_scope',
            'message' => 'Admin token required to view access audit logs.',
        ]);
    }

    $limit = isset($_GET['limit']) ? (int)$_GET['limit'] : 500;
    if ($limit < 0) {
        $limit = 0;
    } elseif ($limit > 5000) {
        $limit = 5000;
    }

    $auditPath = nl_audit_log_path($cfg);
    $records = [];
    if (is_file($auditPath) && is_readable($auditPath)) {
        $lines = @file($auditPath, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        if (is_array($lines)) {
            foreach ($lines as $line) {
                $decoded = json_decode($line, true);
                if (is_array($decoded)) {
                    $records[] = $decoded;
                }
            }
        }
    }

    $total = count($records);
    if ($limit > 0 && $total > $limit) {
        $records = array_slice($records, -$limit);
    }

    nl_json_response(200, [
        'ok' => true,
        'total' => $total,
        'returned' => count($records),
        'records' => $records,
        'server_time' => gmdate('c'),
    ]);
}

if ($auth['audit']) {
    nl_audit_log($cfg, $auth['label'], 'unknown_action:' . $action, 400, null);
}
nl_json_response(400, ['ok' => false, 'error' => 'unknown_action']);
