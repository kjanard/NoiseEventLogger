<?php
declare(strict_types=1);

/**
 * Incremental Byte-Offset CSV Upload Endpoint for ESP32-S3 NoiseEventLogger.
 *
 * - GET  ?action=ping
 *        Returns {"ok":true,"server_time":...}
 * - GET  ?device=<id>&file=<YYYY-MM-DD.csv>
 *        Returns {"ok":true,"device":...,"file":...,"exists":bool,"server_bytes":int}
 * - POST (Headers: Authorization: Bearer <token> or X-Sync-Token: <token>,
 *         X-Device-Id: <id>, X-Log-File: <name.csv>, X-Byte-Offset: <int>)
 *        Body: raw CSV chunk bytes (line-aligned).
 *        Appends atomically if server_bytes === offset; returns 409 with actual
 *        server_bytes on mismatch so ESP32 can self-heal with zero duplicate rows.
 */

require_once __DIR__ . '/_common.php';

$cfg = nl_load_config();
nl_require_token($cfg, ['upload_token']);

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
$dataDir = rtrim((string)($cfg['data_dir'] ?? (dirname(__DIR__) . '/data')), '/\\');

if ($method === 'GET') {
    if (($_GET['action'] ?? '') === 'ping') {
        nl_json_response(200, [
            'ok' => true,
            'service' => 'NoiseEventLogger Batch Sync API',
            'server_time' => gmdate('c'),
        ]);
    }

    $device = nl_sanitize_device((string)($_GET['device'] ?? ''), $cfg);
    $file = nl_sanitize_filename((string)($_GET['file'] ?? ''));
    $path = $dataDir . '/' . $device . '/' . $file;
    $exists = is_file($path);
    $size = $exists ? (int)filesize($path) : 0;

    nl_json_response(200, [
        'ok' => true,
        'device' => $device,
        'file' => $file,
        'exists' => $exists,
        'server_bytes' => $size,
    ]);
}

if ($method !== 'POST') {
    nl_json_response(405, ['ok' => false, 'error' => 'method_not_allowed']);
}

$device = nl_sanitize_device((string)($_SERVER['HTTP_X_DEVICE_ID'] ?? ($_GET['device'] ?? '')), $cfg);
$file = nl_sanitize_filename((string)($_SERVER['HTTP_X_LOG_FILE'] ?? ($_GET['file'] ?? '')));
$offsetRaw = $_SERVER['HTTP_X_BYTE_OFFSET'] ?? ($_GET['offset'] ?? null);
if ($offsetRaw === null || !preg_match('/^\d+$/', trim((string)$offsetRaw))) {
    nl_json_response(400, ['ok' => false, 'error' => 'invalid_byte_offset']);
}
$clientOffset = (int)$offsetRaw;

$maxChunk = (int)($cfg['max_chunk_bytes'] ?? 65536);
$maxFile = (int)($cfg['max_file_bytes'] ?? (4 * 1024 * 1024));

$body = file_get_contents('php://input');
if ($body === false) {
    nl_json_response(400, ['ok' => false, 'error' => 'body_read_failed']);
}
$bodyLen = strlen($body);
if (isset($_SERVER['CONTENT_LENGTH']) && is_numeric($_SERVER['CONTENT_LENGTH'])) {
    if ((int)$_SERVER['CONTENT_LENGTH'] !== $bodyLen) {
        nl_json_response(400, ['ok' => false, 'error' => 'incomplete_body']);
    }
}
if ($bodyLen === 0) {
    nl_json_response(400, ['ok' => false, 'error' => 'empty_chunk']);
}
if ($bodyLen > $maxChunk) {
    nl_json_response(413, ['ok' => false, 'error' => 'chunk_too_large', 'max_chunk_bytes' => $maxChunk]);
}
// Reject binary NUL bytes and require line-aligned newline termination so mid-TCP drops never split a CSV row
if (str_contains($body, "\0")) {
    nl_json_response(400, ['ok' => false, 'error' => 'invalid_csv_bytes']);
}
if (!str_ends_with($body, "\n")) {
    nl_json_response(400, ['ok' => false, 'error' => 'incomplete_csv_line']);
}

nl_ensure_dir($dataDir);
$devDir = $dataDir . '/' . $device;
nl_ensure_dir($devDir);

$path = $devDir . '/' . $file;
$fp = @fopen($path, 'c+b');
if ($fp === false) {
    nl_json_response(500, ['ok' => false, 'error' => 'file_open_failed']);
}

try {
    if (!flock($fp, LOCK_EX)) {
        nl_json_response(503, ['ok' => false, 'error' => 'file_lock_failed']);
    }

    clearstatcache(true, $path);
    $stat = fstat($fp);
    $serverBytes = is_array($stat) ? (int)$stat['size'] : 0;

    if ($clientOffset !== $serverBytes) {
        flock($fp, LOCK_UN);
        fclose($fp);
        nl_json_response(409, [
            'ok' => false,
            'error' => 'offset_mismatch',
            'device' => $device,
            'file' => $file,
            'client_offset' => $clientOffset,
            'server_bytes' => $serverBytes,
        ]);
    }

    if (($serverBytes + $bodyLen) > $maxFile) {
        flock($fp, LOCK_UN);
        fclose($fp);
        nl_json_response(413, [
            'ok' => false,
            'error' => 'file_size_limit_exceeded',
            'server_bytes' => $serverBytes,
            'max_file_bytes' => $maxFile,
        ]);
    }

    fseek($fp, 0, SEEK_END);
    $written = 0;
    while ($written < $bodyLen) {
        $n = fwrite($fp, substr($body, $written));
        if ($n === false || $n === 0) {
            flock($fp, LOCK_UN);
            fclose($fp);
            nl_json_response(500, ['ok' => false, 'error' => 'file_write_failed']);
        }
        $written += $n;
    }
    fflush($fp);
    $newSize = $serverBytes + $written;
    flock($fp, LOCK_UN);
    fclose($fp);

    nl_json_response(200, [
        'ok' => true,
        'device' => $device,
        'file' => $file,
        'appended' => $written,
        'server_bytes' => $newSize,
    ]);
} catch (Throwable $e) {
    if (is_resource($fp)) {
        @flock($fp, LOCK_UN);
        @fclose($fp);
    }
    nl_json_response(500, ['ok' => false, 'error' => 'internal_error']);
}
