# Backups

The `backup` service in `docker-compose.yml` saves the whole database to
`backups/`, next to the compose file: once when first started, then nightly.
It sends nothing anywhere.

**It is off by default.** To turn it on, add `backup` to `COMPOSE_PROFILES` in
`.env` (for example `COMPOSE_PROFILES=tls,backup`) and run
`docker compose up -d`.

| Setting (`.env`) | What it does | Default |
|---|---|---|
| `BACKUP_HOUR` | Hour of day to back up, in `DEFAULT_TIMEZONE`. | `2` |
| `BACKUP_KEEP_DAYS` | How long the server keeps old backups. | `14` |

`docker compose ps` shows the service as **unhealthy** if there has been no
backup for 26 hours; `docker compose logs backup` says why.

**The files hold everything in the database**, including names, email addresses
and password hashes. Keep copies somewhere only administrators can read.

`.env` is not part of the backup. Keep its values somewhere safe (a password
manager), or be ready to set new ones on a rebuilt server.

## Keep a copy off the server

A backup on the same disk is lost with the server. Copy `backups/` to another
machine. From a Windows PC with SSH access, `deploy/pull-backups.ps1` does it:

```powershell
powershell -File deploy\pull-backups.ps1 -Server root@your-server -KeyFile $HOME\.ssh\your_key
```

Run it daily with Task Scheduler. It checks each copy, logs to
`pull-backups.log`, and fails if the server has stopped making backups.

## Restore

On the server, in the folder with `docker-compose.yml`:

```sh
ls backups
sh deploy/restore.sh backups/traction-YYYYMMDD-HHMMSS.dump
```

It asks you to type `restore`, saves the current data first, then replaces it.
The app is down while it runs.

On a new server: install the app, create `.env`, run `docker compose up -d`,
copy the backup file into `backups/`, and run the same command.
