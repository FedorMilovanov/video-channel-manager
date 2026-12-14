# GitHub-публикатор цитат для @lordchrist

Дата актуализации расписания: 2026-11-11

Проект: `lord-god-strength`  
Канал: `@lordchrist`

## Контроль текущих окон Quote V6 и Quiz S04 (только чтение)

Из отдельного чистого checkout актуального `main` с Python 3.11, `requirements/telegram-publisher.txt` и `gh` с доступом `contents: read`, `actions: read`:

```bash
PYTHONPATH=src python -m scripts.lordchrist_slot_watch
```

Команда выполняет **один** замер, выводит JSON и завершается. Она читает две копии ledger по одному SHA `state/lordchrist-telegram` и проверяет обе вершины повторно. При смене `main` или state во время чтения не использовать старый вывод — повторить замер с актуальной версией. Поддержаны текущие закреплённые релизы Quote V6 (spacing v6) и Quiz 04 v1; при смене релиза сначала пересмотреть привязку и часы. Время берётся с машины наблюдателя, нужна синхронизация часов.

- `0` — нет открытых карточек в `lanes.quiz.recovery.items` и нет текущей тревоги: ещё рано, первые 30 минут окна, дневной лимит закрыт, есть запись о публикации либо очередь завершена. Не подтверждает доступность сообщения у провайдера или наличие следующей очереди.
- `1` — после 30 минут нет квитанции, срок истёк, голова заблокирована либо есть незакрытая карточка Quiz S04, даже из прошлого окна. Окна МСК: Quote `[10:00,21:00)`, Quiz — только даты выпуска, `[13:00,19:00)`. Порог наблюдения не меняет сроки отправки.
- `2` — неполный или неоднозначный снимок. Проверить доступ, свежесть checkout, версию выпуска и состояние GitHub. Это не отсутствие запусков.

**Quiz S04: проверять `lanes.quiz.recovery.items` даже при `published` и `complete`.** При каждом замере список заново строится по всем позициям того же ledger, без локального состояния и независимо от истории Actions. Для каждой карточки указаны ID, хеш полезной нагрузки, дедлайн МСК, `overdue_seconds` (от дедлайна, минимум ноль), причина, эффект по ledger и следующее действие. Сопоставлять с `release_id`, `release_digest` и SHA снимка. Ежедневный отчёт выводит отдельное предупреждение.

- `review_missed_slot`: просроченный исходный pending или точная запись пропуска до отправки без следов попытки. Проверить судьбу карточки у владельца. Это не разрешение перепланировать или повторить отправку.
- `reconcile_first`: сначала сверить попытку, состояние и квитанции. В том числе при незнакомой причине skipped, неполной записи или неопределённом эффекте. Код `2` имеет приоритет над `1`.
- Только проверенная запись `published` самой карточки закрывает её в этом снимке. Список не умеет доказывать отмену или связь с замещающей публикацией по другому ID. Не удалять запись вручную. Для известного неактивного v2 видна перенесённая история, но окно `unknown`; чужой digest или потеря строки — неполный снимок без счётчика, не ноль. Наблюдатель не восстанавливает историю из перезаписанного ledger.

**Остаток Quote V6 — отдельный сигнал редактору.** Проверять `lanes.quote.stock` даже при коде `0`: `above_threshold` — больше семи карточек, `low` — от одной до семи, `empty` — ни одной. Порог в семь карточек выбран для заблаговременной подготовки следующей серии, не как прогноз даты исчерпания. Учитывается и сегодняшняя карточка, пока она в очереди. Закрытие дневного лимита не скрывает остаток. При `low` или `empty` ежедневный backlog отдельно предупреждает о необходимости проверить преемника. Само по себе это не требование повторить отправку, разрешение менять релиз или основание активировать старую очередь.

В `remaining` попадают только полностью заполненные исходные `pending/impossible` без следов попыток, после сверки состава и хешей с очередью. `published` и `skipped` не входят. Незавершённый исход в любой позиции или неполная запись pending дают `stock.status=unknown` без числа и код `2`. При недоступном снимке или ошибке проверки самой очереди счётчика также нет. Не подставлять ноль.

`no_creation_observed` означает, что в доступном полном ответе за дату UTC не видно **созданного в окне** scheduled run на main нужного workflow. Не исключает удалённых запусков и начатых ранее работ. `created_in_window` с `run_ids` не доказывает старт job или отправку и не снимает тревогу. Сопоставить job, ledger и outcome; не повторять отправку, не менять state вручную.

**Последний час открытого окна** (Quote 20:00–21:00, Quiz 18:00–19:00 МСК только в даты выпуска, правая граница исключена). При `pending_without_receipt` поле `last_hour_risk` различает `no_creation` (в полном ответе нет создания внутри окна), `run_unconfirmed` (видно создание, не подтверждена отправка) и `coverage_unknown` (неполная история). Сначала проверить `observed_at`, SHA и `deadline`, затем шаги jobs, intent, ledger и outcome. При отсутствии надёжного снимка окна возможен только сигнал неполноты. Никаких новых разрешений, изменения кодов возврата или автоматического повтора. Результат отражает замер, не непрерывное наблюдение.

**Величина дедлайна.** Окно Quiz `[13:00,19:00)` МСК задаётся не только календарём выпуска: в workflow закреплено `MAX_PUBLICATION_LAG_MINUTES: "360"`, то есть дедлайн = плановое время + 6 ч (для слота 13:00 МСК это 19:00). Значение по умолчанию в коде — `DEFAULT_MAX_LAG_MINUTES = 120` (2 ч), поэтому 360 — это явная настройка конкретного workflow, а не общее свойство публикатора. `publication_deadline` берёт минимум из структурного конца окна и этой границы, так что уменьшение значения сужает окно, а увеличение сверх 360 запрещено проверкой диапазона.

Практическое следствие на срезе 1–13 декабря: оба пропуска Quiz вызваны именно этой границей, а не блокировкой или отказом. Quiz 01.12 (`melchizedek-greater`) — первый видимый `schedule` создан в 17:30:01 UTC, через 1:30:01 после 16:00 UTC; Quiz 11.12 (`one-sacrifice`) — в 16:32:24, через 0:32:24. В обоих случаях записан `skipped/impossible` до отправки, без намерения и без ID сообщения. Из этого не следует право на повтор и не следует, что карточка «потеряна»: пропуск по сроку — записанный исход, а не сбой. См. разбор случаев в [сверке](../audits/2026-12-14-lordchrist-delivery.md).

На [срезе 1–13 декабря](../audits/2026-12-14-lordchrist-delivery.md) модель с замерами за 60, 45, 30 и 15 минут дала бы сигналы в пяти из 20 окон. Во всех четырёх точках `no_creation` для Quote 02.12 и Quiz 01/11.12. Два других окна успешно закрылись: у Quote 01.12 `no_creation` за 60 и 45 минут до конца, 08.12 `run_unconfirmed` за 60 минут. Тест `test_last_hour_quarter_hour_replay_without_looking_ahead` использует только создания и квитанции не позднее замера, предполагая их немедленную видимость. Это проверка времени по CSV, не воспроизведение исторических версий приложения или доказательство отправленных уведомлений.

Ежедневный backlog показывает дополнительный замер и предупреждение, но зависит от GitHub и может прийти вне окна. Для независимого контроля внешний наблюдатель должен вызывать команду, например, раз в 15 минут, оповещать по ненулевому коду и отслеживать пропажу самого замера. Дедупликация: канал + очередь + дата МСК + ID карточки + вид тревоги. Подготовлен [профиль внешнего наблюдателя для Linux с systemd и Prometheus](../../ops/lordchrist-slot-watch/README.md), включая проверку пропажи самого замера. Установка и доставка оповещений требуют отдельного согласования; автоматически ничего не включается.

[Сверка 1–13 декабря 2026](../audits/2026-12-14-lordchrist-delivery.md): исторические окна, запуски, остановки до отправки и квитанции Quote V6 и Quiz S04. Не источник текущего состояния или разрешение на повтор.

## Историческое состояние canary

Следующие результаты и digest относятся к историческому canary; актуальное состояние и strict-next определяются действующей очередью и ledger в state-ветке, а не этим разделом.

Проверенный manual canary:

```text
publication_id: lordchrist-bunyan-cross-burden
workflow run:   31177350161
message_id:     1470
message_url:    https://t.me/lordchrist/1470
state:          published
provider_effect: verified
```

Отдельный GitHub-hosted formatting/autonomy test John Owen также успешно опубликован как `message_id=1471`; он не входит в основную 30-постовую очередь и хранится отдельным one-off state evidence.

Исторический digest очереди:

```text
queue digest:
sha256:43518f50844b92230dd3854c363e86f0075347e31ed266f0ecad9c92b48d1b20
```

Strict-next item на момент после исторического canary (не текущий статус):

```text
lordchrist-bunyan-fire-grace
```

## Автономный production schedule

Canonical config:

`content/telegram/lordchrist/production-schedule.json`

Production schedule включён в version control и не требует открытого домашнего ПК, PowerShell-сессии или ручного переключения repository variables.

```text
enabled: true
not_before_moscow_date: 2026-08-08
timezone: Europe/Moscow
morning: 10:00 ежедневно (cron 07:00 UTC)
evening: 21:00 вт/пт/вс (cron 18:00 UTC)
midday: 12:00 вт/пт (cron 09:00 UTC; ручной rich-article lane)
max_verified_per_slot: 1
max_verified_per_day: 2
backfill_policy: none
```

Scheduled-run разрешён только если checked-in production config совпадает с:

- exact project/channel identity;
- exact numeric channel ID `-1001295216957`;
- exact bot ID `8716602202`;
- exact bot username `preaching_mp3_bot`;
- approved queue digest;
- current reviewed presentation policy ID + SHA;
- лимиты подтверждённых публикаций на слот и московский день.

Manual `publish` остаётся отдельно закрыт repository variable `LORDCHRIST_POSTING_ENABLED=true` и exact confirmation `PUBLISH:<publication_id>`. Scheduled production не зависит от этого manual toggle.

## Presentation v2

Canonical policy:

`content/telegram/lordchrist/presentation-policy.json`

Current policy ID:

```text
lordchrist-editorial-v2
```

Правила:

1. source quote paragraphs сохраняются дословно;
2. самый длинный прямой фрагмент `«…»` в body становится **bold**; при равной длине выбирается первый;
3. остальные прямые фрагменты становятся *italic*;
4. если direct quotes нет, body emphasis не выдумывается;
5. **Автор**, *«Название труда»*;
6. visible `©` не публикуется;
7. между attribution и hashtags дополнительный пустой ENTER (`\n\n\n`);
8. hashtags сохраняются;
9. provider encoding — Telegram HTML с escaping source symbols;
10. postflight проверяет exact bold/italic entities в Telegram UTF-16 offsets.

Актуальные human-readable образцы:

`docs/operations/lordchrist-telegram-presentation-v2.md`

`presentation-v1` — историческая политика первого canary и больше не является production-инструкцией.

## Source queue и presentation — разные слои

`verified-30-posts.json` не переписывается из-за оформления. Source payload SHA и queue digest остаются исторически стабильными.

Перед `sendMessage` renderer создаёт exact `rendered.json` с:

- source payload SHA;
- presentation policy ID/SHA;
- provider payload SHA;
- plain text;
- HTML text;
- expected bold/italic entities;
- link-preview policy.

`dispatch.json` и `rendered.json` сначала сохраняются в `state/lordchrist-telegram`, читаются обратно с remote и проверяются. Только после этого provider mutation становится достижимой.

## Telegram identity preflight

Каждый real scheduled/manual publish выполняет live read-only proof:

```text
getMe
getChat(exact numeric channel ID)
getChat(@lordchrist)
getChatAdministrators(return_bots=true)
```

Требуется одновременно:

```text
bot id: 8716602202
bot username: preaching_mp3_bot
channel id: -1001295216957
channel username: lordchrist
chat type: channel
status: administrator/creator
can_post_messages: true
```

Если proof не совпадает, `sendMessage` недостижим.

## Durable state и exactly-once guards

State branch:

```text
state/lordchrist-telegram
```

Production ledger:

```text
content/telegram/lordchrist/publication-ledger.json
```

Production loader fail-closed:

- missing ledger → STOP;
- invalid schema → STOP;
- queue digest mismatch → STOP;
- missing/extra publication IDs → STOP;
- payload SHA drift → STOP;
- unresolved `dispatching/unknown + may_exist` → strict queue STOP.

Никакой production auto-initialization потерянного ledger не существует.

## Порядок одного scheduled publish

```text
GitHub schedule on default main
→ install minimal pinned runtime
→ validate production schedule release binding
→ checkout state read-only
→ validate immutable queue + strict ledger
→ live read-only Telegram target proof
→ validate production gates
→ enable state writer
→ daily Moscow quota guard
→ require verified manual canary
→ select strict-next pending item
→ render exact presentation-v2 payload
→ write dispatching/may_exist intent + rendered evidence
→ push exact intent to remote state branch
→ read remote intent/rendered evidence back
→ verify exact bytes and provenance
→ sendMessage exactly once
→ verify exact channel + plain text + formatting entities + positive message_id
→ persist exact result to state branch
```

## Слоты и дневные ограничения

В конфиге три слота: утренний и вечерний для цитат, дневной — для ручного rich-article lane. Максимум — одна подтверждённая публикация на слот и две в день; `backfill_policy: none`. Вечерний слот не является универсальным ежедневным catch-up. Эти параметры не дают самостоятельного разрешения на публикацию: применяются проверки конкретного workflow, текущего состояния и отдельного execution gate.

Scheduled workflow re-run (`GITHUB_RUN_ATTEMPT > 1`) запрещён. После infrastructure failure не использовать blind rerun; сначала проверить durable state и фактический эффект.

## Provider outcome policy

```text
preflight transport retries: 2
sendMessage transport retries: 0
```

- `published / verified` — exact Telegram result доказан;
- `pending / not_dispatched` — доказано, что provider mutation не произошла;
- `pending / confirmed_absent` — явный retryable reject, например 429;
- `failed / confirmed_absent` — terminal provider reject;
- `unknown / may_exist` — timeout/5xx/malformed response/postflight mismatch после возможной отправки.

`unknown / may_exist` никогда не retried автоматически.

### Generic Telegram: повтор после no-effect

В `telegram_multichannel_*` только нетронутая строка `pending / impossible` допускается к первой попытке или автоматическому пропуску по сроку. После retryable no-effect `pending` означает ожидание разбора, а не разрешение на отправку. Новые исходы CLI сохраняют время наблюдения и целочисленную задержку (если была); в `retry_evidence` остаётся одна завершённая попытка с привязкой к intent, run/attempt, release и payload. Старые исходы без времени не получают выдуманную отметку. Это не полная история канала.

`next` и `prepare` возвращают 5 до preflight, обе процедуры пропуска останавливаются на этой карточке. Нельзя менять `provider_effect` вручную, обходить голову очереди, повторять run или воспроизводить intent. Сверить защищённые ledger, dispatch, claim и outcome, проверить окно и действующие разрешения. Даже после Retry-After здесь нет механизма выдачи нового intent. Не откатывать читатели на сборку, не понимающую новые поля, после появления таких данных.

## Runtime

Production работает на GitHub-hosted `ubuntu-latest` с:

```text
PYTHONPATH=src
requirements/telegram-publisher.txt
```

Текущий minimal runtime exact-pinned. BotFather secret передаётся только provider-facing preflight/send steps, а не всему job.

## GitHub schedule caveat

GitHub `schedule` работает только на default branch и использует latest default-branch commit. GitHub может задерживать scheduled events при высокой Actions-нагрузке и в редких случаях drop queued jobs; поэтому время запуска не гарантируется. Слоты и допустимое опоздание задаются production config; просроченный выпуск не становится разрешённым автоматически.

В публичном репозитории schedule может быть автоматически отключён после 60 дней repository inactivity. Для текущей 30-дневной кампании это не ожидаемый фактор, но правило нужно учитывать при будущих длительных паузах.

## Операционные запреты

Не делать blind `Re-run` после `sendMessage` failure/timeout.

Не редактировать вручную production ledger так, чтобы `unknown/may_exist` становился `pending` без evidence reconciliation.

Не заменять `verified-30-posts.json` поверх существующего ledger.

Не менять bot/channel identity только через repository variables: scheduled production config также release-bound к exact audited identity.

Не считать зелёный preview доказательством Telegram readiness; реальный proof даёт live read-only preflight.

## Следующая кампания после 30/30

Нельзя просто заменить JSON очереди. Нужен отдельный reviewed campaign rollover:

1. закрыть текущие entries verified/skipped/reconciled;
2. сохранить queue/ledger/dispatch evidence как immutable history;
3. подготовить новую verified source queue;
4. получить новый queue digest;
5. explicit initialize новый ledger;
6. обновить production schedule release binding;
7. выполнить read-only preflight;
8. только затем разрешать следующий campaign.
