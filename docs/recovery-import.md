# Fresh installation from a backup

Run the normal installer on a new server and choose **Install from backup**.
Provide the path to the encrypted `.gpg` recovery archive and its passphrase.
Keep the passphrase in a separate secure location so it remains available if
the original server is lost.

The installer checks for GnuPG and decrypts the archive in an isolated container. It
validates the SQLite database, restores the panel environment and data into a
fresh checkout, and installs matching TLS pairs under `/opt/ssl` when that
directory does not already contain conflicting files. The installer refuses to
overwrite an existing panel installation. A `.db` or database-only `.zip`
can also be imported. These formats require fresh panel configuration.

Host-specific Compose, Nginx, and certificate-renewal files are placed under
`/opt/mit-panel/recovery-review` for review. Check domain names, addresses,
certificate paths, renewal accounts, and hooks before applying them on the
new host. The installer uses the repository's Compose configuration and never
executes archived host configuration or hooks. Keep the review directory
private because it can contain credentials and private keys.

For an encrypted recovery archive, the installer can reuse the entered
passphrase for scheduled backups with explicit approval. It stores the
passphrase in a root-only file and mounts that file read-only into the panel.
Scheduled backups remain disabled if this option is declined. Configure the
host recovery exporter separately if the next archive should include the
reviewed Nginx and certificate-renewal files.

If the install fails after the panel directory is moved into place, inspect
the error and the installed directory before retrying. The restored data is
preserved there. Avoid starting a second instance using the same Telegram bot
tokens while the original panel is active.

## Scheduled Telegram recovery

Telegram uploads require a passphrase file mounted read-only at
`/run/mit-panel-backup-secret`. Create the source file with mode `0600`
and a randomly generated passphrase of at least 12 characters. Keep a
separate offline copy. Do not place this file in the panel data directory,
Git, or the backup archive. Restart the panel after adding the mount.

The encrypted archive includes a consistent database snapshot, panel
environment, settings, application assets and the backend TLS pairs present
under `/etc/ssl`. For deployments with a separate Nginx or certificate
renewal configuration, use `scripts/export_recovery_host.py` on the host
as root to collect only the panel's deployment and renewal files, then mount
its output directory read-only at `/run/mit-panel-recovery`. For example:

```sh
sudo python3 scripts/export_recovery_host.py \
    --output /var/lib/mit-panel/host-export \
    --domain panel.example.com --nginx-cert-directory panel.example.com
```

Run the exporter periodically and after Nginx or certificate changes. It
publishes complete, immutable generations and leaves the previous export
available to in-progress backups. Protect the host export directory as it
contains private keys. The exporter collects the MIT Panel site file
`/etc/nginx/conf.d/mitpanel-tls.conf`; alternate site layouts require a
reviewed panel-specific export.

The most recent encrypted recovery archive stays in
`data/.recovery-backups/latest.gpg`, including when Telegram rejects it or
the archive exceeds the upload limit. Status is displayed in panel
settings. For independent recovery when Telegram is unavailable, copy
the encrypted archive to a separately managed off-host destination.

Browser download produces a database-only ZIP. For full recovery use the
encrypted archive or its local fallback with the terminal installer.
