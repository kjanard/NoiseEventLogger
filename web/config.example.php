<?php
declare(strict_types=1);

// ============================================================================
// NoiseEventLogger Web Sync & Viewer Configuration Template
// Copy this file to "config.php" on your server (gitignored) and set strong
// random tokens (e.g. 32+ hex chars: `openssl rand -hex 24`).
// ============================================================================

return [
    // Bearer token used by ESP32-S3 (BATCH_SYNC_TOKEN in secrets.h) and tools/sync_logs.py
    'upload_token' => 'CHANGE_ME_UPLOAD_TOKEN_32_CHARS_MIN',

    // Token / password used to open https://example.com/noiselog/ in a browser
    // (May be identical to upload_token or a separate read-only viewer passcode)
    'viewer_token' => 'CHANGE_ME_VIEWER_PASSCODE',

    // Storage root for uploaded CSV logs (protected by .htaccess)
    'data_dir' => __DIR__ . '/data',

    // Safety limits
    'max_chunk_bytes' => 65536,           // 64 KB per POST chunk (ESP32 sends 12 KB)
    'max_file_bytes'  => 4 * 1024 * 1024, // 4 MB max per daily CSV (~6x full 24h file)

    // Optional allowlist of device IDs (empty array allows any valid [A-Za-z0-9_-]{1,32})
    'allowed_devices' => [],
];
