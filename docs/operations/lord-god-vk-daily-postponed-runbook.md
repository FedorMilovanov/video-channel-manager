# Господь Бог — Сила Моя: ежедневные отложенные посты ВКонтакте

Статус: **GitHub Actions, ручной двухэтапный запуск**. Поддерживаемый путь —
workflow [`.github/workflows/lord-god-vk-postponed-wave.yml`](../../.github/workflows/lord-god-vk-postponed-wave.yml):
сначала `action=prepare`, затем отдельным запуском `action=apply`. Единственный
писатель в VK — `video-manager wave` с адаптером `vk.lord_god.postponed_wall`
(policy `vk-lord-god-postponed-wall-v4`). Расписания (`schedule`) у workflow нет:
один успешный apply передаёт VK всю отложенную волну, дальше посты публикует сам VK.

## Точная цель

| Поле | Значение |
| --- | --- |
| `project_key` | `lord-god-strength` |
| Сообщество | `60805374` (`† Господь Бог - Сила Моя! †`) |
| `owner_id` | `-60805374` |
| Публичная ссылка | https://vk.ru/the_lord_god_is_my_strength |
| VK Видео | https://vkvideo.ru/@the_lord_god_is_my_strength |
| Credential alias | `vk-lord-god-community-key` (только он) |
| GitHub Environment | `The_Lord_God_VK` |
| Environment secret | `LORD_SECRET` (ключ доступа сообщества с правом `wall`) |
| Владеющий issue восстановления | #662 |

## Каденция на ~60 дней

Сборщик `scripts/build_lord_god_content_backlog_v2.py` раскладывает слоты по
московскому времени без коллизий:

| Тип поста | Когда | Источник |
| --- | --- | --- |
| Видео из VK Видео (реклама видео вложением) | каждый день, 19:00 | свежий read-only аудит стены: только `unposted`, длительность ≥ 120 с, просмотры ≤ 1500, ротация по спикерам (МакАртур, Спраул, Вошер, Бики, Сперджен, Коломийцев); упоминание Лоусона/Lawson в заголовке исключает ролик из автоматического подбора до отдельной контекстной редакционной проверки |
| Цитаты богословов | пн/ср/пт, 12:00 | только Telegram-посты со статусом `published` + `provider_effect=verified` в durable ledger очереди depth-v3 |
| Историческая статья | вт, 13:00 | только опубликованный+верифицированный исторический пост; `--historical-text-mode full` даёт полный текст (лимит стены 15 000) |

При durable данных state-ref на 2026-10-23 расчётная волна: до 60 видео,
24 опубликованные карточки depth-v3 (Telegram-сообщения `1534`–`1581`) и
1 полная историческая статья (Сперджен, Down-Grade, Telegram `1516`). Фактическое
число операций всегда берётся из свежего аудита и summary конкретного prepare:
если подходящих видео меньше, план будет меньше. Тексты, ещё не опубликованные
в Telegram, в отбор **не попадают** (#654): они становятся eligible только после
`published+verified` записи в ledger, и волна пересобирается.

Ограничение на автоматический выбор Лоусона относится только к новым видео-слотам. Уже опубликованные записи и законный исторический архив не удаляются; смешанные Q&A и документальные материалы рассматриваются отдельно. Проверка заголовка — консервативный предварительный отбор, а не доказательство состава выступающих.

**Полоса `text-only` (текущий режим ключа сообщества).** Ключ сообщества не
может читать `wall.get`/`video.get` (VK error 27 для group auth), поэтому
prepare с `lane=text-only` не строит аудит и не включает видео-слоты: волна
состоит из цитат (пн/ср/пт 12:00) и исторической статьи (вт 13:00) — до
25 операций. Повторный автоматический выбор первых 24 цитат запрещён: в
prepare для text-only/full передайте `text_source_ids` — точные ID только новых
текстов после сверки с ранее опубликованными и отложенными постами и журналами
apply. Пустой ввод, дубликаты ID, не опубликованный в Telegram источник или
неполное покрытие запрошенных ID приводят к отказу подготовки. Для full без
текстов укажите `none`. Это явный выбор, а не доказательство отсутствия
дубликата на стене. Перед apply оператор обязан открыть в VK вкладку
«Отложенные» сообщества и убедиться, что там нет уже запланированных копий
этих текстов (кроме ожидаемых). Видео-слоты вернутся только с пользовательским
read-путём (`lane=full`).

**Полоса `charnock` (текстовая серия).** Prepare с `lane=charnock` берёт
13 готовых статей цикла Стивена Чарнока «О бытии Бога»
(`content/telegram/lordchrist/telegraph-v1/charnock/`), режет каждую по
разделам на посты ≤ 15 000 знаков (`build_lord_god_charnock_vk_posts.py`) и
раскладывает части по будням в 13:00 МСК (`prepare_lord_god_article_wave.py`).
Обложки статей привязаны только как evidence: загрузить фото на стену
ключом сообщества нельзя — живой apply `40197033579` доказал, что
`photos.getWallUploadServer` недоступен с group auth (VK error 27), поэтому
серия идёт текстом, как и полоса `text-only`. Apply — тот же, с точным
digest-подтверждением и журналом волны.

**Частичный apply и resume.** Если apply встал на ошибке VK 214 («на это
время уже запланирован пост»), часть операций уже в отложке. Повторять тот
же план нельзя: готовьте resume-prepare с `skip_posts` = числу `succeeded`
в журнале apply и `occupied_dates` — датами (через запятую), чьи слоты
13:00 уже заняты на стене (ключ сообщества стену не читает, занятость
объявляет оператор). Пример из жизни: слот вт 27.10.2026 13:00 занимает
статья Сперджена из первой волны.

## Одноразовая настройка

### 1. Ключ доступа сообщества «Господь Бог»

Старый общий токен (алиасы `legendary-poet` / `default`, сторонний
`client_id=2685278`) находится в карантине (#662,
[`vk-credential-quarantine.md`](vk-credential-quarantine.md)): его нельзя
переносить в GitHub, «проверять ещё раз», ротировать алиасом или обходить
ожиданием. Policy v4 отклоняет этот алиас до любого provider-вызова.

Поддерживаемый credential — **ключ доступа самого сообщества** 60805374:
в интерфейсе VK откройте сообщество → `Управление → Дополнительно →
Работа с API → Ключи доступа → Создать ключ` и включите право **«Стена»**
(фактически выданный ключ также несёт `photos, docs, messages, manage,
stories, market`). Значение ключа — секрет: не присылайте его в чат, не
кладите в Git, issue, workflow inputs или артефакты.

24.10.2026 ключ проверен read-only пробником (workflow
`legendary-poet-vk-group-key-probe.yml`, target `lord-god`):
`groups.getTokenPermissions` вернул `wall` в списке прав, а
`groups.getById` подтвердил сообщество `60805374`
(`the_lord_god_is_my_strength`). Provider writes при проверке: 0.

### 2. GitHub Environment и секрет

Один раз в репозитории:

1. `Settings → Environments`, имя ровно `The_Lord_God_VK`.
2. В `Deployment branches and tags` выберите `Selected branches` и разрешите
   только `main`.
3. Включите `Required reviewers` и укажите оператора, который утверждает
   production-запуски.
4. В `Environment secrets` добавьте `LORD_SECRET` и вставьте только ключ
   сообщества из шага 1.

Workflow доступен для ручного запуска только после merge в `main`. Оба job —
и `prepare`, и `apply` — ссылаются на этот Environment, поэтому GitHub запросит
approval перед каждым из них; секрет при этом остаётся внутри runner и не
попадает в логи, Git или артефакты.

## Этап 1 — prepare (без provider-записи)

В GitHub: `Actions → Lord God VK postponed wave → Run workflow`, ветка `main`:

- `action=prepare`;
- `lane=text-only` (по умолчанию) — текстовые посты ключом сообщества;
  `lane=charnock` — серия Чарнока частями, текстом (будни 13:00);
  `lane=full` требует пользовательского аудита и сейчас не используется;
- `start_date` можно оставить пустым — workflow возьмёт ближайший будущий
  понедельник по Europe/Moscow; либо укажите будущий понедельник `YYYY-MM-DD`;
- `text_source_ids` для text-only/full — сверенные новые publication_id через
  запятую (только для full без текстов допустимо `none`).

Утвердите Environment deployment. Workflow выполнит строго по порядку:

1. импортирует секрет в ephemeral `VCM_DATA_DIR` алиасом
   `vk-lord-god-community-key` (`community-key-login` сам валидирует ключ);
2. проверит `community-key-capabilities`: ровно два read-вызова
   (`groups.getTokenPermissions` и `groups.getById`), право `wall` обязательно,
   сообщество обязано быть `60805374`;
4. read-only checkout `state/lordchrist-telegram`, локально материализует
   очереди successor/depth-v2/depth-v3 и эффективный depth-v3 ledger
   (в state-ref ничего не пишет);
5. при `lane=full` построит свежий аудит стены и найдёт созданный bundle
   `vk-wall-content-audit-*` (timestamp не угадывается); при `lane=text-only`
   (по умолчанию) этот шаг пропускается — аудит ключом сообщества недоступен;
6. соберёт backlog: `lane=text-only` — `--text-only --video-count 0`,
   `lane=full` — `--video-count 60 --max-views 1500`; в обоих случаях
   `--days 60 --telegram-count 1 --quote-count 24 --historical-text-mode full`;
7. соберёт неизменяемый provider-inert handoff
   (`00-backlog.json` … `08-apply-intent.json`, `manifest.json`) и проверит
   manifest, SHA файлов, source/plan/intent и будущие `publish_date`.

Артефакты prepare: `lord-god-vk-audit-<run_id>-1` (90 дней) и
`lord-god-vk-handoff` (30 дней). В summary prepare возьмите значения для apply:

- ID этого prepare-run;
- `operation_count`;
- `plan_self_digest`;
- `operation_set_digest`;
- готовую строку подтверждения формата
  `APPLY-LORD-GOD-VK:<prepare_run_id>:<plan_self_digest>:<operation_set_digest>`.

Prepare не вызывает `wall.post` и не запускает `wave apply`. Если проверка
ключа падает, волна останавливается: workflow не делает автоматических
повторов; сначала чинится сам ключ (права/значение в настройках сообщества)
или секрет в Environment.

## Этап 2 — apply (одна provider-запись)

Запускайте apply отдельным dispatch и как можно скорее после prepare: если
первый `publish_date` окажется не позже `now + 5 минут`, workflow откажется
применять план и потребуется новый prepare.

`Actions → Lord God VK postponed wave → Run workflow`, ветка `main`:

- `action=apply`;
- `prepare_run_id` — ID успешного prepare-run;
- `plan_self_digest` — точное значение из prepare summary;
- `operation_set_digest` — точное значение из prepare summary;
- `confirm` — точная строка
  `APPLY-LORD-GOD-VK:<prepare_run_id>:<plan_self_digest>:<operation_set_digest>`.

Утвердите Environment deployment. Workflow скачает `lord-god-vk-handoff`
именно из указанного prepare-run в тот же repository-relative каталог
`operator-output/lord-god-vk/handoff`, сверит manifest и SHA всех файлов,
`source.verify_artifacts`, `intent.assert_matches`, оба digest, включённый
`enable_provider_writes` и будущие даты; затем повторит проверку ключа
сообщества (`community-key-login` + `community-key-capabilities`) и ровно
один раз выполнит:

```text
video-manager wave apply --source .../06-source.json --plan .../07-plan.json \
  --intent .../08-apply-intent.json --repository-root . \
  --journal-directory operator-output/lord-god-vk/apply-journal \
  --vk-account vk-lord-god-community-key \
  --ci-operator-confirmation WAVE-CI-APPLY:<plan_self_digest>:<operation_set_digest> \
  --enable-provider-writes
```

Движок волны запрещает ambiguous-мутации в CI по умолчанию; исключение —
только точный токен `WAVE-CI-APPLY:<plan_self_digest>:<operation_set_digest>`,
который workflow выводит из подтверждённых оператором digest'ов. Без него
(или с чужим digest) apply отклоняется до создания журнала и до provider-вызовов.

## После apply: стоп-правила

- **Не запускайте apply второй раз** для того же handoff, если шаг apply уже
  стартовал или исход неизвестен. Re-run того же workflow запрещён условием
  `github.run_attempt == 1`, но и новый dispatch с тем же подтверждением при
  неизвестном исходе запрещён процедурой.
- Итоговый артефакт: `lord-god-vk-apply-<apply_run_id>-1` — `result.json`,
  `preflight-summary.json`, журналы операций и, если есть,
  `token_capabilities_flood_state.json`. Токен и token store в артефакты не
  загружаются.
- Исход `unknown` не повторяется вслепую: только `video-manager wave reconcile`
  по точному плану и загруженному результату/журналу из apply-артефакта.
- Code 9 на любом методе останавливает волну; TTL и «подождать и повторить»
  политикой не предполагаются.
- Если apply упал **до** шага `Apply the reviewed postponed-post wave exactly
  once` (проверки digest, токена или probes), provider-запись ещё не начиналась:
  исправьте причину и используйте новый dispatch с тем же точным подтверждением
  либо, при истёкших датах, новый prepare.

## Приём новых постов от оператора

Посты, присланные текстом в чат, не вставляются в уже собранный план. Порядок:
текст сверяется с первоисточником и дубликатами, публикуется/фиксируется в
Telegram либо оформляется отдельным reviewed text-слотом в backlog, после чего
prepare повторяется с новой датой старта для ещё не запланированного хвоста.
Уже запланированные слоты не переиспользуются; в VK по-прежнему идут только
посты со статусом `published` + `provider_effect=verified`.

## Повторная сверка октябрьских журналов без доступа к VK

`lordchrist-release-backlog.yml` на `main` читает через GitHub Actions четыре фиксированных ZIP из запусков 24–25 октября 2026 года. Код не вызывает VK, не использует VK-ключи, не восстанавливает план и не снимает HOLD. В `vk_postponed_history` отражается **принятие в отложенные**, а не факт последующей публикации. Текущая видимость на стене остаётся `unknown`, даже если архивная проверка конкретного сообщения была успешной. Секция не участвует в выборе новых слотов или подсчёте опубликованных карточек.

[Сверка 26 ноября в #662](https://github.com/FedorMilovanov/video-channel-manager/issues/662#issuecomment-7198742299) задаёт контрольное распределение. По метаданным 13 запусков workflow 394687926 к 13 декабря: 8 prepare, 5 apply. В том числе два **неуспешных** apply сохранили результаты, один успел принять пост. Ни статус workflow, ни число операций не заменяют квитанции.

| Apply, попытка 1 | ID исходного ZIP | Принято / отказ / не пытались |
| --- | --- | --- |
| [40146004759](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/40146004759) | нет в списке | неизвестно; сверить отдельно, не повторять |
| [40146888160](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/40146888160) | 12581117859 | 25 / 0 / 0 |
| [40197033579](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/40197033579) | 12600507194 | 0 / 1 / 31 |
| [40199540052](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/40199540052) | 12601491686 | 1 / 1 / 30 |
| [40206447369](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/40206447369) | 12603643949 | 31 / 0 / 0 |

Срок хранения четырёх архивов по GitHub API — до **23 января 2027 г.** Для повторной проверки вне Actions сохранить исходные ZIP без перепаковки под именами `<ID>.zip` в закрытом каталоге вне checkout. Передать `--vk-archive-dir /путь/к/каталогу` существующему `scripts/lordchrist_telegraph_backlog.py`. Не коммитить архивы и не публиковать их содержимое: в них могут быть служебные данные. В CI они остаются в `RUNNER_TEMP`, в отчёт попадают только идентификаторы, даты, хеши результатов и статусы. Без ключа CLI секции нет.

Проверка требует SHA-256 каждого ZIP, единственный `result.json`, строгую модель `WaveResult` с самопроверкой, точную цель `-60805374`, ожидаемую последовательность исходов и отсутствие пересечений принятых ID источников, операций, записей и дат со временем. `historical_only` означает, что прошли все четыре проверки. `reconcile_first` / `vk_historical_accepted=unknown` — нет общего итога: проверить `runs` и доступность исходных архивов. Свежий аудит стены и отсутствие дублей не подтверждены. Истёкшая дата не доказывает доставку или пропуск. Подготовительные архивы недоступны, отказ и `not_attempted` не следует складывать как уникальные пропуски: источник мог попасть в следующий запуск. Не повторять старые волны.

### Выписка до истечения срока хранения ZIP

Только у ручного запуска **отчёта** `lordchrist-release-backlog.yml` на `main` с `export_vk_acceptance=true` есть дополнительный выход `vk-postponed-acceptance-v1.json`. По умолчанию выключен. Экспорт заново проверяет исходные архивы, не принимает готовый отчёт на доверии и останавливается без выписки при неполном комплекте. Он не создаёт план и не обращается к VK. В выписке нет текстов, служебных ошибок, данных доступа или переменного статуса относительно сегодняшней даты.

Для проверки без загрузки ZIP отчёта те же поля доступны через Checks API: сообщения `VK_ACCEPTANCE_V1 <SHA-256> <номер>/<всего> <JSON>`. Требовать успешный запуск и полный набор уникальных частей с одним хешем. Первая часть — объект без `accepted`, остальные — последовательные фрагменты этого массива. Восстановить `accepted` в числовом порядке и проверить SHA-256 от `(json.dumps(snapshot, sort_keys=True, indent=2) + "\n").encode("ascii")`. Хеш файла не равен хешу ZIP. Хранить только проверенную выписку с привязкой к запуску. Неподтверждённый запуск 40146004759 остаётся отдельным пробелом.

[Сохранённая выписка 13.12.2026](../audits/2026-12-13-vk-postponed-acceptance-v1.json) — [запуск 49150266473, попытка 1, job 151195347735](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/49150266473/job/151195347735), `main` на `fb31dea20043e0475d02b026fb7b46b1de8ea04a`. Собраны 7 из 7 частей, SHA-256 файла `0ee34bf8f0e5d5945d96de012600d2dc61144570f57cc5924d687e0b0c36873c`. Офлайн-проверка: `python -m pytest tests/test_vk_postponed_history.py -k retained`.

Для ручной проверки возможного повтора искать `source_id` и сверять `remote_id` и `scheduled_at` (МСК). Совпадение подтверждает историческое принятие, не выход: у всех 57 записей `archived_readback=unavailable`. Отсутствие ID не доказывает, что его не отправляли. Файл не заменяет ZIP при повторной проверке, не служит очередью и не разрешает публикацию.
