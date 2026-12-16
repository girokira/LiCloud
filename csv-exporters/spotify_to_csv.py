#!/usr/bin/env python3
"""
Экспорт треков Spotify (публичные плейлисты/альбомы, «Любимые треки» по токену,
официальный архив данных YourLibrary.json / Playlist1.json или Exportify CSV)
в CSV-файл для LiCloud (Настройки -> Импорт / Экспорт CSV).

Зависимости: только стандартная библиотека Python 3.

Примеры запуска:
    # 1. Публичный плейлист или альбом по ссылке (без токена, до 100 треков)
    python spotify_to_csv.py https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M

    # 2. «Любимые треки» (Liked Songs) через OAuth Access Token (без лимита треков)
    python spotify_to_csv.py --likes --token YOUR_SPOTIFY_ACCESS_TOKEN

    # 3. Большой плейлист (>100 треков) или приватный плейлист через токен
    python spotify_to_csv.py https://open.spotify.com/playlist/ID --token YOUR_SPOTIFY_ACCESS_TOKEN

    # 4. Конвертация официальной выгрузки Spotify (YourLibrary.json / Playlist1.json) или Exportify CSV
    python spotify_to_csv.py --from-file YourLibrary.json -o spotify_library.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_6) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@dataclass
class TrackRow:
    artist: str
    title: str
    genre: str = "Music"
    year: str = "2026"
    duration_ms: int = 0
    is_podcast: bool = False
    playlists: str = ""


def http_get_bytes(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> bytes:
    hdrs = {"User-Agent": UA}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_spotify_resource(raw_url: str) -> tuple[str, str]:
    """Извлекает ('playlist'|'album'|'track', id) из URL или spotify:URI."""
    s = raw_url.strip()
    m_uri = re.match(r"^spotify:(playlist|album|track):([a-zA-Z0-9]+)$", s)
    if m_uri:
        return m_uri.group(1), m_uri.group(2)

    m_url = re.search(r"open\.spotify\.com/(?:intl-[a-z-]+/)?(playlist|album|track)/([a-zA-Z0-9]+)", s)
    if m_url:
        return m_url.group(1), m_url.group(2)

    raise ValueError(f"Некорректная ссылка Spotify: {raw_url}")


def fetch_public_via_embed(kind: str, item_id: str, playlist_override: str) -> tuple[str, list[TrackRow]]:
    """Читает публичный плейлист/альбом Spotify без OAuth-токена через embed-страницу."""
    embed_url = f"https://open.spotify.com/embed/{kind}/{item_id}"
    html = http_get_bytes(embed_url).decode("utf-8", errors="ignore")

    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError(
            "Не удалось прочитать страницу Spotify Embed. "
            "Проверьте VPN, публичность ссылки или передайте --token."
        )

    data = json.loads(m.group(1))
    entity = (
        data.get("props", {})
        .get("pageProps", {})
        .get("state", {})
        .get("data", {})
        .get("entity", {})
    )
    if not isinstance(entity, dict) or not entity:
        raise RuntimeError("Плейлист/альбом приватный или не найден.")

    name = (entity.get("name") or entity.get("title") or f"Spotify_{item_id}").strip()
    pl_label = playlist_override or (name if kind == "playlist" else "")
    raw_list = entity.get("trackList") or []

    rows: list[TrackRow] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        artist = (item.get("subtitle") or "").strip().replace("\u00a0", " ")
        if not title:
            continue
        dur = int(item.get("duration") or 0)
        rows.append(
            TrackRow(
                artist=artist,
                title=title,
                duration_ms=dur,
                is_podcast=dur >= 15 * 60 * 1000,
                playlists=pl_label,
            )
        )

    if len(rows) >= 100:
        print(
            "Примечание: режим без токена ограничен 100 треками. "
            "Для полного списка передайте --token <SPOTIFY_ACCESS_TOKEN>.",
            file=sys.stderr,
        )
    return name, rows


def spotify_api_get(url: str, token: str) -> dict:
    raw = http_get_bytes(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    return json.loads(raw.decode("utf-8"))


def parse_api_track(tr: dict, playlist_label: str) -> TrackRow | None:
    if not isinstance(tr, dict):
        return None
    title = (tr.get("name") or "").strip()
    if not title:
        return None
    artists = [
        (a.get("name") or "").strip()
        for a in (tr.get("artists") or [])
        if isinstance(a, dict) and (a.get("name") or "").strip()
    ]
    artist_str = ", ".join(artists)
    album = tr.get("album") or {}
    rel_date = str(album.get("release_date") or "")
    year = rel_date[:4] if len(rel_date) >= 4 and rel_date[:4].isdigit() else "2026"
    dur = int(tr.get("duration_ms") or 0)
    is_ep = tr.get("type") == "episode" or dur >= 15 * 60 * 1000
    return TrackRow(
        artist=artist_str,
        title=title,
        year=year,
        duration_ms=dur,
        is_podcast=is_ep,
        playlists=playlist_label,
    )


def fetch_liked_tracks_api(token: str, playlist_label: str) -> list[TrackRow]:
    rows: list[TrackRow] = []
    next_url: str | None = "https://api.spotify.com/v1/me/tracks?limit=50"
    page = 1

    while next_url:
        payload = spotify_api_get(next_url, token)
        for item in payload.get("items") or []:
            row = parse_api_track((item or {}).get("track"), playlist_label)
            if row:
                rows.append(row)
        print(f"Страница {page}: собрано треков {len(rows)}...", file=sys.stderr)
        next_url = payload.get("next")
        page += 1
    return rows


def fetch_playlist_api(playlist_id: str, token: str, playlist_override: str) -> tuple[str, list[TrackRow]]:
    meta = spotify_api_get(f"https://api.spotify.com/v1/playlists/{playlist_id}?fields=name", token)
    pl_name = (meta.get("name") or f"Spotify_{playlist_id}").strip()
    pl_label = playlist_override or pl_name

    rows: list[TrackRow] = []
    next_url: str | None = f"https://api.spotify.com/v1/playlists/{playlist_id}/tracks?limit=100"
    page = 1
    while next_url:
        payload = spotify_api_get(next_url, token)
        for item in payload.get("items") or []:
            row = parse_api_track((item or {}).get("track"), pl_label)
            if row:
                rows.append(row)
        print(f"Страница {page}: собрано треков {len(rows)}...", file=sys.stderr)
        next_url = payload.get("next")
        page += 1
    return pl_name, rows


def fetch_album_api(album_id: str, token: str, playlist_override: str) -> tuple[str, list[TrackRow]]:
    meta = spotify_api_get(f"https://api.spotify.com/v1/albums/{album_id}", token)
    alb_name = (meta.get("name") or f"Album_{album_id}").strip()
    rel_date = str(meta.get("release_date") or "")
    year = rel_date[:4] if len(rel_date) >= 4 and rel_date[:4].isdigit() else "2026"
    pl_label = playlist_override

    rows: list[TrackRow] = []
    tracks_obj = meta.get("tracks") or {}
    items = list(tracks_obj.get("items") or [])
    next_url: str | None = tracks_obj.get("next")
    while next_url:
        payload = spotify_api_get(next_url, token)
        items.extend(payload.get("items") or [])
        next_url = payload.get("next")

    for tr in items:
        row = parse_api_track(tr, pl_label)
        if row:
            row.year = year
            rows.append(row)
    return alb_name, rows


def load_from_local_file(path: str, playlist_override: str) -> list[TrackRow]:
    """Конвертирует YourLibrary.json / Playlist1.json (Spotify Data Export) или Exportify CSV."""
    if path.lower().endswith(".csv"):
        rows: list[TrackRow] = []
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for r in reader:
                low = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
                title = low.get("track name") or low.get("title") or low.get("name") or ""
                artist = (
                    low.get("artist name(s)")
                    or low.get("artist name")
                    or low.get("artist")
                    or low.get("artists")
                    or ""
                )
                if not title:
                    continue
                dur = 0
                raw_dur = low.get("duration (ms)") or low.get("duration_ms") or ""
                if raw_dur.isdigit():
                    dur = int(raw_dur)
                rel = low.get("release date") or low.get("year") or ""
                year = rel[:4] if len(rel) >= 4 and rel[:4].isdigit() else "2026"
                pl = playlist_override or low.get("playlists") or low.get("playlist") or ""
                rows.append(TrackRow(artist=artist, title=title, year=year, duration_ms=dur, playlists=pl))
        return rows

    with open(path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)

    rows = []
    # Формат YourLibrary.json: {"tracks": [{"artist": "...", "album": "...", "track": "..."}]}
    if isinstance(data, dict) and isinstance(data.get("tracks"), list):
        for tr in data["tracks"]:
            if not isinstance(tr, dict):
                continue
            title = (tr.get("track") or tr.get("trackName") or tr.get("name") or "").strip()
            artist = (tr.get("artist") or tr.get("artistName") or "").strip()
            if title:
                rows.append(TrackRow(artist=artist, title=title, playlists=playlist_override))
        return rows

    # Формат Playlist1.json: {"playlists": [{"name": "...", "items": [{"track": {"trackName": ..., "artistName": ...}}]}]}
    if isinstance(data, dict) and isinstance(data.get("playlists"), list):
        for pl in data["playlists"]:
            if not isinstance(pl, dict):
                continue
            pl_name = playlist_override or (pl.get("name") or "").strip()
            for entry in pl.get("items") or []:
                tr = (entry or {}).get("track") or entry
                if not isinstance(tr, dict):
                    continue
                title = (tr.get("trackName") or tr.get("track") or tr.get("name") or "").strip()
                artist = (tr.get("artistName") or tr.get("artist") or "").strip()
                if title:
                    rows.append(TrackRow(artist=artist, title=title, playlists=pl_name))
        return rows

    raise ValueError("Неизвестная структура файла. Ожидается YourLibrary.json, Playlist1.json или Exportify CSV.")


def make_part_path(out_path: str, part_index: int, total_parts: int) -> str:
    p = pathlib.Path(out_path)
    width = max(2, len(str(total_parts)))
    suffix = p.suffix or ".csv"
    return str(p.with_name(f"{p.stem}_part{part_index:0{width}d}{suffix}"))


def write_licloud_csv(
    rows: list[TrackRow],
    out_path: str,
    chunk_size: int = 200,
) -> tuple[int, list[tuple[str, int]]]:
    header = ["artist", "title", "genre", "year", "duration_ms", "is_podcast", "playlists"]
    seen: set[tuple[str, str, str]] = set()
    unique_rows: list[list[object]] = []

    for r in rows:
        key = (r.artist.lower(), r.title.lower(), r.playlists.lower())
        if key in seen or not r.title:
            continue
        seen.add(key)
        unique_rows.append([
            r.artist,
            r.title,
            r.genre,
            r.year,
            r.duration_ms,
            "true" if r.is_podcast else "false",
            r.playlists,
        ])

    if not unique_rows:
        return 0, []

    if chunk_size <= 0 or len(unique_rows) <= chunk_size:
        with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=",", quoting=csv.QUOTE_MINIMAL)
            writer.writerow(header)
            writer.writerows(unique_rows)
        return len(unique_rows), [(out_path, len(unique_rows))]

    total_parts = math.ceil(len(unique_rows) / chunk_size)
    written_files: list[tuple[str, int]] = []
    for idx in range(total_parts):
        chunk = unique_rows[idx * chunk_size : (idx + 1) * chunk_size]
        part_path = make_part_path(out_path, idx + 1, total_parts)
        with open(part_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=",", quoting=csv.QUOTE_MINIMAL)
            writer.writerow(header)
            writer.writerows(chunk)
        written_files.append((part_path, len(chunk)))

    return len(unique_rows), written_files


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", name.strip()).strip("._")
    return cleaned or "spotify_export"


def main() -> None:
    parser = argparse.ArgumentParser(description="Экспорт треков Spotify в CSV для LiCloud")
    parser.add_argument("url", nargs="?", default="", help="Ссылка на плейлист или альбом Spotify")
    parser.add_argument("--likes", action="store_true", help="Выгрузить «Любимые треки» (нужен --token)")
    parser.add_argument("--token", default="", help="Spotify OAuth Access Token (Bearer)")
    parser.add_argument(
        "--from-file",
        default="",
        help="Конвертировать YourLibrary.json, Playlist1.json или Exportify CSV",
    )
    parser.add_argument("-o", "--output", default="", help="Путь к выходному CSV-файлу")
    parser.add_argument("--playlist", default="", help="Имя плейлиста для колонки playlists в LiCloud")
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=200,
        help="Максимум треков в одном CSV-файле (по умолчанию 200; 0 — сохранить одним файлом)",
    )
    args = parser.parse_args()

    try:
        token = args.token.strip()
        pl_override = args.playlist.strip()

        if args.from_file:
            rows = load_from_local_file(args.from_file, pl_override)
            default_out = "spotify_converted.csv"
        elif args.likes:
            if not token:
                raise ValueError("Для выгрузки «Любимых треков» укажите --token <SPOTIFY_ACCESS_TOKEN>.")
            rows = fetch_liked_tracks_api(token, pl_override)
            default_out = "spotify_likes.csv"
        elif args.url:
            kind, item_id = parse_spotify_resource(args.url)
            if token:
                if kind == "playlist":
                    name, rows = fetch_playlist_api(item_id, token, pl_override)
                elif kind == "album":
                    name, rows = fetch_album_api(item_id, token, pl_override)
                else:
                    tr = spotify_api_get(f"https://api.spotify.com/v1/tracks/{item_id}", token)
                    row = parse_api_track(tr, pl_override)
                    name, rows = (row.title if row else item_id), ([row] if row else [])
            else:
                name, rows = fetch_public_via_embed(kind, item_id, pl_override)
            default_out = f"spotify_{sanitize_filename(name)}.csv"
        else:
            parser.print_help()
            sys.exit(1)

        out_path = args.output.strip() or default_out
        count, files = write_licloud_csv(rows, out_path, chunk_size=args.chunk_size)
        if len(files) == 1:
            print(f"Готово! Выгружено треков: {count} -> {files[0][0]}")
        else:
            print(f"Готово! Выгружено треков: {count}, разбито на {len(files)} частей:")
            for fp, cnt in files:
                print(f"  - {fp} ({cnt} треков)")
    except urllib.error.HTTPError as e:
        print(f"Ошибка HTTP {e.code}: {e.reason} (проверьте VPN и срок действия --token)", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
