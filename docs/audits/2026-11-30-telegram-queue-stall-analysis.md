# Telegram-очереди @lordchrist / @MiloviCake / @deep_info_life: почему «всё стоит» (30.11.2026)

Read-only аудит. Источники: текущий `main` (`50041bb`), защищённые ветки состояния
`state/lordchrist-telegram` (`730b9a0`, последний коммит 24.11), `state/svodka-telegram`
(`b7c0600`, 19.08), `state/milovi-cake-telegram` (`8a5bea9`, 24.11), метаданные шагов
GitHub Actions через REST API (логи run'ов из sandbox недоступны — хост логов вне allowlist),
локальный provider-free прогон `scripts.lordchrist_quote_v6_publisher prepare --mode scheduled`
на копии состояния. Никаких provider-запросов, записей состояния или изменений кода — только
этот документ.

## 0. Короткий вердикт

Очередь не «сломана в одном месте». Она остановлена тремя независимыми причинами, которые
наложились друг на друга в ноябре:

| # | Причина | Кто чинит | Что держит |
|---|---|---|---|
| **A** | **GitHub Actions `schedule` приходит на 6–12 часов позже** (платформенная проблема, подтверждена по 7 workflow, см. §2). Все лейны проверяют узкое московское окно и запрещают backfill → окно закрыто до прихода триггера. | Код/инфраструктура (внешний планировщик → `workflow_dispatch`) | Чарнок-статьи (18/18 schedule-прогонов упали), Shorts (8/8), Milovi 15 видео (все окна), а после снятия HOLD — ещё и цитаты/квизы/история |
| **B** | **Редакционные HOLD / fail-closed гейты** — намеренные решения владельца, а не баги: semantic-гейт цитат v6 (0 активаций), HOLD квизов после «Сардиса» №1623, Charnock recovery выключен + approvals null + №13 HOLD, исторический canary v2 никогда не утверждён. | Владелец (редакционное решение) | 18 цитат, 8+7+8 квизов, 7 Чарноков, 8 исторических |
| **C** | **Одноразовые календари с жёстко зашитыми датами истекли**: Shorts 08–15.11, Milovi video 08–22.11, Milovi School 17/21/25.11, Instagram 12–15/21.11, Historical 14.09–03.10. `backfill_policy: none` → мёртвы до новой release-волны. | Код + решение владельца (новые даты) | 8 Shorts, 15+3 Milovi, 8 исторических |

Плюс **D** — дефекты наблюдаемости/дизайна репозитория (§4): постоянный HOLD выглядит как
зелёный success; мёртвые cron'ы продолжают срабатывать; semantic-гейт требует ревьюера ≠ автора
PR и при одном человеке не откроется никогда; часть очередей осталась без исполнителя.

Факт: **последняя автоматическая публикация в @lordchrist — цитата №1629 (Эдвардс) 19.11.2026
19:17 МСК.** Всё, что вышло после (Чарнок №09 → №1630 20.11, Jude → №1632 23.11, Milovi feed 24.11),
сделано **ручным `workflow_dispatch`**. В окно по schedule попадали только лейны с широким
допуском: цитаты v6 (12 публикаций 06.11–19.11, lease 11 ч) и квизы (3 публикации 14–17.11,
допуск 6 ч); первый остановлен гейтом B, второй — HOLD.

## 1. Состояние по лейнам (данные из state-веток и шагов Actions)

| Лейн / workflow | Триггер | Очередь (state) | Что происходит на каждом запуске | Точная причина остановки |
|---|---|---|---|---|
| **Цитаты v6** `lordchrist-quote-v6-publisher.yml` | cron 07:00 и 07:23 UTC (= 10:00/10:23 МСК), lease до 21:00 МСК | 12 published / **18 pending**, последняя №1629 19.11 | Шаг «Preflight … prepare one quote» → exit 3 → «prepared=false» → все send-шаги skipped, job **success** (run'ы 46281425003, 46283867576 …) | `editorial_hold: no independent acceptance for lordchrist-matthew-henry-heart-work` (воспроизведено локально, §3.1). Гейт #1046 слит 19.11 20:30 UTC; `quote-v6-semantic-activation-v1.json` = `entries: []`, все 30 review-записей `REVIEW_REQUIRED` |
| **Исторические rich** `lordchrist-telegram-poster.yml` → job `historical-rich` | cron 16:17 UTC Пн/Ср/Сб (= 19:17 МСК), freshness 120 мин | 1 published (№1515, 07.09) / **8 pending** | «Prepare one exact historical rich intent» → exit 3 «inert for this exact slot», job **success** (46196878257, 45727994405, 45315741591, 44952591013) | `decide_scheduled` → **`canary_not_verified`**: в `historical-editorial/publication-ledger.json` `canary_verified_at_utc: null`. Workflow `lordchrist-historical-editorial-approval.yml` **ни разу не запускался**. Утверждение от 10.09 относилось к v3-media canary №1516 — у него отдельный ledger без recurring-очереди. Даже после утверждения: `scheduled_dates_moscow` = 14.09–03.10, `backfill_policy: none` → `no_historical_slot_today` |
| **Квизы S03** `lordchrist-quiz-series-03-poster.yml` | 7 cron/сутки (10:00; 04:17…14:17 UTC) | S03: 2 published / **8 pending**; S02: 1 published / 7 pending; S01: 0 / 8 pending | Job `exact-control-plane` **skipped** целиком (`if: github.event_name != 'schedule'`) — 3 run'а в день «skipped» | Намеренный **editorial HOLD** после дефектного «Сардиса» №1623 (17.11), issue #1009 открыта. В коде: «Series 03 publication on editorial hold after owner rejection; state initialization and sending forbidden» |
| **Shorts (8 видео)** `lordchrist-shorts4-publisher.yml` | cron 13:07 UTC только 8–15.11 + `workflow_run` на CI | v1: **0/4**, v2: **0/4** | Все 8 schedule-прогонов (08–15.11) **failure** на шаге «Choose strict-next source and verify exact Moscow send window» | Окно 16:07–18:07 МСК жёстко проверяется; run'ы пришли в 18:19–22:57 UTC (21:19–01:57 МСК) → «Current time outside exact 16:00-18:00 Moscow send window». Ручной канарый `publish-canary` на 08.11 не запускался ни разу. Даты зашиты в код (`now.day not in (8..15)`) → теперь мёртв. Issue #810 открыта |
| **Статьи Чарнок (Telegraph)** `lordchrist-charnock-scheduled-reissue.yml` | 4 cron Вт/Пт (09:05/09:11/09:37/10:11 UTC = 12:05–13:11 МСК), окно 12:05–13:59 МСК | 12 published; восстановление после инцидента 05.11 (8 удалённых №1596–1603): №09 → №1630 ✓; **№11 (27.11 — пропущен), №12 (01.12), №13 (04.12, HOLD), №06 (08.12), №07 (11.12), №08 (15.12), №10 (18.12)** | Шаг «Select exact calendar slot and prove separately authorized immutable manifest» → **failure** (exit 3) — **18 из 18** schedule-прогонов с 01.11 (последние 46056624853, 46054683282, 46052731608, 46051988453) | По порядку проверок: `LORDCHRIST_CHARNOCK_RECOVERY_ENABLED` (по checkpoint 25.11 в `current-state.md` «recovery выключен» — наиболее вероятная причина), SHA манифеста, затем **окно**: run'ы пришли в 18:46–19:25 UTC = 21:46–22:25 МСК → «Late/early scheduled run: no catch-up». Ручной резерв `RUN_APPROVED_CHARNOCK_SLOT_ONCE` ограничен ID 10–12 и в окне 27.11 не использовался. Issue #997 («scheduler reliability») открыта |
| **Telegraph manual** `lordchrist-telegraph-poster.yml` | только `workflow_dispatch` | Jude №1632 23.11 ✓ | — | Не стоит: ручной режим, последний успех 23.11 |
| **Milovi feed** `milovi-telegram-feed-publisher.yml` | только `workflow_dispatch` | 20 pending / 2 verified (checkpoint 22.11) | — | Ручной режим; последний успех 24.11 (run 45432000263) |
| **Milovi 15 видео** `milovi-telegram-muted15-due-20261108.yml` | cron 16:07–17:47 UTC, 8–22.11, окно 19:00–21:00 МСК | 15 окон истекли без receipts (current-state.md §Milovi) | «Detect expired approved slots and fail visibly without replay» → **failure** (44415979012, 44199573597, 43985212492) | Та же причина A: run 18.11 пришёл в 22:54 UTC = 01:54 МСК 19.11 |
| **Milovi School** `milovi-telegram-school-reading-due-20261117.yml` | cron 09:37 UTC, 17/21/25.11 | 3 чтения не отправлены | Dispatcher skipped, job success (44151053436) | Приход 18:44 UTC (+9ч07м) → окно закрыто |
| **Svodka** `svodka-scheduled-publisher.yml` | **только** `workflow_dispatch` (cron удалён) | 14-entry ledger терминален (19.08) | — | Не «стоит», а остановлена по решению: «No new Svodka Telegram mutation is authorized by this state» (current-state.md §Telegram / Svodka) |
| **successor-depth-v3** | исполнитель `publish-next` в `lordchrist-telegram-poster.yml` = `false &&` (retired 06.11) | 30 published / **30 pending** | Никогда не запускается | **Очередь-сирота**: нет ни одного активного workflow, который её читает |
| **research-v2** | retired (`research-v2/retirement.json`) | 4 pending + 1 `unknown` | — | Сирота; `unknown` = неразрешённый эффект, блокирует cross-track guard |

## 2. Причина A: GitHub Actions `schedule` опаздывает на 6–12 часов (внешний фактор)

Замер по `created_at` schedule-run'ов относительно их cron (минимальная положительная задержка
по всем cron'ам workflow), период 01.11–29.11.2026:

| Workflow | n | min | median | max |
|---|---|---|---|---|
| Lordchrist new quote-v6 publisher | 44 | 6.3 ч | **8.8 ч** | 12.0 ч |
| Lordchrist release backlog report | 8 | 8.3 ч | **10.5 ч** | 11.9 ч |
| Lordchrist Charnock scheduled reissue | 18 | 6.5 ч | **8.4 ч** | 10.4 ч |
| Lordchrist eight exact Shorts | 8 | 5.2 ч | **7.2 ч** | 9.8 ч |
| Lordchrist Telegram publisher (historical) | 23 | 0.3 ч | **6.4 ч** | 10.6 ч (в ноябре) |

Динамика по неделям (медиана по всем Telegram-workflow): W45 5.4 ч → W46 6.3 ч → W47 7.5 ч →
**W48 (23–29.11) 8.9 ч** — задержка растёт. Примеры: cron 07:00 UTC → run 15:56–18:58 UTC;
cron 09:05 UTC → run 17:38–20:37 UTC; cron 06:17 UTC → run 15:32–18:10 UTC.

Это платформенная проблема, а не конфигурация репозитория: с конца августа 2026 GitHub
Actions massово задерживает/теряет scheduled events на часы, тогда как `workflow_dispatch`
срабатывает мгновенно — [community discussion #210625](https://github.com/orgs/community/discussions/210625)
(задержка 4ч22м при cron `10 0 * * *`, рекомендуемое решение — внешний cron, дёргающий
`workflow_dispatch` через REST). Официальная документация GitHub также предупреждает, что
scheduled workflows задерживаются под нагрузкой и не имеют SLA
([cronuru: GitHub Actions schedule traps](https://cronuru.com/guides/github-actions-scheduled-workflows)).

Последствия для каждого окна (при фактической задержке 8–10 ч):

- Чарнок 12:05–13:59 МСК ← триггер в 21–23 МСК → **мимо всегда** (18/18).
- Shorts 16:07–18:07 МСК ← триггер в 21–02 МСК → мимо всегда (8/8).
- Milovi video 19:00–21:00 МСК ← триггер после 01 МСК → мимо.
- Historical 19:17 МСК + 120 мин ← триггер в 01–06 МСК → `slot_expired_no_backfill`.
- Цитаты 10:00–21:00 МСК ← триггер в 19–22 МСК → **попадает ~75% дней**; 24.11 оба run'а
  пришли в 21:36/21:58 МСК → «too late» → failure (45243781753, 45248235413). PR #1106 лишь
  переставил порядок проверок (сначала semantic hold, потом окно), окно не расширил.
- Квизы 13:00 МСК + 360 мин ← триггер в 21–22 МСК → мимо (сейчас маскируется HOLD).

Вывод: **при текущей доставке `schedule` ни один лейн с узким окном не может публиковаться
автоматически**, независимо от редакционных решений. Ручной `workflow_dispatch` — единственный
работающий путь (что и наблюдалось 20–24.11).

## 3. Воспроизведение причин B/C локально (provider-free)

### 3.1 Цитаты v6

```
$ PYTHONPATH=src:. GITHUB_RUN_ID=0 GITHUB_RUN_ATTEMPT=1 GITHUB_SHA=… GITHUB_WORKFLOW_SHA=x \
  python -m scripts.lordchrist_quote_v6_publisher prepare --mode scheduled
{"prepared": false, "reason": "editorial_hold", "detail": "no independent acceptance for lordchrist-matthew-henry-heart-work"}
exit=3
```

`strict_next_post` = `lordchrist-matthew-henry-heart-work` (режим editorial author rotation, т.к.
Сперджин публиковался два дня подряд 09–10.11). Гейт `require_semantic_approval` (PR #1046,
`9d9a4aef`, 19.11) требует для каждого ID запись в `quote-v6-semantic-review-v1.json`
(`PASS_MEANING`, независимая сверка, права) **и** запись в `quote-v6-semantic-activation-v1.json`
(PR №, head SHA, `APPROVED` review от аккаунта **≠ автора PR**, review ID, PR должен менять
review-реестр). Активаций — 0. Документ владельца
`docs/operations/2026-11-21-quote-v6-gate-status.md` прямо называет это целевым поведением.

**Структурный риск:** единственный человек (владелец) не может пройти гейт — ревьюер обязан
отличаться от автора PR (`pr.user.login == reviewer → hold`). Без второго аккаунта/бота
очередь из 18 цитат не откроется никогда.

### 3.2 Historical

`telegram_historical_production_core.decide_scheduled`: первая проверка —
`if ledger.get("canary_verified_at_utc") is None: return ScheduledDecision(False, None, "canary_not_verified")`.
В `publication-ledger.json` (release `…cycle-2026-09-14-human-v2-live-v1`) это поле `null`,
`canary_editorial_approved_at_utc: null`. Даже если утвердить canary №1515 через
`lordchrist-historical-editorial-approval.yml`, следующая проверка `today not in planned_dates`
(14.09–03.10) даёт `no_historical_slot_today`. Нужен новый release с будущими датами.

## 4. Дефекты репозитория (не редакционные решения)

1. **Невидимость постоянного HOLD.** Во всех лейнах exit 3 = «nothing due» = job `success`.
   Лейн, мёртвый 10+ дней (цитаты — с 20.11, история — с сентября), в Actions выглядит зелёным.
   Нет аннотации `::warning`, нет счётчика «N дней без публикации», нет алерта. Единственный
   дневной отчёт — `lordchrist-release-backlog.yml` — покрывает только Telegraph.
2. **Мёртвые cron'ы продолжают срабатывать.** `historical-rich` (3×/нед, релиз с датами
   сентября–октября), Shorts (до 15.11 — закончилось), квизы (7×/день в skip). Это шум,
   расход минут и ложное «активность есть».
3. **Scheduled-путь history привязан к superseded-релизу v2**, тогда как утверждённый canary —
   v3-media (№1516) без recurring-ledger. Конфигурационное расхождение, а не только даты.
4. **Charnock: schedule-only для №06–08 при неработающем schedule = непубликуемо.** Ручной
   резерв ограничен ID 10–12 (`OWNER_DISPATCH_IDS = 10..12`); 08/11/15.12 будут пропущены так же,
   как №11 27.11, если не расширить allowlist или не починить доставку триггера.
5. **Окно цитат не учитывает реальную задержку** (lease 11 ч с 10:00 МСК против медианы 9 ч и
   максимума 12 ч) → часть дней будет красной даже после снятия гейта.
6. **Очереди-сироты без исполнителя:** successor-depth-v3 (30 pending), research-v2 (4 pending,
   1 unknown), quiz S01 (8), S02 (7). Ни один активный workflow их не читает.
7. **`research-v2` entry `unknown`** — неразрешённый provider-эффект; `require_no_cross_track_unresolved_effects`
   читает research-ledger во всех лейнах. Сейчас не блокирует (проверено: quote prepare дошёл до
   semantic hold, historical guard не вызывался), но это мина: любой переход гейта в `PASS`
   упрётся в неё раньше, чем в Telegram.
8. **Observability логов:** из sandbox логи GitHub Actions недоступны (blob-хост вне allowlist) —
   диагноз собран из step conclusions; владельцу стоит знать, что `::notice`/`::warning` в шагах —
   единственный способ видеть причину, не открывая лог.

## 5. Что делать (по приоритету, с разделением ответственности)

### Немедленно, без кода (владелец, в окне 12:05–13:59 МСК)

- **01.12 — Чарнок №12:** ручной `workflow_dispatch` `lordchrist-charnock-scheduled-reissue.yml`
  с `RUN_APPROVED_CHARNOCK_SLOT_ONCE` (после проверки vars `LORDCHRIST_CHARNOCK_RECOVERY_*`,
  которые из sandbox не читаются — 403). Иначе слот пропущен, как №11 27.11.
- Решить по №11: новый слот (не catch-up) по регламенту #997.

### Код (могу сделать PR на этой ветке)

1. **Внешний планировщик → `workflow_dispatch`** (главное). Cloudflare Workers Cron / cron-job.org /
  Windows Task Scheduler на машине владельца вызывает REST `POST /repos/…/actions/workflows/<file>/dispatches`
  в 12:05 МСК (Чарнок), 10:00 МСК (цитаты), 13:00 МСК (квизы) и т.д. с `confirm`-входами там, где
  они уже есть. Run'ы dispatch не стоят в очереди schedule и приходят мгновенно (подтверждено
  20–24.11). Все существующие fail-closed гейты (current main, CI, ledger, cross-track) сохраняются.
2. **Наблюдаемость:** в каждом `prepare`-шаге при exit 3 писать `::warning title=lane-hold::reason`
  (reason уже печатается в JSON) и дневной read-only «stall report» по всем state-веткам
  (аналог `lordchrist-release-backlog.yml`, но по 6 лейнам: published/pending, последний успех,
  дней без публикации, активный blocker).
3. **Отключить/удалить мёртвые cron'ы:** historical (до нового release), shorts (окно прошло),
  quiz (до снятия HOLD — оставить `workflow_dispatch validate`).
4. **Расширить ручной резерв Чарнока** на №06–08 (или перевести их на dispatch-планировщик из п.1).

### Решения владельца (редакция/права, не код)

- **Цитаты v6:** либо второй GitHub-аккаунт для независимого `APPROVED` (текущий контракт),
  либо изменение контракта гейта (напр., явная owner-подпись в activation-реестре вместо
  GitHub-review). 18 карточек прошли AI-ревью владельца (issues #1044, PR #1148), но контракт
  требует человеческого `APPROVED` ≠ автора.
- **Квизы:** снятие HOLD #1009 после проверки 8 отложенных опросов.
- **Чарнок:** включить `LORDCHRIST_CHARNOCK_RECOVERY_ENABLED`, зафиксировать SHA манифестов/календаря V3,
  заполнить release approvals по слотам; №13 — отдельное решение.
- **Historical:** утвердить canary (`lordchrist-historical-editorial-approval.yml`, `APPROVE-HISTORY:<message_id>`)
  **и** выпустить новый release с будущими `scheduled_dates_moscow` + миграцию 8 pending.
- **Shorts / Milovi video / Milovi School:** новые release с датами; без этого очереди мертвы.
- **Сироты:** решить судьбу successor-depth-v3 (30 карточек) — либо новый sender, либо архив.

## 6. Как проверить эти выводы самостоятельно

```bash
# задержки schedule (created_at vs cron)
gh api "repos/FedorMilovanov/video-channel-manager/actions/runs?event=schedule&per_page=100" \
  --jq '.workflow_runs[] | "\(.created_at)  \(.conclusion)  \(.name)"'

# шаги конкретного run'а: какие skipped/failed
gh api repos/FedorMilovanov/video-channel-manager/actions/runs/<RUN_ID>/jobs \
  --jq '.jobs[] | .name, (.steps[] | select(.conclusion!="success") | "   [\(.conclusion)] \(.name)")'

# цитаты: локальный provider-free prepare (нужен venv с requirements/telegram-publisher.txt)
git fetch origin +refs/heads/state/lordchrist-telegram:refs/remotes/origin/state/lordchrist-telegram
mkdir -p .state/lordchrist && git archive origin/state/lordchrist-telegram | tar -x -C .state/lordchrist
PYTHONPATH=src:. GITHUB_RUN_ID=0 GITHUB_RUN_ATTEMPT=1 GITHUB_SHA=$(git rev-parse HEAD) GITHUB_WORKFLOW_SHA=x \
  python -m scripts.lordchrist_quote_v6_publisher prepare --mode scheduled ; echo "exit=$?"   # → 3

# история: причина inert
git show origin/state/lordchrist-telegram:content/telegram/lordchrist/historical-editorial/publication-ledger.json \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("canary_verified_at_utc =", d["canary_verified_at_utc"])'
```

Границы доказательств: логи run'ов не читались (причина шага определена по коду и step
conclusion; для Чарнока указаны обе возможные причины в порядке проверок); vars/secrets
репозитория недоступны (403) — состояние `LORDCHRIST_*` не установлено; публичный readback
Telegram/Telegraph не выполнялся.
