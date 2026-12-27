# Telegram recovery backups

The backup sender reads Telegram application credentials from
`<MITPANEL_DATA_DIR>/.telegram-api.json` (the directory containing
`settings.json`). Keep this runtime file out of source control and set its mode
to `0600`:

```json
{"api_id": 123456, "api_hash": "your-telegram-api-hash"}
```

The bot token and destination chat ID continue to come from panel settings.
For archives larger than the Bot API's 50 MB limit, the sender first uploads
through MTProto using the bot token. It keeps a private Telethon session in
`.recovery-backups/`, keyed by a hash of the bot token. If MTProto fails, it
sends ordered binary parts of at most 48 MB through Bot API `sendDocument`.

Multipart files are named `mitpanel-recovery-<UTC stamp>.zip.part0001`,
`...part0002`, and so on. Download every part and concatenate them in numeric
order to reconstruct the ZIP. On Linux:

```sh
cat mitpanel-recovery-2026-12-27_10-15-30.zip.part* > mitpanel-recovery.zip
unzip -t mitpanel-recovery.zip
```

The sender persists the highest successfully notified 100 MB size milestone.
Failed sends are retried by the scheduler; a successful alert is not repeated
on later runs.
