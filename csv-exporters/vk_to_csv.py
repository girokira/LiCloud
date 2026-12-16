#!/usr/bin/env python3
"""
Экспорт музыки из ВК (VK Music) в CSV-файл для LiCloud
(Настройки -> Импорт / Экспорт CSV).

Зависимости: только стандартная библиотека Python 3.

Поддерживает 3 способа выгрузки:
    1. По токену ВК (например, Kate Mobile token) — выгружает все аудиозаписи и/или плейлисты:
       python vk_to_csv.py --token YOUR_VK_TOKEN
       python vk_to_csv.py --token YOUR_VK_TOKEN --all-playlists

    2. Из сохранённой HTML-страницы «Моя музыка» (Ctrl+S в браузере на vk.com/audios...):
       python vk_to_csv.py --from-html audios.html

    3. Из JSON-файла, выгруженного сниппетом в консоли браузера (DevTools):
       python vk_to_csv.py --from-json vk_music.json
       (чтобы вывести сам JS-сниппет, запустите: python vk_to_csv.py --print-browser-snippet)
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

KATE_UA = "KateMobileAndroid/56 lite-460 (Android 4.4.2; SDK 19; x86; unknown Android SDK built for x86; en)"
VK_API_VERSION = "5.131"

BROWSER_SNIPPET = r"""
// Откройте https://vk.com/audios<ВАШ_ID>, пролистайте список музыки вниз до конца,
// затем вставьте этот код в DevTools -> Console и нажмите Enter — скачается vk_music.json:
(() => {
  const rows = [];
  const seen = new Set();
  document.querySelectorAll('.audio_row[data-audio]').forEach(el => {
    try {
      const a = JSON.parse(el.getAttribute('data-audio'));
      const title = (a[3] || '').trim();
      const artist = (a[4] || '').trim();
      const dur = Number(a[5] || 0);
      const key = (artist + '|' + title).toLowerCase();
      if (title && !seen.has(key)) {
        seen.add(key);
        rows.push({ artist, title, duration_sec: dur });
      }
    } catch (_) {}
  });
  const blob = new Blob([JSON.stringify(rows, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'vk_music.json';
  a.click();
  console.log('Экспортировано треков:', rows.length);
})();
""".strip()


@dataclass
class VkTrack:
    artist: str
    title: str
    duration_ms: int = 0
    playlists: str = ""


def vk_api_call(method: str, params: dict[str, object], token: str) -> dict:
    q = {k: str(v) for k, v in params.items() if v is not None}
    q["access_token"] = token
    q["v"] = VK_API_VERSION
    url = f"https://api.vk.com/method/{method}?{urllib.parse.urlencode(q)}"
    req = urllib.request.Request(url, headers={"User-Agent": KATE_UA})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data:
        err = data["error"]
        raise RuntimeError(f"VK API error {err.get('error_code')}: {err.get('error_msg')}")
    return data.get("response") or {}


def fetch_audio_via_api(
    token: str,
    owner_id: int | None,
    playlist_id: int | None,
    playlist_label: str,
) -> list[VkTrack]:
    rows: list[VkTrack] = []
    offset = 0
    batch_size = 200

    while True:
        params: dict[str, object] = {"count": batch_size, "offset": offset}
        if owner_id is not None:
            params["owner_id"] = owner_id
        if playlist_id is not None:
            params["album_id"] = playlist_id

        resp = vk_api_call("audio.get", params, token)
        items = resp.get("items") or []
        if not items:
            break

        for item in items:
            title = html.unescape(str(item.get("title") or "")).strip()
            artist = html.unescape(str(item.get("artist") or "")).strip()
            if not title:
                continue
            dur_ms = int(item.get("duration") or 0) * 1000
            rows.append(VkTrack(artist=artist, title=title, duration_ms=dur_ms, playlists=playlist_label))

        print(f"VK API: собрано треков {len(rows)}...", file=sys.stderr)
        offset += len(items)
        total = int(resp.get("count") or 0)
        if len(items) < batch_size or (total > 0 and offset >= total):
            break
        time.sleep(0.35)

    return rows


def fetch_all_playlists_via_api(token: str, owner_id: int | None) -> list[VkTrack]:
    uid = owner_id
    if uid is None:
        users = vk_api_call("users.get", {}, token)
        if isinstance(users, list) and users:
            uid = int(users[0]["id"])
        else:
            raise RuntimeError("Не удалось определить owner_id. Передайте --owner-id вручную.")

    all_tracks: dict[tuple[str, str], VkTrack] = {}
    playlists_by_track: dict[tuple[str, str], list[str]] = {}

    # 1. Основная медиатека
    base_tracks = fetch_audio_via_api(token, uid, None, "")
    for t in base_tracks:
        key = (t.artist.lower(), t.title.lower())
        all_tracks.setdefault(key, t)

    # 2. Все плейлисты пользователя
    pl_resp = vk_api_call("audio.getPlaylists", {"owner_id": uid, "count": 100}, token)
    for pl in pl_resp.get("items") or []:
        pl_id = pl.get("id")
        pl_owner = pl.get("owner_id", uid)
        pl_title = html.unescape(str(pl.get("title") or "")).strip()
        if not pl_id or not pl_title:
            continue
        print(f"Плейлист ВК: «{pl_title}»...", file=sys.stderr)
        time.sleep(0.35)
        try:
            pl_tracks = fetch_audio_via_api(token, int(pl_owner), int(pl_id), pl_title)
        except Exception as e:
            print(f"  Пропущен плейлист «{pl_title}»: {e}", file=sys.stderr)
            continue
        for t in pl_tracks:
            key = (t.artist.lower(), t.title.lower())
            all_tracks.setdefault(key, VkTrack(artist=t.artist, title=t.title, duration_ms=t.duration_ms))
            names = playlists_by_track.setdefault(key, [])
            if pl_title not in names:
                names.append(pl_title)

    result: list[VkTrack] = []
    for key, tr in all_tracks.items():
        tr.playlists = ";".join(playlists_by_track.get(key, []))
        result.append(tr)
    return result


def parse_from_html(path: str, playlist_label: str) -> list[VkTrack]:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        text = f.read()

    rows: list[VkTrack] = []
    # Извлекаем data-audio="[id,owner,url,title,artist,duration,...]"
    for raw_attr in re.findall(r'data-audio="(\[.*?\])"', text):
        try:
            arr = json.loads(html.unescape(raw_attr))
            if not isinstance(arr, list) or len(arr) < 6:
                continue
            title = html.unescape(str(arr[3] or "")).strip()
            artist = html.unescape(str(arr[4] or "")).strip()
            dur_ms = int(arr[5] or 0) * 1000
            if title:
                rows.append(VkTrack(artist=artist, title=title, duration_ms=dur_ms, playlists=playlist_label))
        except Exception:
            continue

    return rows


def parse_from_json(path: str, playlist_label: str) -> list[VkTrack]:
    with open(path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)

    items = data if isinstance(data, list) else (data.get("items") or data.get("tracks") or [])
    rows: list[VkTrack] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = html.unescape(str(item.get("title") or item.get("name") or "")).strip()
        artist = html.unescape(str(item.get("artist") or item.get("performer") or "")).strip()
        if not title:
            continue
        dur_ms = int(item.get("duration_ms") or 0)
        if dur_ms <= 0:
            dur_sec = int(item.get("duration_sec") or item.get("duration") or 0)
            dur_ms = dur_sec * 1000
        pl = playlist_label or str(item.get("playlist") or item.get("playlists") or "").strip()
        rows.append(VkTrack(artist=artist, title=title, duration_ms=dur_ms, playlists=pl))
    return rows


def make_part_path(out_path: str, part_index: int, total_parts: int) -> str:
    p = pathlib.Path(out_path)
    width = max(2, len(str(total_parts)))
    suffix = p.suffix or ".csv"
    return str(p.with_name(f"{p.stem}_part{part_index:0{width}d}{suffix}"))


def write_licloud_csv(
    rows: list[VkTrack],
    out_path: str,
    chunk_size: int = 200,
) -> tuple[int, list[tuple[str, int]]]:
    header = ["artist", "title", "genre", "year", "duration_ms", "is_podcast", "playlists"]
    seen: set[tuple[str, str]] = set()
    unique_rows: list[list[object]] = []

    for r in rows:
        key = (r.artist.lower(), r.title.lower())
        if not r.title or key in seen:
            continue
        seen.add(key)
        is_pod = "true" if r.duration_ms >= 15 * 60 * 1000 else "false"
        unique_rows.append([r.artist, r.title, "Music", "2026", r.duration_ms, is_pod, r.playlists])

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


def main() -> None:
    parser = argparse.ArgumentParser(description="Экспорт музыки из ВК в CSV для LiCloud")
    parser.add_argument("--token", default="", help="Токен ВК с доступом к audio (например, Kate Mobile)")
    parser.add_argument("--owner-id", type=int, default=None, help="ID пользователя или сообщества (со знаком -)")
    parser.add_argument("--playlist-id", type=int, default=None, help="ID конкретного плейлиста ВК")
    parser.add_argument("--all-playlists", action="store_true", help="Выгрузить все треки + привязки ко всем плейлистам")
    parser.add_argument("--from-html", default="", help="Путь к сохранённой HTML-странице vk.com/audios...")
    parser.add_argument("--from-json", default="", help="Путь к JSON-файлу из браузерного сниппета")
    parser.add_argument("--print-browser-snippet", action="store_true", help="Показать JS-сниппет для консоли браузера")
    parser.add_argument("-o", "--output", default="vk_music.csv", help="Путь к выходному CSV-файлу")
    parser.add_argument("--playlist", default="", help="Имя плейлиста для колонки playlists в LiCloud")
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=200,
        help="Максимум треков в одном CSV-файле (по умолчанию 200; 0 — сохранить одним файлом)",
    )
    args = parser.parse_args()

    if args.print_browser_snippet:
        print(BROWSER_SNIPPET)
        return

    try:
        pl_label = args.playlist.strip()
        if args.from_html:
            rows = parse_from_html(args.from_html, pl_label)
        elif args.from_json:
            rows = parse_from_json(args.from_json, pl_label)
        elif args.token.strip():
            token = args.token.strip()
            if args.all_playlists:
                rows = fetch_all_playlists_via_api(token, args.owner_id)
            else:
                rows = fetch_audio_via_api(token, args.owner_id, args.playlist_id, pl_label)
        else:
            parser.print_help()
            sys.exit(1)

        if not rows:
            raise RuntimeError("Треки не найдены. Проверьте входные данные или права доступа.")

        count, files = write_licloud_csv(rows, args.output, chunk_size=args.chunk_size)
        if len(files) == 1:
            print(f"Готово! Выгружено треков: {count} -> {files[0][0]}")
        else:
            print(f"Готово! Выгружено треков: {count}, разбито на {len(files)} частей:")
            for fp, cnt in files:
                print(f"  - {fp} ({cnt} треков)")
    except urllib.error.HTTPError as e:
        print(f"Ошибка HTTP {e.code}: {e.reason}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
