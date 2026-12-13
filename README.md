# nothing-x

Плагин для [Noctalia](https://noctalia.dev) v5, который управляет наушниками CMF / Nothing прямо из бара: заряд каждого наушника, шумоподавление, прозрачность, эквалайзер и карточка при подключении. Связь с наушниками идёт по фирменному протоколу Nothing X поверх RFCOMM, поэтому приложение Nothing X на телефоне для работы не нужно.

Проверено на **CMF Buds 2a** (прошивка 1.0.1.60, канал 6). Другие модели семейства CMF / Nothing используют тот же протокол, но их набор команд и пресеты могут отличаться.

## Что умеет

- **Шумоподавление**: ANC, прозрачность, выключено; для ANC — уровни High / Adaptive / Mid / Low.
- **Заряд**: левый наушник, правый наушник и кейс (кейс отдаёт уровень, только пока открыт).
- **Эквалайзер**: Balanced, Rock, Electronic, Pop, Vocals, Classical (набор зависит от модели).
- **Виджет бара**: иконка и минимальный заряд; левый клик открывает панель, правый — принудительное обновление.
- **Панель**: крупный заряд, режим шума, пресеты, подключение и отключение.
- **Карточка подключения**: всплывает в стиле Nothing при подключении наушников или открытии кейса и сама исчезает через несколько секунд.
- **Никакой нагрузки без наушников**: пока наушники не подключены, демон только изредка спрашивает BlueZ о состоянии устройства и не открывает RFCOMM.

Вся работа с Bluetooth вынесена в отдельный демон на Python (только стандартная библиотека). Luau-часть плагина рисует интерфейс и отправляет команды через Unix-сокет, поэтому зависший Bluetooth не блокирует бар.

## Скриншот

<p align="center">
  <img src="assets/Screen.png" alt="Панель Nothing X: подключённые CMF Buds 2a, режим шумоподавления и пресеты эквалайзера" width="900">
</p>

## Требования

- Noctalia **5.5+** (плагин объявляет `plugin_api = 48`) и включённые плагины.
- NixOS или другая система с BlueZ; наушники сопряжены (`bluetoothctl devices`).
- Python 3.10+ и утилиты BlueZ `bluetoothctl` / `sdptool` (пакет `bluez`).
- Включённый Bluetooth:

```nix
hardware.bluetooth.enable = true;
services.bluetooth.enable = true;
```

## Установка

### Flake + Home Manager

Добавьте репозиторий во входы флейка:

```nix
{
  inputs.nothing-x.url = "git+https://altlinux.space/dark-siders/Nothing-X-Noctalia.git";
}
```

Подключите модуль и включите плагин:

```nix
{ inputs, ... }:
{
  imports = [ inputs.nothing-x.homeManagerModules.default ];

  programs.nothing-x.enable = true;
}
```

Модуль нужно импортировать **в Home Manager** (`home-manager.sharedModules` или `home.nix`), а не в список NixOS-модулей: в NixOS-конфиге он только объявит опции и предупредит, что ничего не применится.

Что делает модуль:

1. Если Noctalia подключена своим Home Manager-модулем (`programs.noctalia.enable = true`), добавляет репозиторий как `path`-источник плагинов и включает `dark_siders/nothing-x`.
2. Если у модуля Noctalia есть `extraPackages` (модуль из репозитория Noctalia), кладёт туда `python3` и `bluez`, иначе — в `home.packages`.
3. Если конфиг Noctalia ведётся вручную (`settings.toml`, dotfiles) и `programs.noctalia.enable` не включён, источник плагина нужно прописать самому:

```toml
[plugins]
enabled = [ "dark_siders/nothing-x" ]

[[plugins.source]]
name = "nothing-x"
kind = "path"
enabled = true
```

Поле `location` в этом блоке должно указывать на каталог, в который склонирован репозиторий; готовый путь здесь намеренно не приводится.

После пересборки добавьте виджет в бар: **Настройки → Бар → Добавить виджет → Nothing X**, либо вручную в конфиге Noctalia:

```toml
[widget.nothing_x]
type = "dark_siders/nothing-x:buds"

[bar.default]
end = ["nothing_x"]
```

Панель открывается кликом по виджету. Отдельный хоткей вешается на уровне композитора, например в niri:

```kdl
binds {
  Mod+X { spawn "noctalia" "msg" "panel-toggle" "dark_siders/nothing-x:panel"; }
}
```

### Опубликованная версия через git-источник

Если флейк не нужен, репозиторий можно подключить как **git-источник** Noctalia: она сама клонирует его и обновляет по команде. Для этого в корне репозитория лежит `catalog.toml`.

```sh
noctalia msg plugins source add nothing-x git https://altlinux.space/dark-siders/Nothing-X-Noctalia.git
noctalia msg plugins update nothing-x
noctalia msg plugins enable dark_siders/nothing-x
```

Тот же источник в `settings.toml`:

```toml
[[plugins.source]]
name = "nothing-x"
kind = "git"
location = "https://altlinux.space/dark-siders/Nothing-X-Noctalia.git"
enabled = true
```

Для git-источника нужен `git` в `PATH`. Noctalia хранит клон в `~/.local/state/noctalia/plugins/sources/nothing-x` и видит только запушенные коммиты: локальные правки не подхватываются. Для разработки удобнее `kind = "path"` (см. ниже), для повседневного использования — `git`.

### Вручную, без модуля

1. Добавьте **корень этого репозитория** (каталог, внутри которого лежит `nothing-x/`) как `path`-источник плагинов Noctalia (**Настройки → Плагины → Добавить источник**) или прописав его в `settings.toml` (см. блок с `kind = "path"` выше).
2. Включите **Nothing X**.
3. Убедитесь, что Noctalia видит `python3` и `bluetoothctl`. Если Noctalia стоит из NixOS:

```nix
environment.systemPackages = with pkgs; [ python3 bluez ];
# или, если используется Home Manager:
# home.packages = with pkgs; [ python3 bluez ];
```

Если же Noctalia управляется своим Home Manager-модулем, те же пакеты можно положить в `programs.noctalia.extraPackages` (эта опция есть только в модуле из репозитория Noctalia, не в upstream Home Manager).

## Настройки

Параметры плагина лежат в **Настройки → Плагины → Nothing X** (шестерёнка на строке плагина). Если конфиг Noctalia управляется через её Home Manager-модуль, их можно задать декларативно:

```nix
programs.noctalia.settings.plugin_settings."dark_siders/nothing-x" = {
  device_mac = "AA:BB:CC:DD:EE:FF"; # пусто = автопоиск
  poll_seconds = 30;
  auto_connect = true;
  popup_enabled = true;
  popup_seconds = 4;
  accent = "#D71921";
};
```

При ручном `settings.toml` это тот же блок:

```toml
[plugin_settings."dark_siders/nothing-x"]
device_mac = "AA:BB:CC:DD:EE:FF"
poll_seconds = 30
auto_connect = true
popup_enabled = true
popup_seconds = 4
accent = "#D71921"
```

| Ключ | По умолчанию | Что делает |
| --- | --- | --- |
| `device_mac` | пусто | MAC наушников. Пустое значение — искать сопряжённое устройство Nothing / CMF автоматически. |
| `device_name` | пусто | Необязательный фрагмент имени для автопоиска. |
| `rfcomm_channel` | `0` | Ручной RFCOMM-канал. `0` — определять через SDP. Нужен, только если автоопределение ошибается. |
| `poll_seconds` | `30` | Как часто читать заряд и режим при подключённых наушниках. |
| `auto_connect` | `true` | Переподключать наушники при запуске демона. |
| `popup_enabled` | `true` | Показывать карточку при подключении и открытии кейса. |
| `popup_seconds` | `4` | Сколько секунд карточка висит на экране (2–15). |
| `accent` | `#D71921` | Акцентный цвет виджета, панели и карточки. |
| `log_frames` | `true` | Писать каждый кадр протокола в `daemon.log` (для отладки). |

У виджета есть собственные настройки: `bar_battery` (минимальный заряд, левый, правый, кейс или без процентов) и `bar_glyph` (глиф Tabler).

## Шрифты

В комплекте лежит **Doto** (SIL OFL, файл `assets/fonts/Doto.ttf`) — точечно-матричный шрифт для цифр и технических подписей. Он используется всегда и не требует установки.

Для полного стиля Nothing нужны **Ndot 55**, **Ndot 57** и **Nothing Type**. Это проприетарные шрифты, поэтому они не входят в репозиторий. Положите файлы, которыми владеете, с такими именами:

```
nothing-x/assets/fonts/Ndot55.ttf
nothing-x/assets/fonts/Ndot57.ttf
nothing-x/assets/fonts/NothingType.ttf
```

Если плагин ставится через модуль, их удобнее передать декларативно:

```nix
programs.nothing-x.fonts = {
  "Ndot55.ttf" = ./fonts/Ndot55.ttf;
  "Ndot57.ttf" = ./fonts/Ndot57.ttf;
  "NothingType.ttf" = ./fonts/NothingType.ttf;
};
```

Без этих файлов интерфейс работает на Doto и системном гротеске: панель покажет подсказку о недостающих шрифтах, но ничего не сломается.

## Отладка

Каталог данных плагина: `~/.local/state/noctalia/plugins/data/dark_siders/nothing-x` (в нём `state.json`, `daemon.sock`, `daemon.log`). Каталог плагина после установки — материализованная копия в `~/.local/state/noctalia/plugins/materialized/...`; для ручного запуска проще использовать исходники:

```bash
STATE=~/.local/state/noctalia/plugins/data/dark_siders/nothing-x
CLI=./nothing-x/bin/nothingxd

# текущее состояние
python3 -B "$CLI" status --state-dir "$STATE"

# последние строки daemon.log
python3 -B "$CLI" log --state-dir "$STATE" --lines 80

# список найденных устройств Nothing / CMF
python3 -B "$CLI" rpc --state-dir "$STATE" '{"cmd":"devices"}'

# переключить ANC
python3 -B "$CLI" rpc --state-dir "$STATE" '{"cmd":"set_anc","mode":"anc","level":"adaptive"}'

# сменить пресет
python3 -B "$CLI" rpc --state-dir "$STATE" '{"cmd":"set_eq","preset":"rock"}'

# остановить демон
python3 -B "$CLI" stop --state-dir "$STATE"
```

`rpc` без `--no-autostart` сам поднимает демон, если тот не запущен. Демон можно запустить и вручную, чтобы видеть лог в терминале:

```bash
./nothing-x/bin/nothingxd daemon --device-mac AA:BB:CC:DD:EE:FF --log-frames
```

### Если что-то не работает

| Симптом | Что проверить |
| --- | --- |
| `not_paired` | Наушники не сопряжены: `bluetoothctl devices`, затем сопряжение в настройках Bluetooth. |
| `audio_disconnected` | Устройство сопряжено, но аудиопрофиль не поднят. Подключите наушники в системе. |
| `connect_failed` | Наушники заняты телефоном или выключены. Отключите их от телефона и повторите. |
| `daemon_unreachable` | Нет `python3` или `bluetoothctl` в `PATH` Noctalia; проверьте, что пакеты из `programs.nothing-x.packages` (или `home.packages`) реально установлены. |
| Заряд кейса `--` | Это нормально, когда кейс закрыт: уровень кейса доступен только при открытой крышке. |
| Нет данных, хотя Bluetooth подключён | Загляните в `daemon.log`: если RFCOMM не открывается, задайте `rfcomm_channel` вручную (например, `6`). |
| Пустая карточка/панель | Проверьте, что плагин включён, а демон отвечает на `status`; ошибки Luau видны в логе Noctalia. |
| Плагина нет в списке Noctalia | Конфиг Noctalia ведётся руками: добавьте `[[plugins.source]]` и `enabled` в `settings.toml` (см. «Установка»). |
| Предупреждение, что модуль импортирован в NixOS | Перенесите импорт `inputs.nothing-x.homeManagerModules.default` из списка NixOS-модулей в Home Manager (`home-manager.sharedModules` или `home.nix`). |

## Ограничения

- Одно устройство за раз; мультипоинт не отслеживается.
- Обновление прошивки и настройки жестов не поддерживаются.
- Позиция карточки рассчитана на верхний бар (`margins.top = 46` в `plugin.toml`); для нижнего бара поправьте отступ.
- Эквалайзер и уровни ANC зависят от модели: список пресетов задан в `bin/nothingx/protocol.py`.

## Структура

В корне репозитория лежит `catalog.toml` — индекс плагина для git-источников Noctalia.

```
nothing-x/
├── plugin.toml            манифест: настройки, виджет, панель, слой, сервис
├── widget.luau            виджет бара
├── panel.luau             панель
├── popup.luau             карточка подключения (layer)
├── service.luau           сервис: демон, state-канал, попап
├── lib/                   общие модули Luau (пути, шрифты, UI-примитивы)
├── translations/          en.json, ru.json
├── assets/fonts/          Doto + OFL
├── bin/nothingxd          CLI-обёртка демона
├── bin/nothingx/          протокол, BlueZ, RFCOMM, демон, RPC
└── tests/                 офлайн-тесты протокола
```

Формат кадров, команды и парсеры описаны в [docs/protocol.md](docs/protocol.md).

## Лицензия

Код плагина распространяется по MIT. Шрифт Doto — по SIL Open Font License 1.1 (`assets/fonts/Doto-OFL.txt`).
