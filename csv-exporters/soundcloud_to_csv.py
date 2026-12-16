#!/usr/bin/env python3
"""
Экспорт лайков, плейлистов или треков SoundCloud в CSV для LiCloud
(Настройки -> Импорт / Экспорт CSV).

Зависимости: только стандартная библиотека Python 3.

Примеры запуска (при необходимости с включённым VPN):
    # Все лайки профиля
    python soundcloud_to_csv.py https://soundcloud.com/USERNAME

    # Все лайки с привязкой к плейлисту в LiCloud
    python soundcloud_to_csv.py https://soundcloud.com/USERNAME/likes --playlist "SoundCloud Лайки"

    # Публичный плейлист / сет
    python soundcloud_to_csv.py https://soundcloud.com/USERNAME/sets/PLAYLIST_SLUG

    # Загруженные треки артиста
    python soundcloud_to_csv.py https://soundcloud.com/USERNAME --mode tracks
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

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_6) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def http_get(url: str, timeout: int = 15) -> tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/json, text/html, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(), resp.geturl()


def fetch_client_id() -> str:
    html_bytes, _ = http_get("https://soundcloud.com", timeout=15)
    html = html_bytes.decode("utf-8", errors="ignore")
    script_urls = re.findall(r'https://a-v2\.sndcdn\.com/assets/[^\s"\']+\.js', html)

    for js_url in reversed(script_urls[-12:]):
        try:
            js_bytes, _ = http_get(js_url, timeout=15)
            js_text = js_bytes.decode("utf-8", errors="ignore")
            m = re.search(r'client_id\s*[:=]\s*["\']([a-zA-Z0-9]{20,40})["\']', js_text)
            if m:
                return m.group(1)
        except Exception:
            continue

    raise RuntimeError(
        "Не удалось автоматически получить SoundCloud client_id. "
        "Проверьте доступ к soundcloud.com (может требоваться VPN)."
    )


def normalize_url(raw_url: str) -> tuple[str, bool]:
    """Возвращает (нормализованный URL, is_playlist)."""
    url = raw_url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://soundcloud.com/" + url.lstrip("/")

    lower = url.lower()
    if "on.soundcloud.com" in lower or "soundcloud.app.goo.gl" in lower:
        _, final_url = http_get(url, timeout=15)
        url = final_url

    url = re.sub(r"://m\.soundcloud\.com/", "://soundcloud.com/", url, flags=re.IGNORECASE)
    parsed = urllib.parse.urlsplit(url)
    parts = [p for p in parsed.path.split("/") if p]
    if not parts:
        raise ValueError(f"Некорректная ссылка SoundCloud: {raw_url}")

    if len(parts) >= 3 and parts[1].lower() == "sets":
        clean_path = "/" + "/".join(parts[:4])
        # Сохраняем secret_token для приватных ссылок на плейлисты, если есть
        qs = urllib.parse.parse_qs(parsed.query)
        secret = qs.get("secret_token", [None])[0]
        base = f"https://soundcloud.com{clean_path}"
        return (f"{base}?secret_token={urllib.parse.quote(secret)}" if secret else base), True

    return f"https://soundcloud.com/{parts[0]}", False


def resolve_object(url: str, client_id: str) -> dict:
    q = urllib.parse.urlencode({"url": url, "client_id": client_id})
    data, _ = http_get(f"https://api-v2.soundcloud.com/resolve?{q}", timeout=15)
    return json.loads(data.decode("utf-8"))


def split_artist_title(raw_title: str, uploader: str) -> tuple[str, str]:
    title = (raw_title or "").strip()
    artist = (uploader or "").strip()

    for sep in (" — ", " – ", " - "):
        if sep in title:
            left, right = title.split(sep, 1)
            left = left.strip()
            right = right.strip()
            if left and right:
                return left, right

    return artist, title


def fetch_paginated_tracks(endpoint_url: str, client_id: str, wrapped_key: str | None) -> list[dict]:
    tracks: list[dict] = []
    seen_ids: set[int] = set()
    next_url: str | None = endpoint_url
    page = 1

    while next_url:
        if "client_id=" not in next_url:
            sep = "&" if "?" in next_url else "?"
            next_url = f"{next_url}{sep}client_id={urllib.parse.quote(client_id)}"

        data, _ = http_get(next_url, timeout=20)
        payload = json.loads(data.decode("utf-8"))
        collection = payload.get("collection") or []

        for item in collection:
            track = item.get(wrapped_key) if wrapped_key else item
            if not isinstance(track, dict):
                continue
            tid = track.get("id")
            if tid is not None and tid in seen_ids:
                continue
            if tid is not None:
                seen_ids.add(tid)
            tracks.append(track)

        print(f"Страница {page}: собрано треков {len(tracks)}...", file=sys.stderr)
        next_url = payload.get("next_href")
        page += 1

    return tracks


def hydrate_playlist_tracks(playlist_obj: dict, client_id: str) -> list[dict]:
    raw_tracks = playlist_obj.get("tracks") or []
    resolved: dict[int, dict] = {}
    ordered_ids: list[int] = []
    missing_ids: list[int] = []

    for tr in raw_tracks:
        if not isinstance(tr, dict):
            continue
        tid = tr.get("id")
        if tid is None:
            continue
        ordered_ids.append(tid)
        if tr.get("title"):
            resolved[tid] = tr
        else:
            missing_ids.append(tid)

    for i in range(0, len(missing_ids), 40):
        chunk = missing_ids[i : i + 40]
        ids_param = ",".join(str(x) for x in chunk)
        q = urllib.parse.urlencode({"ids": ids_param, "client_id": client_id})
        data, _ = http_get(f"https://api-v2.soundcloud.com/tracks?{q}", timeout=20)
        batch = json.loads(data.decode("utf-8"))
        if isinstance(batch, list):
            for tr in batch:
                if isinstance(tr, dict) and tr.get("id") is not None:
                    resolved[tr["id"]] = tr

    return [resolved[tid] for tid in ordered_ids if tid in resolved]


def make_part_path(out_path: str, part_index: int, total_parts: int) -> str:
    p = pathlib.Path(out_path)
    width = max(2, len(str(total_parts)))
    suffix = p.suffix or ".csv"
    return str(p.with_name(f"{p.stem}_part{part_index:0{width}d}{suffix}"))


def export_to_licloud_csv(
    tracks: list[dict],
    out_path: str,
    playlist_name: str,
    chunk_size: int = 200,
) -> tuple[int, list[tuple[str, int]]]:
    header = ["artist", "title", "genre", "year", "duration_ms", "is_podcast", "playlists"]
    rows: list[list[object]] = []

    for tr in tracks:
        raw_title = (tr.get("title") or "").strip()
        if not raw_title:
            continue
        uploader = ((tr.get("user") or {}).get("username") or "").strip()
        artist, title = split_artist_title(raw_title, uploader)
        genre = (tr.get("genre") or "Music").strip() or "Music"
        created_at = str(tr.get("release_date") or tr.get("created_at") or "")
        year = created_at[:4] if len(created_at) >= 4 and created_at[:4].isdigit() else "2026"
        duration_ms = int(tr.get("full_duration") or tr.get("duration") or 0)
        is_podcast = "true" if duration_ms >= 15 * 60 * 1000 else "false"
        rows.append([artist, title, genre, year, duration_ms, is_podcast, playlist_name])

    if not rows:
        return 0, []

    if chunk_size <= 0 or len(rows) <= chunk_size:
        with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=",", quoting=csv.QUOTE_MINIMAL)
            writer.writerow(header)
            writer.writerows(rows)
        return len(rows), [(out_path, len(rows))]

    total_parts = math.ceil(len(rows) / chunk_size)
    written_files: list[tuple[str, int]] = []
    for idx in range(total_parts):
        chunk = rows[idx * chunk_size : (idx + 1) * chunk_size]
        part_path = make_part_path(out_path, idx + 1, total_parts)
        with open(part_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=",", quoting=csv.QUOTE_MINIMAL)
            writer.writerow(header)
            writer.writerows(chunk)
        written_files.append((part_path, len(chunk)))

    return len(rows), written_files


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", name.strip()).strip("._")
    return cleaned or "export"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Экспорт лайков, плейлистов и треков SoundCloud в CSV для LiCloud"
    )
    parser.add_argument("url", help="Ссылка на профиль SoundCloud (или /likes, или /sets/...)")
    parser.add_argument(
        "--mode",
        choices=("likes", "tracks"),
        default="likes",
        help="Что выгружать из профиля пользователя: likes (по умолчанию) или tracks",
    )
    parser.add_argument("-o", "--output", default="", help="Путь к выходному CSV-файлу")
    parser.add_argument(
        "--playlist",
        default="",
        help="Название плейлиста для колонки playlists в LiCloud",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=200,
        help="Максимум треков в одном CSV-файле (по умолчанию 200; 0 — сохранить одним файлом)",
    )
    parser.add_argument("--client-id", default="", help="Свой SoundCloud client_id (необязательно)")
    args = parser.parse_args()

    try:
        client_id = args.client_id.strip() or fetch_client_id()
        normalized_url, is_playlist = normalize_url(args.url)
        obj = resolve_object(normalized_url, client_id)
        kind = obj.get("kind")

        if is_playlist or kind == "playlist":
            pl_title = (obj.get("title") or "SoundCloud Playlist").strip()
            print(f"Плейлист: {pl_title}", file=sys.stderr)
            tracks = hydrate_playlist_tracks(obj, client_id)
            slug = sanitize_filename(obj.get("permalink") or pl_title)
            default_out = f"soundcloud_playlist_{slug}.csv"
            playlist_col = args.playlist.strip() or pl_title
        elif kind == "user" and obj.get("id"):
            uid = int(obj["id"])
            uname = obj.get("username") or obj.get("permalink") or str(uid)
            print(f"Профиль: {uname} (id={uid}), режим: {args.mode}", file=sys.stderr)
            if args.mode == "likes":
                endpoint = (
                    f"https://api-v2.soundcloud.com/users/{uid}/track_likes"
                    f"?limit=200&linked_partitioning=1&client_id={urllib.parse.quote(client_id)}"
                )
                tracks = fetch_paginated_tracks(endpoint, client_id, wrapped_key="track")
            else:
                endpoint = (
                    f"https://api-v2.soundcloud.com/users/{uid}/tracks"
                    f"?limit=200&linked_partitioning=1&client_id={urllib.parse.quote(client_id)}"
                )
                tracks = fetch_paginated_tracks(endpoint, client_id, wrapped_key=None)
            slug = sanitize_filename(obj.get("permalink") or uname)
            default_out = f"soundcloud_{args.mode}_{slug}.csv"
            playlist_col = args.playlist.strip()
        else:
            raise RuntimeError(f"Неподдерживаемый объект SoundCloud (kind={kind}).")

        out_path = args.output.strip() or default_out
        count, files = export_to_licloud_csv(tracks, out_path, playlist_col, chunk_size=args.chunk_size)
        if len(files) == 1:
            print(f"Готово! Выгружено треков: {count} -> {files[0][0]}")
        else:
            print(f"Готово! Выгружено треков: {count}, разбито на {len(files)} частей:")
            for fp, cnt in files:
                print(f"  - {fp} ({cnt} треков)")
    except urllib.error.HTTPError as e:
        print(f"Ошибка HTTP {e.code}: {e.reason} (проверьте VPN и публичность профиля/плейлиста)", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
