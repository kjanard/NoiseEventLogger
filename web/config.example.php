<?php
declare(strict_types=1);

// ============================================================================
// NoiseEventLogger Web Sync & Viewer Configuration Template
// Copy this file to "config.php" on your server (gitignored) and set strong
// random tokens (e.g. 24-32+ chars: `openssl rand -hex 24`).
// ============================================================================

return [
    // Master Admin / Ingest Bearer token used by ESP32-S3 (BATCH_SYNC_TOKEN in secrets.h)
    // and tools/sync_logs.py. Has full read + upload/ingest scope.
    'upload_token' => 'CHANGE_ME_UPLOAD_TOKEN_32_CHARS_MIN',

    // Optional legacy single viewer passcode (leave empty if using viewer_tokens[] below)
    'viewer_token' => '',

    // Revocable Read-Only Viewer Tokens (strictly GET read-only; 403 on upload/write).
    // Flip 'enabled' => false to revoke a token immediately without touching ESP32 firmware.
    'viewer_tokens' => [
        [
            'token'      => 'CHANGE_ME_VIEWER_TOKEN_1_24_32_CHARS',
            'label'      => 'agency_case_example',
            'role'       => 'viewer',
            'enabled'    => true,
            'expires_at' => '2027-03-23T23:59:59+07:00', // ISO-8601 date/time or null
        ],
    ],

    // Storage root for uploaded CSV logs (protected by .htaccess)
    'data_dir' => __DIR__ . '/data',

    // Server-side JSONL access audit log for viewer token requests (protected by .htaccess)
    'audit_log' => __DIR__ . '/data/_audit/viewer_access.jsonl',

    // Safety limits
    'max_chunk_bytes' => 65536,           // 64 KB per POST chunk (ESP32 sends 32 KB)
    'max_file_bytes'  => 4 * 1024 * 1024, // 4 MB max per daily CSV (~6x full 24h file)

    // Optional allowlist of device IDs (empty array allows any valid [A-Za-z0-9_-]{1,32})
    'allowed_devices' => [],
];
