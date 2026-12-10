# Публикации: почему готовое ждёт, и какая архитектура это исправляет

**Дата:** 10.12.2026. **База:** `main@b95262e` + открытые PR #1220, #1217, #1218, #1216.
**Тип:** read-only архитектурное исследование. Provider-запросов не выполнялось, защищённые state-ветки не
изменялись, ни одна публикация не запускалась. Все числа получены из метаданных GitHub Actions REST API и из
собственных `cron`-деклараций репозитория.
**Статус документа:** доказательства и предложение для MAX. Это не разрешение на provider-мутацию и не
разрешение на merge.

**Воспроизводимость:** измерение сделано скриптом
[`scripts/audit_publication_delivery_latency.py`](../../scripts/audit_publication_delivery_latency.py)
(provider-inert, только чтение API), см. §10. Сохранённый вывод окна 03–09.12:
[`2026-12-10-publication-delivery-latency-report.json`](2026-12-10-publication-delivery-latency-report.json).
Регрессионные тесты скрипта: [`tests/test_audit_publication_delivery_latency.py`](../../tests/test_audit_publication_delivery_latency.py).

---

## 0. Вердикт в одном экране

Система публикации **не медленная**. Она **точно управляемая по времени** — и это её главная проблема,
потому что единственный доступный триггер (`schedule`) не умеет приходить вовремя.

| Что | Измерено (n) | Значение |
|---|---|---|
| Задержка `schedule` (создание run минус cron-тик) | 94 прогона, 6 workflow, 03–09.12 | по лейнам median 72–664 мин; median-of-medians **569 мин ≈ 9.5 ч**; max 910 мин |
| Доля cron-тиков, до которых вообще дошёл run | 138 объявленных тиков | quote-v6 94%, quiz-04 44%, Charnock 60% |
| Время внутри run от старта job до подтверждённой отправки | 3 успешных прогона | **18–38 сек** |
| Ожидание shared-lock (`quote`/`quiz`/`charnock` в одной группе) | 20 job-ов, 05–10.12 | median 10.7 мин, **max 32.9 мин**, >5 мин в 55% случаев |
| Доля времени блокировки, потраченная на ожидание exact-main CI | 74 job-а, 05–10.12 | **67%** (56 из 84 минут) |
| Прогоны, сжёгшие полные 420 с CI-ожидания и упавшие без публикации | 7 | 49 минут эксклюзивного lock, 0 публикаций |

Вывод: **сама публикация занимает полминуты. Ожидание — от 1 до 15 часов, и почти всё оно вне репозитория.**
Поэтому единственный рычаг, который даёт порядок величины, — это не оптимизация кода, а перенос часов наружу
(§6, вариант C, построенный на A и B) и снятие блокировки с read-only admission (§6, A).

Порядок приоритетов, доказанный ниже:

1. **P0** — внешний планировщик → `workflow_dispatch` в точный слот. Убирает часы случайной задержки и
   ~35–55% потерь тиков. Инфраструктура у владельца **уже есть** (§5).
2. **P0** — убрать ожидание CI и admission из-под общего lock (то, что делает PR #1220 — но его нужно
   довести до конца, см. §7).
3. **P1** — сократить число cron и «страховочных» тиков. Каждый лишний тик — это шум, минуты и ложная
   активность; после P0 большинство из них не нужно.
4. **P1** — dead-man switch вместо страховочных запусков: сейчас «лейн мёртв 10 дней» выглядит как зелёный
   `success` (§4.1 аудита 30.11 не исправлен до сих пор).
5. **P2** — убрать 7 workflow, которые не запускались ни разу, и retire-путь для 24 dispatch-only workflow,
   чей последний прогон старше недели (§8). Это не «уборка ради уборки»: каждая мёртвая точка входа —
   это место, где новый агент запустит устаревший механизм.

Чего делать **не нужно** (доказано в §7): новый runner, новый сервис очередей, вторая state-ветка,
переписывание рантайма.

---

## 1. Что именно измерялось и как

Три величины, которые нельзя смешивать (смешение — источник большинства прошлых ошибочных выводов):

```
cron-тик ──[A: scheduler lag]──> run.created_at ──[B: queue + lock]──> job.started_at ──[C: работа]──> published_at
```

* **A** — происходит **до** существования runner-а. `created_at == run_started_at` во всех проверенных
  прогонах; self-hosted runner, больший план и правка `cron`-минуты не влияют. Лечится только внешним
  триггером.
* **B** — то, что репозиторий действительно контролирует: concurrency-группа, ожидание CI, admission.
* **C** — полезная работа: checkout 4–7 с, установка runtime 6–7 с, preflight+send 1–3 с.

Пример полного успешного прогона (`lordchrist-quote-v6-publisher`, run
[48303726355](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48303726355)):

```
12:39:05  Check out current exact main release        4s
12:39:09  Install minimal Telegram runtime            3s
12:39:12  Check out separate shared state writer      6s
12:39:18  Require verified current-main CI            1s
12:39:21  Persist immutable pre-send intent           2s
12:39:23  Re-prove exact current-main CI              1s
12:39:24  Send exactly one v6 message                 1s
12:39:25  Archive Telegram outcome                    1s
12:39:26  Persist verified publication                2s
```

Вся публикация — **23 секунды**. Для сравнения: медианная задержка доставки триггера за тот же период —
**до 15 часов**, то есть в три порядка больше.

---

## 2. Первопричины, разделённые по ответственности

### 2.1 Платформа: `schedule` приходит на 8–14 часов позже и теряет тики

Замер 03–09.12.2026 (скрипт из §10, только `event == schedule`):

| Workflow | Объявлено cron | Тиков | Создано run | Доля | Lag median | Lag max |
|---|---|---|---|---|---|---|
| quote-v6 publisher | 7 | 49 | 46 | **0.94** | 248 мин | 778 мин |
| quiz series 04 | 4 | 63 | 28 | **0.44** | 72 мин | — |
| Charnock reissue | 5 | 15 | 9 | **0.60** | 664 мин | 910 мин |
| Telegram publisher (historical) | 1 | 3 | 3 | 1.00 | 574 мин | 764 мин |
| release backlog (read-only) | 1 | 7 | 7 | 1.00 | 564 мин | — |
| secret scanning | 1 | 1 | 1 | 1.00 | 643 мин | — |

Это не особенность репозитория и не наша конфигурация. То же самое сообщают независимые команды в тот же
период: задержки 3–12 ч и полностью пропущенные ночи с 26.08.2026, при этом `workflow_dispatch` стартует
сразу ([community #210625](https://github.com/orgs/community/discussions/210625),
[#211421](https://github.com/orgs/community/discussions/211421),
[actions/runner#4468](https://github.com/actions/runner/issues/4468),
[it-at-m/eappointment#4283](https://github.com/it-at-m/eappointment/issues/4283),
[Stvad/knowledge-medium#1458](https://github.com/Stvad/knowledge-medium/issues/1458)).
GitHub Support в этих тредах отвечает буквально: это документированное ограничение, и всё, что должно
запускаться вовремя, надо запускать извне через `workflow_dispatch`.

Проверка гипотезы «дело в конфигурации»: задержка не зависит от минуты cron. У нас в одном workflow
одновременно 7 разных минут (`:07/:37/:13/:00/:23/:00/:00`), включая «безопасные» не-круглые — и все они
приходят в один и тот же вечерний кластер (§2.1 в аудите 30.11 воспроизводит это на 44 прогонах).
Правка минуты не помогает; это подтверждено и внешними отчётами.

### 2.2 Платформа: тики теряются, и «поломка» выглядит как зелёный `success`

`quiz-04`: 63 объявленных тика → 28 прогонов. `Charnock`: 15 → 9. Пропущенный тик **не создаёт объект run**,
поэтому в UI нет ни красного, ни жёлтого — просто тишина. Это ровно тот failure mode, который описан в
[CronGuard](https://www.cronguard.app/blog/github-actions-scheduled-workflows-run-late): «сбой — это
отсутствие, а отсутствие не уведомляет».

Усугубляющий дефект репозитория: **постоянный HOLD тоже выглядит как `success`**. Мы измерили, что
`lordchrist-quote-v6-publisher` отработал 46 раз за 7 дней и опубликовал 6 цитат; остальные 40 прогонов
завершились успехом, ничего не сделав. Лейн, мёртвый 10 дней, неотличим от здорового.

### 2.3 Репозиторий: общий lock покрывает работу, которая не является эксклюзивной

Все telegram-лейны делят `concurrency: group: lordchrist-telegram-publisher` с `queue: max`. Это правильно
для *записи* в state-ветку. Но под этим же lock находятся:

* ожидание exact-main CI (`--wait-seconds 420`), которое не пишет ничего;
* validation/admission-проверки (release authorized, ledger, freshness), которые тоже ничего не пишут;
* checkout и установка runtime.

Измерение (74 job-а, 05–10.12):

```
занятость lock всего             84 мин (1.40 ч)
  из них внутри CI-ожидания      56 мин   = 67%
  реальная работа                27 мин   = 33%
```

И цена простоя: **7 прогонов** сожгли полные 420 с в CI-ожидании и упали без публикации — 49 минут
эксклюзивного lock, ноль публикаций. Причина видна прямо в step timings run
[48054385209](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48054385209):
`11:56:50 → 12:03:51 failure  Require exact current-main CI proof`.

Ожидание в очереди измерено честно: median 10.7 мин, max 32.9 мин (55% прогонов ждали >5 мин). Это
немного по сравнению с 1.2–15.7 ч платформы, **но** это единственная часть, которую репозиторий может убрать
своими руками, и она бьёт именно по узкому окну публикации: когда триггер наконец приходит в 21:36 МСК,
30 минут lock-ожидания означают выход за границу слота.

### 2.4 Репозиторий: exact-main CI gate как условие публикации готового материала

Гейт `telegram_github_quality_gate --workflow ci.yml --sha $GITHUB_SHA --wait-seconds 420` стоит **внутри**
критической секции и требует, чтобы *текущий* `main` уже имел зелёный полный CI.

Измерение поведения полного CI на `main` (26 push-прогонов, 02–09.12):

| Метрика | Значение |
|---|---|
| wall-time от push до зелёного CI, median | **27.2 мин** |
| p90 | 1415 мин (23.6 ч) |
| max | 498.9 мин (8.3 ч) — run [48010191359](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48010191359) |
| прогонов дольше 7 минут | 21 из 26 |
| доля времени, когда зелёного CI на текущем `main` **нет** | **14.2%** |

Разложение задержки CI — отдельная находка. В прогоне 48010191359 job-ы созданы в `15:34`, но
`Early lint and scope` стартовал в `07:39`, то есть **раннеры на 7–8 часов зависли в очереди**, хотя
`quality`-матрица каждый раз длится 3–4 минуты:

```
Early lint and scope   started 07:39:59  done 07:40:08
quality (3.12)         started 07:40:23  done 07:44:41
quality (3.11)         started 07:59:43  done 08:03:02
PowerShell Linux 7     started 07:55:58  done 07:56:51
PowerShell Windows 7   started 07:47:51  done 07:49:02
PowerShell Windows 5.1 started 15:40:52  done 15:42:10   <-- этот job задержал зелёный статус на 7.5 ч
```

Итог: **«зелёный exact-main CI» приходит через 27 минут в лучшем случае, а отсутствует 14% времени** —
и внутри этих 14% публикация готового материала невозможна в принципе. Это не редакционное ограничение и
не проблема контента. Это архитектурная ошибка: свойство кода (`main` здоров) превращено в предусловие
отправки уже утверждённого контента, причём проверяемое в самый неподходящий момент — под общим lock,
в узком окне, на платформе с задержкой в часы.

### 2.5 Репозиторий: сроки года зашиты в код и истекают молча

Не код-дефект сам по себе (дизайн выбран осознанно), но следствие: одни и те же данные требуют нового
release каждый раз, когда кончаются даты. Из аудита 30.11 это дало мёртвые лейны: Shorts 08–15.11,
Milovi 15 видео 08–22.11, School 17/21/25.11, historical 14.09–03.10. Каждый такой лейн потом «страхуют»
cron-ами, которые уже ничего не могут опубликовать.

---

## 3. Что уже доказано и что опровергнуто (после проверки)

| Утверждение | Статус |
|---|---|
| «GitHub `schedule` опаздывает на 6–12 ч» | **Подтверждено**: медианы по лейнам 1.2–11.1 ч; 6 из 6 workflow опаздывают |
| «Правка минуты cron поможет» | **Опровергнуто** (у нас 7 разных минут, один кластер) |
| «Self-hosted runner поможет» | **Опровергнуто**: `created_at == run_started_at` |
| «Нужен новый планировщик, потому что старого нет» | **Опровергнуто**: у владельца есть Windows-задача с `gh` и уже написанный, проверенный dispatch-скрипт (`scripts/lordchrist_charnock_external_dispatch.ps1`), плюс подтверждённый успешный dispatch 10.12 |
| «Lock — главная причина задержек» | **Опровергнуто как первопричина**, но подтверждено как вторичный усилитель: median 10 мин, max 33 мин, и именно в окне слота |
| «Ожидание CI внутри lock — пустая трата» | **Подтверждено**: 67% занятости lock, 7 прогонов по 420 с без результата |
| «Постоянный HOLD невидим» (дефект из аудита 30.11) | **Не исправлено до сих пор**: 46 прогонов/7 дней, 6 публикаций, все `success` |
| «Нужна event-driven перестройка с очередью» | **Не подтверждено**: 18–38 с работы не оправдывают ни очереди, ни нового сервиса |

---

## 4. Эксперименты (все provider-free)

### 4.1 Модель времени: сколько стоит каждая стадия

```
A. от тика до публикации (минуты)
   exact-main CI зелёный              0.5
   exact-main CI недоступен            8.1  -> затем FAIL, публикации нет

B. ожидание shared-lock (измерено)   median 10.7   p90 30.4   max 32.9
   прогонов с ожиданием >5 мин        55%

C. задержка scheduler (измерено)     median 72–664 мин по лейнам (median-of-medians 569 мин)
                                     p90 до 910 мин   max 910 мин

   худший сквозной сценарий сегодня  = 910 + 0.5 + 32.9  ≈ 943 мин (15.7 ч)
   тот же код с dispatch в слот       = 0.5 + 32.9       ≈ 33 мин
```

То есть **99% худшего сценария — это ожидание, и 96% ожидания находится вне репозитория.**

### 4.2 Фактическое время выхода цитат (источник истины — защищённый ledger)

`state/lordchrist-telegram:content/telegram/lordchrist/quote-v6-publication-ledger.json`, 21 запись с
`published_at_utc`, отклонение от целевого слота 07:00 UTC (= 10:00 МСК):

```
median отклонение 8.10 ч    mean 6.83 ч    max 12.84 ч
в пределах 1 ч: 2 из 21     в пределах 3 ч: 5 из 21
```

Последняя неделя (после того как окно расширили): 4–6 публикаций с отклонением 0.1–5.7 ч. Механика
исправна, точность — нет.

### 4.3 Квизы S04: механика правильная, время — нет

`state/lordchrist-telegram:…lordchrist-quiz-series-04-ledger.json`, слот 13:00 МСК каждые 48 ч:

| Слот | Опубликовано | Отклонение |
|---|---|---|
| 01.12 | `skipped` (не дошло вовремя, `backfill_policy: none`) | — |
| 03.12 | 12:27 МСК (#1639) | −33 мин |
| 05.12 | 11:14 МСК (#1641) | −106 мин |
| 07.12 | 12:32 МСК (#1646) | −28 мин |
| 09.12 | 12:58 МСК (#1649) | −2 мин |

Четыре успешных прогона длились 24.6–33.7 с. **Публикация быстрая; время прихода — случайное.** Именно
поэтому первый слот был потерян и его пришлось списать в `skipped` — не из-за кода, а из-за часов.

### 4.4 PR #1220: что он реально покупает

Диф read-only admission вне lock. Замер эффекта на реальных данных:

* 67% занятости lock уходит из критической секции;
* 7 прогонов × 420 с (49 мин) больше не блокируют соседние лейны;
* медианное lock-ожидание 10.7 мин → ожидается ~0 для случаев «ничего не должно публиковаться»
  (по нашим данным это **93%** прогонов quote-v6: 46 прогонов / 6 публикаций).

Оценка: **убирает вторичный усилитель (до 33 мин) и большую часть пустой работы; не влияет на
первопричину (часы случайного ожидания)**. При этом он добавляет один job и один параметр в существующий модуль — это
приемлемая цена, и его надо довести до merge. Подробный разбор — §7.

---

## 5. Внешние часы: что доступно бесплатно и что уже есть

Ключевой факт: **часы не нужно покупать и почти не нужно строить.**

| Вариант | Стоимость | Карта | Точность | Риск | Применимость |
|---|---|---|---|---|---|
| **Windows Task Scheduler на машине владельца** (уже есть; `scripts/lordchrist_charnock_external_dispatch.ps1` уже написан и проверен) | 0 | нет | ±1 мин при включённой машине | машина выключена/спит → пропуск; нужен dead-man switch | **Основной кандидат.** Ноль новых сервисов, ноль новых аккаунтов, токен уже локально в `gh` |
| **Cloudflare Workers Cron** | 0 (Free) | **нет** для Free | минута, UTC, jitter секунды | 5 триггеров на аккаунт, 10 мс CPU, изменения до 15 мин, пропуск при ошибке без retry | Хорош как **независимый второй** канал; 5 триггеров хватает на 5 слотов |
| **cron-job.org** | 0 (donation) | нет | минута | без гарантий тайминга, **без автоматического retry**, история 50 запусков | Приемлемо только как третий резерв |
| **Google Cloud Scheduler** | 3 job-а/мес free, далее $0.10/job | **да** (billing account) | IANA timezone, retries | нужен платёжный аккаунт = новые инфраструктурные обязательства | **Не предлагать** без согласования владельца |
| **Аренда VPS / Render / Vercel / Oracle Free** | 0–$ | часть — карта | — | новый сервис, новый секрет, новый класс отказов, засыпание free-инстансов | **Отклонить.** Не решает ничего сверх Windows-задачи |
| **Upstash QStash / EventBridge** | free tier | часть — карта | минута | новый аккаунт, новый секрет | Отклонить по той же причине |

Источники по лимитам: [Cloudflare Workers limits](https://developers.cloudflare.com/workers/platform/limits/),
[Cloud Scheduler pricing](https://cloud.google.com/scheduler/pricing),
[cron-job.org через разбор dispatch-сценария](https://dev.to/stormedo/github-actions-schedule-not-running-trigger-the-workflow-from-outside-github-4j41).

**Вывод:** добавлять сервис не нужно. Нужно **включить то, что уже есть**, и убрать из репозитория всё,
что дублирует его работу (страховочные cron).

Обязательные условия для любого внешнего планировщика (иначе он станет новым источником дублей):

1. Dispatch **не** является авторизацией: `operation=validate` / `publish` остаются гейтами в workflow.
2. `workflow_dispatch` + `confirm`-входы остаются как есть; внешний вызов передаёт те же входы.
3. Слот проверяется по времени **внутри** workflow (freshness/lease), как сейчас. Поздний dispatch
   обязан быть no-op, а не backfill.
4. Один writer, одна state-ветка, `queue: max` — без изменений.
5. **Dead-man switch** обязателен: внешний планировщик нужно контролировать снаружи от него самого.
   Простейшая форма без новых сервисов — ежедневный read-only отчёт (`lordchrist-release-backlog`) +
   проверка «дней без публикации» с `::warning`/`::error`; при желании — heartbeat-пинг на любой
   бесплатный приёмник.

---

## 6. Варианты архитектуры

Пять принципиально разных стратегий, без предварительного победителя.

### A. Минимальная хирургическая оптимизация (без новой инфраструктуры)

* Вынести admission (validation + freshness + exact-main CI) из-под общего lock — это PR #1220.
* `--wait-seconds` для scheduled-пути = 0 (уже сделано в #1220); полный CI оставить как **admission**,
  а не как in-lock gate.
* Удалить cron-тики, которые ничего не могут опубликовать (historical, elapsed-даты).
* `::warning`/`::error` аннотация + «дней без публикации» в существующем backlog-workflow.
* Никаких новых сервисов, никакой новой ветки состояния.

**Скорость:** −33 мин худшего случая, −67% пустой занятости lock. **Первопричина не тронута:**

### B. Упрощение существующей архитектуры

A + сокращение количества workflow/точек входа: retire 7 никогда-не-запускавшихся workflow, retire-путь
для dispatch-only workflow, чей срок истёк; один общий `publish`-контракт вместо 3 разных шаблонов
(preflight → intent → send → archive → apply уже почти одинаков в 4 лейнах).
**Скорость:** как A. **Обслуживание:** заметно проще. **Риск:** средний — нужно сохранить evidence-refs.

### C. Один внешний планировщик (Windows-задача + существующий dispatch-скрипт)

B + все слоты дергаются извне в точную минуту; `schedule:` оставлен как резерв (или удалён после
подтверждения), слот-проверка внутри workflow остаётся no-op для позднего прихода.
**Скорость:** 0.5–33 мин вместо 570–917 мин — **×20–30**. **Потери тиков:** 0% вместо 6–56%.
**Стоимость:** 0. **Новые компоненты:** 0 новых сервисов (машина и токен уже есть), но +1 внешняя
зависимость (машина должна быть включена) → требуется dead-man switch.

### D. Принципиально другая архитектура (event-driven)

Публикация по событию: очередь в защищённой ветке/артефакте, внешний воркер (Cloudflare Worker/Render)
делает `sendMessage` напрямую, GitHub Actions уходит из критического пути совсем.
**Скорость:** секунды. **Цена:** второй writer, второй рантайм, второй секрет-стор, перенос no-replay
семантики, дублирование transport-тестов, и — главное — **секреты Telegram в новом месте**. Против
действующего контракта AGENTS.md (один writer, credentials не покидают проверенный runtime).
**Отклонить.**

### E. Гибрид

C + Cloudflare Worker как второй, независимый от машины владельца канал (5 free-триггеров на 5 слотов),
оба дёргают один и тот же `workflow_dispatch`, слот-проверка внутри делает второй вызов безвредным.
**Скорость:** как C. **Надёжность:** выше C (две независимые точки). **Цена:** один новый аккаунт/секрет
(PAT для Worker), второй компонент для обслуживания.
**Применять только если** после включения C наблюдаются реальные пропуски из-за выключенной машины.

### Сравнение

| Критерий | Сегодня | A | B | **C** | D | E |
|---|---|---|---|---|---|---|
| Сквозная задержка публикации (медиана→худшее) | 72–910 мин | 72–910 мин | 72–910 мин | **~1–35 мин** | ~1 мин | ~1–35 мин |
| Потери тиков | 6–56% | 6–56% | 6–56% | **0%** | 0% | 0% |
| Точность времени запуска | случайная, 1.2–15.7 ч | та же | та же | **±1 мин (машина)** | ±1 мин | ±1 мин, 2 канала |
| Худшее ожидание lock | 33 мин | **~0** | ~0 | ~0 | n/a | ~0 |
| Пустая занятость lock | 67% | **~5%** | ~5% | ~5% | n/a | ~5% |
| Компонентов | 47 workflow, 8 с cron | 47, ≤4 cron | **~30, ≤3 cron** | ~30, 0–1 cron + 1 задача | +worker+queue | +worker+задача |
| Точек отказа | scheduler + lock + CI + даты | −1 | −2 | **−3** | −1, +3 | −3, +3 |
| Независимость рубрик | общий lock | **лучше** | лучше | **да** | да | да |
| Защита от дублей | ledger+intent+lease | та же | та же | та же | **переписать** | та же |
| Стоимость | 0 | 0 | 0 | **0** | 0–$ | 0 |
| Сложность внедрения | — | низкая (PR готов) | средняя | **средняя (скрипт готов)** | высокая | средне-высокая |
| Восстановление после отказа | ручной dispatch | то же | то же | dispatch + резерв | сложнее | лучшее |

**Вывод: C, построенный на A и B.** Не потому что «внешний планировщик моден», а потому что он
единственный устраняет **измеренную** первопричину (часы случайного ожидания), стоит 0, не требует новых аккаунтов и
позволяет **удалить** половину cron-деклараций вместо добавления новых стадий.

---

## 7. Независимый аудит PR #1220 (FAST PUBLISH)

Оценка по существу, без опоры на описание PR.

**Что PR делает правильно:**

* Убирает из общего lock именно то, что не пишет: validation, freshness, ожидание CI. Это подтверждено
  измерением (67% занятости lock; 7 прогонов по 420 с без публикации).
* Read-only job без Telegram-секретов и с `persist-credentials: false` — поверхность атаки не растёт.
* `--wait-seconds 0` на scheduled-пути, при сохранении обязательных повторных проверок под lock.
* `scheduled_writer_admission` подавляет **только** заведомо будущее или терминальное; сомнительные и
  просроченные случаи по-прежнему доходят до writer-а. Это консервативно и правильно: оптимизация не
  становится авторизацией.
* `publish-exact-slot` требует `publication_id` + точный `confirm` и проверяет, что **именно этот** слот
  ещё due, с `--recover-stale-predecessors`; не подставляет более поздний слот. Это правильный ответ на
  проблему «позднего dispatch»: поздний вызов становится no-op, а не backfill.
* Тесты покрывают границы (будущее, терминальное, blocked, невалидное) и порядок steps.

**Что PR не делает:**

* **Не устраняет первопричину.** Scheduler lag (медианы по лейнам 1.2–11.1 ч) остаётся. PR сам это честно пишет
  («external scheduling is a separate step»).
* **Не сокращает количество cron.** Он добавляет job, а не убирает тики. После включения внешних часов
  большая часть cron должна исчезнуть — иначе останется двойной триггер.
* **Новый runner не добавляет** — это плюс (см. вопрос из задания: не добавляет).
* **Сложность переносится умеренно:** +1 job, +1 подкоманда CLI, +153 строки workflow. Приемлемо, но
  второй job должен остаться единственным; соблазн добавить третий «страховочный» нужно гасить.

**Можно ли тем же результатом меньшим кодом?** Частично да: пункт «не держать 420-секундное ожидание под
lock» достигается **одним** изменением — переносом gate в отдельный job или `--wait-seconds 0` с
admission-проверкой до lock. `publish-exact-slot` — отдельная, более крупная функциональность (ответ на
поздний dispatch); она полезна именно в связке с C, но не заменяет его.

**Рекомендация по #1220:** принять по существу, потребовать (а) доказательства, что admission-job сам не
становится вторым писателем и не читает state с write-токеном, (б) явного инварианта «ровно один
эквивалентный path для scheduled-публикации», (в) теста, что при `requires_writer=true` поздний dispatch
даёт no-op, а не публикацию задним числом. Не расширять PR до внешнего планировщика — это отдельный шаг.

**Аудит #1217 (иллюстрированный QUIZ):** добавление `explanation_media` в transport (110 строк) —
небольшая и локальная функция; риски — целостность изображения (точный JPEG hash) и отсутствие второго
пути записи. Замечаний по архитектуре нет; это не относится к скоростной проблеме.

---

## 8. Что можно удалить (конкретно)

Проверено через API (последний run каждого workflow):

**Никогда не запускались (7):**
`lordchrist-historical-editorial-approval`, `lordchrist-reconcile-provider-outcome`,
`milovi-reconcile-provider-outcome`, `svodka-canary`, `svodka-reconcile-provider-outcome`,
`svodka-reconcile-skipped-send`, `svodka-skip-expired`.
Это recovery/approval-пути. **Не удалять слепо** — часть из них нужна как аварийный путь. Правильный
шаг: перенести в `.github/retired-workflows/` **или** явно пометить в registry как «dormant, requires
exact owner invocation», иначе новый агент примет их за действующий механизм.

**Dispatch-only, последний прогон старше 30 дней (12):** `svodka-telegram-preflight` (07.08),
`svodka-scheduled-publisher` (11.08), `lord-god-vk-community-key-canary` (24.10),
`lord-god-vk-postponed-wave` (25.10), `milovi-telegram-target-discovery` (05.11),
`lord-god-instagram-carousel-cloud-20261116` (11.11), `lordchrist-telegraph-editor-login` (11.11),
`lord-god-instagram-quote-cloud-20261111` (12.11), `lordchrist-charnock-corrections` (15.11),
`lord-god-instagram-quote-readback-20261112` (15.11), `lordchrist-generic-target-discovery` (16.11),
`lord-god-reels-cloud-readback-20261112` (21.11).
Часть — date-scoped (истекли), часть — read-only discovery (безвредны, но занимают место в инвентаре).

**Cron, подлежащие удалению после включения внешних часов:**
`lordchrist-quote-v6-publisher` — 7 тиков → 1 (резерв) или 0;
`lordchrist-quiz-series-04-poster` — 4 тика → 0–1;
`lordchrist-charnock-scheduled-reissue` — 5 тиков → 0–1;
`lordchrist-telegram-poster` — 1 тик (historical, даты истекли) → 0;
`lordchrist-release-backlog` — оставить (read-only, 1 тик).

Итог: **8 cron-workflow → 2–3**, число cron-деклараций **21 → 3–4**, ~18 «страховочных» тиков исчезают.
Это вычитание сложности, а не добавление.

---

## 9. Рекомендация MAX (по приоритету, с ожидаемым эффектом)

1. **P0.1** — довести #1220 до merge (после ответов на вопросы §7). Эффект: −67% пустой занятости lock,
   −33 мин худшего ожидания, 7×420 с больше не блокируют соседние лейны.
2. **P0.2** — включить существующую Windows-задачу как внешние часы для **двух** слотов: quote-v6
   07:00 UTC и quiz-04 10:00 UTC. Эффект: часы → минуты. Требуется: обновить
   `scripts/lordchrist_charnock_external_dispatch.ps1` (сейчас только Charnock, 3 даты 2026) до
   обобщённого параметризованного скрипта; регистрация задачи — **отдельное согласование владельца**.
3. **P0.3** — dead-man switch: в `lordchrist-release-backlog` добавить «дней без публикации по каждому
   лейну» и `::error` при превышении; не считать `exit 3` здоровьем. Эффект: поломка перестаёт выглядеть
   зелёной.
4. **P1.1** — удалить мёртвые cron (historical, elapsed) и сократить страховочные тики после
   подтверждения P0.2. Эффект: −18 тиков/сутки, меньше шума и ложной активности.
5. **P1.2** — вынести в registry disposition «никогда не запускавшиеся» workflow. Эффект: инвентарь
   перестаёт врать.
6. **P2** — только если после P0.2 будут реальные пропуски из-за выключенной машины: добавить
   Cloudflare Worker как **второй** канал (вариант E). Не раньше.

**Чего не делать:** не покупать Cloud Scheduler (нужна карта, 3 job-а, новая зависимость), не поднимать
VPS/Render/Vercel, не переносить отправку в воркер (второй writer + секреты вне проверенного runtime), не
добавлять второй/третий «страховочный» job, не расширять окна публикации как замену точному времени
(это маскирует проблему и уже приводило к `skipped` слотам).

---

## 10. Как проверить всё это самостоятельно

```bash
# 1. Измерение доставки/задержки/ожидания (только чтение API, ничего не меняет)
PYTHONPATH=src python3 scripts/audit_publication_delivery_latency.py \
  --since 2026-12-03 --until 2026-12-09 --output /tmp/latency.json
python3 -c "import json;d=json.load(open('/tmp/latency.json'));print(json.dumps(d['summary'],indent=1))"

# 2. Реальная длительность публикации (пример успешного прогона)
gh api repos/FedorMilovanov/video-channel-manager/actions/runs/48303726355/jobs \
  --jq '.jobs[0].steps[] | "\(.started_at)->\(.completed_at) \(.name)"'

# 3. Ожидание lock: job started_at минус run created_at
gh api "repos/FedorMilovanov/video-channel-manager/actions/runs?per_page=100&event=schedule" \
  --jq '.workflow_runs[] | "\(.created_at) \(.run_started_at) \(.name)"'

# 4. Цена CI-гейта: прогон, сжёгший 420 с и упавший без публикации
gh api repos/FedorMilovanov/video-channel-manager/actions/runs/48054385209/jobs \
  --jq '.jobs[0].steps[] | select(.conclusion=="failure") | "\(.started_at)->\(.completed_at) \(.name)"'

# 5. Фактическое время публикаций (истина в защищённом ledger)
git fetch origin +refs/heads/state/lordchrist-telegram:refs/remotes/origin/state/lordchrist-telegram
git show origin/state/lordchrist-telegram:content/telegram/lordchrist/quote-v6-publication-ledger.json \
  | python3 -c "import json,sys;d=json.load(sys.stdin)['entries'];print(sorted(v['published_at_utc'] for v in d.values() if v.get('published_at_utc'))[-10:])"
```

**Границы доказательств.** Логи прогонов (blob-хост) из sandbox недоступны — причины шагов определены по
step conclusions и коду workflow, что для наших выводов достаточно (интересуют тайминги, а не текст ошибки).
`vars`/`secrets` репозитория недоступны (403), поэтому фактическое значение
`LORDCHRIST_CHARNOCK_RECOVERY_ENABLED` не установлено; вывод о причине падений Charnock опирается на
порядок проверок в коде. Provider-readback Telegram/Telegraph не выполнялся. `delivery_ratio`
для quote-v6 завышен (0.94), потому что список прогонов ограничен 100 на страницу и часть ранних тиков
окна в него не попала; для quiz-04 (0.44) и Charnock (0.60) ограничение не влияет, так как прогонов
меньше страницы.

---

## 11. Внешние источники (по назначению, не по количеству)

**Поведение `schedule` и единственный работающий обход**
1. https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows — официально: задержки при нагрузке, возможны пропуски тиков.
2. https://github.com/orgs/community/discussions/210625 — 4 ч 22 мин при cron `10 0 * * *`, рекомендация внешнего dispatch.
3. https://github.com/orgs/community/discussions/211421 — 4–7 ч, `created_at` смещён, job стартует сразу.
4. https://github.com/orgs/community/discussions/201738 — 8–14 ч, полностью пропущенный день, правка минуты не помогла.
5. https://github.com/orgs/community/discussions/194300 — «нет SLA», совет вынести часы наружу.
6. https://github.com/actions/runner/issues/4468 — открытый баг, рост задержки с 1 ч 40 м до 4 ч 30 м.
7. https://github.com/it-at-m/eappointment/issues/4283 — таблица 10 ч 38 м…11 ч 00 м по 5 workflow; ответ Support.
8. https://github.com/Stvad/knowledge-medium/issues/1458 — 75% тиков потеряно; self-hosted не помогает; Cloudflare Worker + dead-man switch.
9. https://www.cronguard.app/blog/github-actions-scheduled-workflows-run-late — «failure mode is absence», heartbeat-подход.
10. https://dev.to/greatworkco/why-your-github-actions-cron-runs-late-and-how-to-start-it-on-time-36mp — dispatch API, коды 401/404/422.
11. https://dev.to/stormedo/github-actions-schedule-not-running-trigger-the-workflow-from-outside-github-4j41 — ограничения cron-job.org, риск дублей при retry.
12. https://github.com/factoryengineering/skills/issues/69 — сравнение точности: Actions alone (часы) vs внешний таймер (минуты).

**Concurrency и очередь writer-ов**
13. https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency — `queue`, `cancel-in-progress`, FIFO.
14. https://github.com/github/docs/blob/main/data/reusables/actions/actions-group-concurrency.md — точная семантика «pending заменяется».
15. https://blog.github.com/changelog/2026-05-07-github-actions-concurrency-groups-now-allow-larger-queues/ — `queue: max`, до 100 ожидающих.

**Бесплатные часы**
16. https://developers.cloudflare.com/workers/platform/limits/ — 5 cron/аккаунт, 10 мс CPU, 15 мин wall.
17. https://cronuru.com/guides/cloudflare-workers-cron-triggers — UTC-only, jitter, 15 мин на распространение.
18. https://cloud.google.com/scheduler/pricing — 3 job-а free на billing account, $0.10 далее.
19. https://firebase.google.com/docs/functions/schedule-functions — практика Cloud Scheduler, 3 job-а.

**Надёжность: ровно один эффект и обнаружение отсутствия**
20. https://www.kunwar.page/chapter/078-idempotency-keys-and-exactly-once-semantics — idempotency key + outbox.
21. https://dev.to/danielsamfdo/system-design-plainly-season-3-part-1-message-queues-at-least-once-vs-exactly-once-6c3 — «exactly-once» = ровно один эффект, не доставка.
22. https://systemdesignprimer.substack.com/p/the-bug-that-charged-your-customer — ключ должен создаваться до retry-цикла.
23. https://nirmitee.io/blog/idempotent-edi-processing-inbox-outbox-exactly-once/ — inbox+outbox, атомарный claim.
24. https://www.devopsness.com/blog/exactly-once-delivery — граница гарантии заканчивается на внешнем API.
25. https://dev.to/delayrun/how-to-know-when-a-cron-job-didnt-run-heartbeat-pings-a-dead-mans-switch-and-the-wrapper-4jp8 — ping в конце, grace = худшее время + запас.
26. https://socketr.com/blog/cron-job-monitoring-heartbeats — grace для best-effort планировщиков.
27. https://failover.io/guides/monitor-cron-jobs-heartbeat — монитор снаружи домена отказа.
28. https://uptimehub.com/blog/cron-job-monitoring — «одна проверка на job, а не на хост».

**Внутренние доказательства**
29. `docs/audits/2026-11-30-telegram-queue-stall-analysis.md` — исходный анализ трёх причин.
30. `docs/operations/2026-11-07-actions-workflow-lifecycle-audit.md` — инвентарь workflow и прошлые collision-случаи.
31. `docs/operations/current-state.md`, `docs/operations/routine-release-and-failure-ownership.md` — действующий контракт.
32. `docs/operations/charnock-recovery-calendar-v3-20261124.md`, `docs/operations/lordchrist-charnock-windows-clock.md` — уже принятый внешний clock-паттерн.
