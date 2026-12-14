# Back up and restore the database

The measurements cannot be collected again, so copy them regularly to another place. The commands run
on the server, in the folder with `compose.yaml`. `tests/test_compose.py` runs exactly these commands
in the CI.

The dump contains household consumption, which shows when somebody is at home. Encrypt it before it
leaves the house.

## Dump

The logger can keep running.

```bash
docker compose exec database pg_dump -U pv_insight -Fc -f /tmp/pv_insight.dump pv_insight
docker compose cp database:/tmp/pv_insight.dump pv_insight.dump
docker compose exec database rm /tmp/pv_insight.dump
```

`pg_dump` warns about circular foreign keys in the tables `hypertable`, `chunk` and
`continuous_agg`. These are TimescaleDB's own tables, and the warning can be ignored.

## Restore

The database image needs the same TimescaleDB version as the one the dump comes from. Update only
after the restore.

Restore into a second database first, so that nothing is lost if the dump turns out to be damaged.
On another computer, start the stack there first. Copy the dump into the container and create the
new database:

```bash
docker compose cp pv_insight.dump database:/tmp/pv_insight.dump
docker compose exec database createdb -U pv_insight pv_insight_restored
```

TimescaleDB has to be told before and after the restore. Do not use `pg_restore` with `--jobs`, this
does not restore TimescaleDB's own tables correctly.

```bash
docker compose exec database psql -U pv_insight -d pv_insight_restored -c "CREATE EXTENSION IF NOT EXISTS timescaledb"
docker compose exec database psql -U pv_insight -d pv_insight_restored -c "SELECT timescaledb_pre_restore()"
docker compose exec database pg_restore -U pv_insight -d pv_insight_restored --exit-on-error /tmp/pv_insight.dump
docker compose exec database psql -U pv_insight -d pv_insight_restored -c "SELECT timescaledb_post_restore()"
```

Check the number of rows and the period:

```bash
docker compose exec database psql -U pv_insight -d pv_insight_restored -c "SELECT count(*), min(time), max(time) FROM measurements"
```

If that looks right, stop the logger and let the restored database take the place of the old one. All
other programs that use the database have to be disconnected as well, otherwise the renaming fails.

The old database stays as `pv_insight_old`. **Rows stored after the dump are only there**, not in the
restored database.

```bash
docker compose stop logger
docker compose exec database psql -U pv_insight -d postgres -c "ALTER DATABASE pv_insight RENAME TO pv_insight_old"
docker compose exec database psql -U pv_insight -d postgres -c "ALTER DATABASE pv_insight_restored RENAME TO pv_insight"
docker compose start logger
docker compose exec database rm /tmp/pv_insight.dump
```

Once you do not need the old database any more, delete it. This cannot be undone:
`docker compose exec database dropdb -U pv_insight pv_insight_old`
