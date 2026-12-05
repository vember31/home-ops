# Autopulse

Bridges Sonarr/Radarr events to Plex and Silo.

## Silo target

Autopulse sends Jellyfin-style path updates to Silo's Jellyfin-compatible
listener at `http://silo-app.media.svc.cluster.local:8096`.

Silo implements Jellyfin's `POST /Library/Media/Updated` autoscan endpoint but
not item-level refresh (`POST /Items/{id}/Refresh`), so the target sets
`refresh_metadata: false`. Autopulse then sends one path update per event and
Silo resolves the file to its library.

### Setup

1. In Silo, open **Admin > Sign-in & Security > API Keys** and create a key
   named `Autopulse`, owned by an admin account. Copy the `sa_...` value. Silo
   requires an admin-owned key for the autoscan endpoint.
2. Add `SILO_TOKEN` to the existing `silo` GitLab CI/CD variable, next to the
   other Silo keys:

   ```json
   {
     "SILO_POSTGRES_USER": "silo",
     "SILO_POSTGRES_PASS": "...",
     "SILO_SECRET_KEY": "...",
     "SILO_TOKEN": "sa_..."
   }
   ```

3. Force the ExternalSecret to refresh and let Reloader restart autopulse:

   ```bash
   kubectl -n media annotate externalsecret autopulse \
     force-sync="$(date +%s)" --overwrite
   ```

4. After the next Sonarr or Radarr import, check the event in autopulse's UI at
   `/ui` and the scan in Silo's activity log.

Plex, Silo, Sonarr, and Radarr all see the same `/media` and `/media2` paths,
so the target does not need a `rewrite`.

## Database cleanup

### Autopulse Row Cleanup ###

Run the following query in the autopulse postgres database to leave only the most recent 50 rows.

```
DELETE FROM scan_events
WHERE id NOT IN (
    SELECT id
    FROM scan_events
    ORDER BY event_timestamp DESC
    LIMIT 50
);
```