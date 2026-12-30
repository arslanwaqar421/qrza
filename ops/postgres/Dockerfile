# PostgreSQL 16 with pgBackRest for WAL archiving and backups (SAD 10.2).
# Same base as the local stack; pgBackRest runs inside this container because
# PostgreSQL's archive_command does.
FROM postgres:16.16-alpine

RUN apk add --no-cache pgbackrest \
    && install -d -o postgres -g postgres -m 0750 /var/spool/pgbackrest /var/log/pgbackrest /tmp/pgbackrest

COPY pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
