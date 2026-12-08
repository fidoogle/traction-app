#!/bin/sh
# Nightly database backup, run by the `backup` service (see docs/BACKUPS.md).
set -u
umask 077

DIR=/backups
KEEP_DAYS=${BACKUP_KEEP_DAYS:-14}
HOUR=${BACKUP_HOUR:-2}

back_up() {
    partial="$DIR/.partial"
    file="$DIR/traction-$(date +%Y%m%d-%H%M%S).dump"
    # A file only gets its real name once it is complete and readable.
    if pg_dump -Fc -f "$partial" && pg_restore --list "$partial" >/dev/null; then
        mv "$partial" "$file"
        echo "Backup written: $file"
        # Old copies are removed only after a new one has succeeded.
        find "$DIR" -name 'traction-*.dump' -mtime +"$KEEP_DAYS" -delete
    else
        rm -f "$partial"
        echo "BACKUP FAILED at $(date)" >&2
    fi
}

while true; do
    # Right away if there is no backup at all, otherwise once a day from HOUR.
    if ! ls "$DIR"/traction-*.dump >/dev/null 2>&1; then
        back_up
    elif [ "$(date +%H)" -ge "$HOUR" ] && ! ls "$DIR/traction-$(date +%Y%m%d)"-*.dump >/dev/null 2>&1; then
        back_up
    fi
    sleep 600
done
