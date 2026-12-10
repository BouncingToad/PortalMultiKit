"""All image versions in ONE place. Nothing runs on "latest": an update changes this file (a new kit release), and
`portal-ctl update` applies it with a backup first and `portal-ctl rollback` goes back. Verified to exist on 2026-12-07
(docker manifest inspect); the multi-arch manifests carry amd64 and arm64.
"""
IMG = {
    "dozzle": "docker.io/amir20/dozzle:v10",
    "arcane": "ghcr.io/getarcaneapp/manager:v3.2.1",
    "dockerproxy": "docker.io/tecnativa/docker-socket-proxy:v0.4.1",
    "pihole": "docker.io/pihole/pihole:2026.11.0",
    "qbittorrent": "lscr.io/linuxserver/qbittorrent:5.3.1_v2.1.3-ls492",
    "gluetun": "docker.io/qmcgaw/gluetun:v3.41.0",
    "bazarr": "lscr.io/linuxserver/bazarr:v1.6.2-ls375",
    "jellyfin": "lscr.io/linuxserver/jellyfin:12.4ubu2604-ls62",
    "plex": "lscr.io/linuxserver/plex:1.43.6.11212-fa660d0cd-ls336",
    "it-tools": "docker.io/corentinth/it-tools:2024.10.22-7ca5933",
    "seerr": "ghcr.io/seerr-team/seerr:v3.5.2",
    "prowlarr": "lscr.io/linuxserver/prowlarr:3.1.0.5799-ls171",
    "sonarr": "lscr.io/linuxserver/sonarr:4.0.20.3014-ls8",
    "radarr": "lscr.io/linuxserver/radarr:7.0.3.10918-ls329",
    "lidarr": "lscr.io/linuxserver/lidarr:3.1.6.5079-ls51",
    "duckdns": "lscr.io/linuxserver/duckdns:947d287b-ls101",
    "flaresolverr": "ghcr.io/flaresolverr/flaresolverr:v3.4.6",
    "postgres16": "docker.io/library/postgres:16-alpine",
    "postgres18": "docker.io/library/postgres:18-alpine",
    "redis": "docker.io/library/redis:7-alpine",
    "caddy": "docker.io/library/caddy:2-alpine",
    "cloudflared": "docker.io/cloudflare/cloudflared:2026.11.2",
    "cloudflare-ddns": "docker.io/favonia/cloudflare-ddns:1",
    "python": "docker.io/library/python:3.13-alpine",
    "kuma": "docker.io/louislam/uptime-kuma:2",
    "timemachine": "docker.io/mbentley/timemachine:smb",
    "stirling": "docker.io/stirlingtools/stirling-pdf:3.5.0",
    "technitium": "docker.io/technitium/dns-server:15.6.2",
    "vaultwarden": "ghcr.io/dani-garcia/vaultwarden:1.37.5-alpine",
    "immich-postgres": "ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0",
    "k7": "ghcr.io/kaybi-gh/k7:1.19.1",
    "mealie": "ghcr.io/mealie-recipes/mealie:v3.31.0",
    "paperless": "ghcr.io/paperless-ngx/paperless-ngx:3.5.1",
    "recyclarr": "ghcr.io/recyclarr/recyclarr:8",
    "wg-easy": "ghcr.io/wg-easy/wg-easy:15",
    "curl": "docker.io/curlimages/curl:8.11.1",
}
# Compose variables in .env. Installed versions are frozen in /opt/portal/versions.lock.json: only `portal-ctl update` moves them to this file's
# values, `portal-ctl rollback` moves them back. Major-only tags (caddy:2, postgres:16, ...) float on update; rollback restores the exact image ids. Nextcloud: a MAJOR tag, because Nextcloud can only
# be upgraded one major version at a time; moving "stable" jumps whole majors.
TAGS = {"AUTHENTIK_TAG": "2026.8.7", "NEXTCLOUD_TAG": "34-apache", "IMMICH_VERSION": "v3.4.2"}
