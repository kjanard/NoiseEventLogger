<?php
declare(strict_types=1);

/**
 * Authenticated Log Listing & CSV Download Endpoint for Web Dashboard & PC Sync.
 *
 * - GET ?action=list[&device=<id>]
 * - GET ?action=download&device=<id>&file=<name.csv>[&download=1]
 */

require_once __DIR__ . '/_common.php';

$cfg = nl_load_config();
nl_require_token($cfg, ['viewer_token', 'upload_token']);

if (($_SERVER['REQUEST_METHOD'] ?? 'GET') !== 'GET') {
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
            if ($dev === '.' || $dev === '..' || !preg_match('/^[A-Za-z0-9_-]{1,32}$/', $dev)) {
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
                if (!preg_match('/^[A-Za-z0-9_.-]{1,64}\.csv$/', $fn)) {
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

    nl_json_response(200, [
        'ok' => true,
        'devices' => $devices,
        'files' => $files,
        'server_time' => gmdate('c'),
    ]);
}

if ($action === 'download') {
    $device = nl_sanitize_device((string)($_GET['device'] ?? ''), $cfg);
    $file = nl_sanitize_filename((string)($_GET['file'] ?? ''));
    $path = $dataDir . '/' . $device . '/' . $file;
    if (!is_file($path)) {
        nl_json_response(404, ['ok' => false, 'error' => 'file_not_found']);
    }

    $size = (int)filesize($path);
    $mtime = (int)filemtime($path);
    $etag = '"' . md5($path . ':' . $size . ':' . $mtime) . '"';

    header('Content-Type: text/csv; charset=utf-8');
    header('Content-Length: ' . $size);
    header('ETag: ' . $etag);
    header('Cache-Control: no-cache');
    if (($_GET['download'] ?? '') === '1') {
        header('Content-Disposition: attachment; filename="' . $file . '"');
    }
    readfile($path);
    exit;
}

nl_json_response(400, ['ok' => false, 'error' => 'unknown_action']);
