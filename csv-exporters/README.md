# CSV-экспортёры для LiCloud

Набор автономных Python-скриптов для переноса медиатеки, лайков и плейлистов из **SoundCloud**, **Spotify** и **VK Музыки** в формат CSV, полностью совместимый с **LiCloud** (iOS, Android, Desktop).

* **Без установки зависимостей** — используется только стандартная библиотека Python 3 (`3.9+`).
* **Авторазбиение больших библиотек:** по умолчанию каждый скрипт делит выгрузку на части по **200 треков** (`*_part01.csv`, `*_part02.csv`, …), чтобы не качать 5 000–6 000 треков за один раз. Размер части настраивается флагом `--chunk-size` (например, `--chunk-size 100` или `--chunk-size 0`, чтобы сохранить всё в один файл).
* **Формат на выходе:** UTF-8 с BOM (`utf-8-sig`), колонки `artist,title,genre,year,duration_ms,is_podcast,playlists`.
* **Импорт в LiCloud:** откройте **Настройки → Импорт / Экспорт CSV → Выбрать CSV файл** и загружайте части по очереди (в «Медиатеку» или «В плейлист»).

---

## 1. SoundCloud (`soundcloud_to_csv.py`)

Автоматически получает публичный `client_id` и постранично выгружает **все** лайки, треки или плейлисты (даже если их больше 1 000). Если SoundCloud недоступен в вашей сети — включите VPN.

```bash
# Выгрузить все лайки профиля
python soundcloud_to_csv.py https://soundcloud.com/USERNAME

# Выгрузить лайки и сразу привязать к плейлисту в LiCloud
python soundcloud_to_csv.py https://soundcloud.com/USERNAME/likes --playlist "SoundCloud Лайки"

# Выгрузить публичный плейлист / сет
python soundcloud_to_csv.py https://soundcloud.com/USERNAME/sets/PLAYLIST_NAME

# Выгрузить загруженные треки артиста
python soundcloud_to_csv.py https://soundcloud.com/USERNAME --mode tracks -o tracks.csv
```

---

## 2. Spotify (`spotify_to_csv.py`)

Поддерживает 3 способа выгрузки:

### Способ A — Публичный плейлист или альбом по ссылке (без токена, до 100 треков)
```bash
python spotify_to_csv.py https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M
```

### Способ B — Все «Любимые треки» (Liked Songs) или большие/приватные плейлисты (через OAuth-токен)
```bash
# Все лайки без ограничения по количеству
python spotify_to_csv.py --likes --token YOUR_SPOTIFY_ACCESS_TOKEN

# Большой или приватный плейлист целиком
python spotify_to_csv.py https://open.spotify.com/playlist/PLAYLIST_ID --token YOUR_SPOTIFY_ACCESS_TOKEN
```

### Способ C — Конвертация официальной выгрузки Spotify или Exportify CSV
Если вы запросили архив данных в настройках аккаунта Spotify (`YourLibrary.json` / `Playlist1.json`) или выгрузили CSV через Exportify:
```bash
python spotify_to_csv.py --from-file YourLibrary.json -o spotify_library.csv
python spotify_to_csv.py --from-file Playlist1.json -o spotify_playlists.csv
python spotify_to_csv.py --from-file exportify.csv -o licloud_ready.csv
```

---

## 3. VK Музыка (`vk_to_csv.py`)

Поддерживает 3 способа выгрузки:

### Способ A — Без токена, через браузер (самый простой)
1. Откройте `https://vk.com/audios<ВАШ_ID>` в браузере и пролистайте список музыки вниз до конца.
2. Либо сохраните страницу (`Ctrl+S` → «Веб-страница, только HTML» как `audios.html`):
   ```bash
   python vk_to_csv.py --from-html audios.html -o vk_music.csv
   ```
3. Либо выведите JS-сниппет для консоли DevTools (`F12 → Console`), скачайте `vk_music.json` и конвертируйте его:
   ```bash
   python vk_to_csv.py --print-browser-snippet
   python vk_to_csv.py --from-json vk_music.json -o vk_music.csv
   ```

### Способ B — Через VK API токен (например, Kate Mobile token)
Выгружает все аудиозаписи целиком без прокрутки, включая все плейлисты:
```bash
# Все аудиозаписи профиля
python vk_to_csv.py --token YOUR_VK_TOKEN -o vk_music.csv

# Все аудиозаписи + привязка каждого трека к его плейлистам ВК
python vk_to_csv.py --token YOUR_VK_TOKEN --all-playlists -o vk_full.csv

# Конкретный плейлист (для сообщества укажите отрицательный --owner-id)
python vk_to_csv.py --token YOUR_VK_TOKEN --owner-id 123456 --playlist-id 12 --playlist "Мой плейлист"
```
