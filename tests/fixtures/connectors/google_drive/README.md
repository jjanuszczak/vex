# Google Drive connector fixtures

Synthetic, sanitized Drive metadata shapes for credential-free C03 tests.
No real file IDs, names, accounts, tokens, checksums, or view URLs appear
here. Two response shapes are covered:

- `metadata-*.json` — Drive API v3 `files.get` responses using the C03 field
  mask (`id`, `name`, `mimeType`, `version`, `modifiedTime`, `trashed`,
  `size`, `md5Checksum`, `webViewLink`, `capabilities.canDownload`).
- `gwscli-metadata.json` — the pinned `gwscli` 1.0.6.1026726559
  `drive get_file_metadata` response shape (`title`, `fileSize`, `viewUrl`,
  `etag`, `capabilities`), which does not expose `version` or checksums.