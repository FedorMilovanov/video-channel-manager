# GitHub-публикатор цитат для @lordchrist

Дата актуализации расписания: 2026-11-11

Проект: `lord-god-strength`  
Канал: `@lordchrist`

## Контроль текущих окон Quote V6 и Quiz S04 (только чтение)

Из отдельного чистого checkout актуального `main` с Python 3.11, `requirements/telegram-publisher.txt` и `gh` с доступом `contents: read`, `actions: read`:

```bash
PYTHONPATH=src python -m scripts.lordchrist_slot_watch
```

Команда выполняет **один** замер, выводит JSON и завершается. Она читает ledger по одному SHA `state/lordchrist-telegram` и проверяет обе вершины повторно. При смене `main` или state во время чтения не использовать старый вывод — повторить замер с актуальной версией. Наблюдатель поддерживает Quote V6 (spacing v6) и Quiz 04 v1; он **не поддерживает successor batch**. При активном batch он возвращает для Quote `unknown` и общий код 2, а не состояние завершённого V6. Для batch необходимо отдельно проверять его очередь, защищённый ledger и квитанции; этот наблюдатель их не контролирует. Время берётся с машины наблюдателя, нужна синхронизация часов.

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

## Quote successor batch — scheduled wiring and stop conditions

The quote-v6 workflow shares the `lordchrist-telegram-publisher` lock and the
protected ledger with the other channel writers. A regular scheduled event
may arrive late. Its cron expression proves its origin. The live Moscow clock,
reviewed calendar and strict-next card determine what is due. The windows are
10:00–11:00, 15:00–16:00 and 20:00–21:00, exclusive of the closing minute.
Midday requires an explicitly reviewed third card. A missed earlier card
continues to block its successor. Never carry it forward or replay an uncertain send.

Four additional UTC checks cover long delays between the nominal trigger and
the first admission job. The previous day's 23:31 and the same day's 00:19
apply only to the morning window. The 09:31 and 10:47 checks apply only to
the evening window. Each stops outside its assigned window before successor
preparation. Inside the window it can only check an existing activation and
use the usual serialized batch path. It cannot fall back to V6. The writer
rechecks the probe's window on entry, at automatic ledger initialization and
before dispatch. A valid trigger alone grants no permission to publish.

On the 31 December 2026 UTC schedule, 18 observed quote and quiz admission
starts lagged the corresponding cron times by 6 h 27 min to 8 h 12 min.
For example, see runs [53038232865](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/53038232865)
and [53000669311](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/53000669311).
Regression tests shift every tick by each whole minute from 6 h 15 min to
8 h 15 min and require at least five minutes left before closing. Real events
can be dropped or delayed independently. Only protected receipts establish delivery.

The read-only admission is only a hint. Under the shared lock the batch writer
re-reads the exact activation, queue, calendar, protected ledgers,
the selected admission record and current-main CI; it preflights the exact Telegram
target, records a durable intent and remote claim, calls the existing writer
once and records verified or uncertain outcome. An uncertain result, a lost
state push/readback or a claimed intent without an outcome requires
reconciliation; never replay it blindly. Previous V6 receipts are not changed.
The batch admission and the send path before and after its durable claim also
read the protected Charnock Telegraph ledger and refuse an unresolved, malformed
or missing scheduled-reissue state; a verified reissue must bind the expected
channel and a valid message ID. The Charnock V4 new-send shell, merged in PR #1317,
also checks the exact protected quote-batch ledger before preparation and before
the provider send; unresolved, malformed, stale, redirected or historically deleted
batch state blocks a new send. An absent ledger is accepted only after complete
protected history shows no prior batch ledger or dispatch. The shell fetches
full history if necessary; failure to do so blocks a send. Receipt-only Charnock
reconciliation bypasses this new-send barrier, never a provider mutation. A
failure after a durable claim requires reconciliation, never automatic replay.
The Charnock Python `prepare` and `send` stages enforce the same barrier even
when invoked directly, and `send` rechecks it immediately before POST; the time
window is checked after that recheck. The shell only expands shallow history,
and both `verify` and `reconcile` remain receipt-only paths. Both guards are
present in the merged `main` implementation (PR #1317), but code presence or
passing CI does not prove live writer execution, an authorized provider effect,
or an independent end-to-end audit of all recovery behavior.

**Admitted package, not delivery evidence:** current `main` contains the
admitted V2 activation/queue/review package for
`lordchrist-quote-v7-christmas-2026` (`intake_schema: preaccepted-v1`). These
checked-in artifacts establish package admission, not whether the protected
ledger has been initialized, an in-window dispatch has occurred, what provider
outcome resulted, or whether Telegram delivery was verified. A delivery claim
requires the exact verified protected receipt and public Telegram readback.
This quote batch is separate from Charnock V4 and does not establish Charnock
execution or delivery. For every successor, activation, queue and review must
bind to the exact terminal predecessor; each selected item must have completed
source, translation, meaning and rights checks upstream. The exact batch ledger
must match that package. A missing ledger permits only an advisory candidate;
it is **not** evidence of empty history or permission to initialize. Under the
existing shared writer lock, an exact scheduled first-slot invocation may
initialize it only after inspecting the full non-shallow protected history,
proving terminal predecessor and eligible strict-next item, exact release and
all admission checks, target preflight, manual canary, cross-track guards and
current-main CI. The open window and planned first item are checked again just
before state write. A previously existing or deleted ledger or dispatch history
is an error, never a reason to recreate state. Never reset the ledger by hand;
admission alone does not bypass the live-window, preflight, protected-state or
no-replay checks.

For a separately admitted successor the owner may alternatively use the
workflow's separate manual `initialize-batch` action, under the same channel
lock, with an exact confirmation:

`INIT-BATCH:<queue digest>:<review bytes sha256>:<protected state commit>`

Both digest fields include their `sha256:` prefix; the final field is the
40-character current protected state commit. Obtain them from read-only
inspection of the exact reviewed activation and current protected ref, not
from these instructions or an old snapshot. This action performs no Telegram
call. It requires owner dispatch from current main, clean exact source and
protected checkouts, non-shallow state history, current-main CI, a terminal and
exact predecessor, cross-track clearance, and the selected admission check for
**every** item. It refuses any current or historical batch ledger
or batch dispatch evidence and never overwrites previous receipts. A stale
confirmation, lost push/readback or unknown outcome requires fresh inspection
and reconciliation; do not retry blindly. This first-ledger initializer does
not implement migration or replacement of an existing batch release. This
experimental implementation supports two non-interchangeable admission modes.
V1 retains the legacy per-item independent GitHub review readback. V2 selects
`schema_version: 2` and `intake_schema: preaccepted-v1`, with no `approvals`
field. It trusts upstream work recorded in the exact release on main, rather
than requiring a second editorial or rights approval from inside the sender.
Its item `intake_acceptance` records `schema_name`, exact `release_id`,
`accepted_by`, `accepted_at_utc`, and nonempty `source_evidence`,
`translation_evidence`, `meaning_evidence` and `rights_evidence`. Each item
also needs the existing explicit admission, rights and write-authority flags,
`PASS_MEANING`, `verified_before_intake` for source and translation, and
`contiguous_source_span_verified: true`. These are records of completed upstream
work, not proof that claims are true or that an author is authorized. Never
invent them or turn a HOLD into an acceptance to make the machinery pass.

V2 checks exact release, record, text hashes, render and queue, and rechecks the
clean tracked source checkout and selected activation before initialization,
intent and both sides of the claim. An exact main checkout and CI are technical
provenance checks, not independent content review. V1 and V2 may not be mixed;
selecting V2 in an arbitrary item cannot override a V1 activation. The V2 mode
is implemented on `main`, and the admitted package is named above. Code presence,
green CI and mock tests do not prove protected-ledger initialization, an
in-window dispatch, a provider outcome or public delivery; any delivery claim
requires the exact verified protected receipt and public Telegram readback.

## Historical articles and the shared publisher

The archival checks at 09:31, 11:13, 12:53, 14:35, 16:17 and 17:17 UTC
share a single Moscow publication window from 19:17 through 21:17 on
the exact release date. The Christmas and subsequent calendars check
at 09:53 and 16:17 UTC. The early check accommodates the 31 December
lag sample. It cannot move an article to another date.

After checkout the scheduled job reads its own release dates before
installing dependencies, polling CI or looking up the Telegram target.
The Christmas canary has a separate date. Use the paired recurring IDs
and dates. For Charnock, the same filter preserves daily receipt review
and leaves the final 12:05–13:59 gate to the existing writer.
The lock still covers checkout. A skipped check is not a delivery.

Historical sends recheck the release window before and after the bot
identity lookup. If it closes, inspect the archived zero-mutation outcome
and the ledger. Do not retry expired or ambiguous items.
