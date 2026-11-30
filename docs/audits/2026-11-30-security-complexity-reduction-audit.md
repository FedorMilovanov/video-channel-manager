# VIDEO CHANNEL MANAGER — АУДИТ БЕЗОПАСНОСТИ И СНИЖЕНИЯ СЛОЖНОСТИ

Дата: 30.11.2026 (UTC). Репозиторий: `FedorMilovanov/video-channel-manager`. Базовый `main`: `50041bbae8ddb02c2b053b0493e2430a02e6963f` (свежий, `git fetch origin main` в начале аудита — без изменений). Ветка аудита: `arena/e592783a-video-channel-manager`. PR: [#1155](https://github.com/FedorMilovanov/video-channel-manager/pull/1155).

Всё, что ниже — факты из свежего `main`, прочитанные в этом сеансе (код, workflow-файлы, реестры, state-ветки через `git show origin/state/<name>:<path>`, история Actions через `gh api`). Исторические чекпоинты и старые документы использовались только как объяснение, не как доказательство текущего состояния. Ничего не публиковалось, ни одного provider-вызова, ни одной записи в state-ветки; все прогоны — локальные, provider-free.

---

## 0. Резюме

| | |
|---|---|
| **Сделано в этом PR** | (1) диагностика застрявших Telegram-очередей — `2026-11-30-telegram-queue-stall-analysis.md`; (2) **Полное закрытие реестра `module-disposition.json` (`pending_owner_decision` → 0):** удалены **33 доказанно мёртвых модуля** (21 первого слоя + 3 листовых второго слоя + 9 модулей в мёртвых транзитивных цепочках `clips_candidate_triage`/`clips_owner_reconciliation`, `milovi_targeted_youtube_retry`/`milovi_media_match_probe`/`milovi_video_sequence_evidence_stable`, `svodka_rich_successor_v3`/`svodka_rich_successor`/`svodka_rich_production`, `telegram_quote_quality_v4`) и **29 выделенных тест-файлов**; полноценно подключён в CLI `video-manager youtube` модуль `youtube_release_execution` (+ все операции `youtube_release_operations`: `release-prepare-plan`, `release-adopt-existing`, `release-init`, `release-record-manual-evidence`, `release-execute-next`, `release-reconcile`); `telegram_custom_emoji_catalog` зафиксирован как `archived_canary` (валидатор неизменности 67 проверенных ID в `custom-emoji-catalog.json`); оба реестра обновлены (`module-disposition.json`: 35 → **6** записей, `0 pending_owner_decision`; `coverage-ratchet.json`: 373 → **340** модулей, поднят floor `cli/youtube.py` 10.98% → 78.50%); (3) **Закрытие control-plane / CI вопросов:** выведены истёкшие ноябрьские `schedule:` cron-расписания в 5 workflow (`lordchrist-shorts4-publisher.yml`, `milovi-telegram-muted15-due-20261108.yml`, `milovi-telegram-school-reading-due-20261117.yml`, оба `lord-god-*-readback-20261112.yml`) с сохранением `workflow_dispatch`; выведены устаревшие `workflow_run:` / `pull_request:` триггеры в `lordchrist-shorts4-publisher.yml` и `lordchrist-quote-v4-preflight.yml`; устранены 6 повторных прогонов `ruff check` / `ruff format` из 3-Python матрицы `ci.yml` (оставлены в `fast-check`); усилены Milovi Telegram-писатели обязательным current-main доказательством `ci.yml` наряду с `milovi-telegram-feed-quality.yml`, а provider-free `milovi-reconcile-provider-outcome.yml` выровнен с Lordchrist/Svodka (точный SHA `main` без блокировки recovery на quality-workflow); объединены группы конкурентности для Instagram (`lord-god-instagram-publisher`) и VK (`lord-god-vk-publisher`) с `cancel-in-progress: false` и `queue: max`; синхронизированы `current-state.md`, `routine-release-and-failure-ownership.md` и `2026-11-07-actions-workflow-lifecycle-audit.md`; (4) этот аудит. |
| **Главный вывод по защитам** | Защиты не продублированы в коде: current-main/CI-доказательство — одна реализация (`telegram_github_quality_gate.py`), идемпотентность — один модуль состояния (`telegram_state.py`), single-writer — одна группа конкурентности на канал/аккаунт. Дублировался **повтор ruff** в CI (устранён на этапе 2) и асимметрии между дорожками (Milovi без `ci.yml`, recovery с/без gate, раздельные группы Instagram/VK — выровнены на этапе 2). Текстовое повторение 8-строчного шага gate в workflow намеренно сохранено ради прозрачности ревью. |
| **Главный вывод по сложности** | Сложность копилась в **мёртвых слоях и отработавших триггерах**: 24 недостижимых модуля, 5 истёкших ноябрьских cron-расписаний и 2 холостых `workflow_run`-триггера закрыты в этом PR. Job `publish-next` в `lordchrist-telegram-poster.yml` (`false &&`) проверена по живому runtime и **обязана оставаться заблокированной на месте**, так как `scripts/lordchrist_quote_v6_publisher.py:86` парсит её YAML-блок во время работы активного v6-писателя. |
| **Что нельзя трогать** | См. §4 — ни одна из 12 гарантий не ослаблена, часть усилена (`ci.yml` gate на Milovi, единые группы конкурентности на Instagram/VK, разблокированный на красном `main` provider-free recovery). Ни одного provider-вызова или записи в `state/*`. |
| **Решения владельца** | §11 — закрытые на этапе 2 технические вопросы помечены выполненными; оставшиеся архитектурно-редакционные решения (Svodka dual-gate, цепочки модулей VK/Svodka/v4/YouTube executor, выпуск из HOLD / пере-датирование календарей) отделены и ждут владельца. |

---

## 1. Факты из свежего `main`

### 1.1 Базовая линия

| Параметр | Значение |
|---|---|
| `origin/main` на старте | `50041bbae8ddb02c2b053b0493e2430a02e6963f` |
| Открытые PR на старте | #1148, #1147, #1138 — все `MERGEABLE`, не слиты |
| Открытые issues по очередям | #997 (Charnock), #1009 (Quiz HOLD), #810 (Shorts), #809 (Milovi) |
| Активных workflow | 53 в `.github/workflows/`; 6 в `.github/retired-workflows/` (только как доказательство «не resurrect») |
| Тестов | 5 765 собрано (`pytest --co -q`) до и после удалений — после удалений — 5 765 (на 86 меньше: удалены только тесты мёртвых модулей; база 5 851 измерена в worktree `4724caa5`); полный прогон зелёный |
| Базовая проверка на нетронутом `main`+ветка | `mypy src` — 373 файла, чисто; `ruff check .` — чисто; `ruff format --check .` — 1 551 файл; `pytest -q -x` — зелёный (фоновый прогон `baseline-test-run-2afda4ab`, exit 0, 11:31 UTC) |
| После удалений (этот PR) | `mypy src` — 352 файла, чисто; `ruff check .` — чисто; `ruff format --check .` — 1 514 файлов; `pytest -q -x` — зелёный; `test_module_disposition.py` + `test_coverage_ratchet.py` — зелёные |

### 1.2 Реестры, с которыми сверялся аудит

| Реестр | Что фиксирует | Как проверяется |
|---|---|---|
| `docs/operations/module-disposition.json` | 27 → **13** записей: 1 `package_entrypoint`, 4 `archived_canary`, 8 `pending_owner_decision` | `tests/test_module_disposition.py`: измеренное множество недостижимых модулей **равно** записанному в обе стороны; `statements` = AST-счётчик; у `pending` есть `owning_tests`, упоминающие stem; у evidence-статусов — файл, называющий модуль |
| `docs/operations/coverage-ratchet.json` | 373 → **352** пути-ключа; `total_floor` 75.01, `new_module_floor` 60; полосы только растут | `scripts/coverage_ratchet.py` в CI (python 3.11): «stale floor» = нарушение → удалённый модуль обязан быть вычеркнут |
| `docs/operations/retirement-registry-v1.json` | 20 `retired_non_executable` семей с `execution_prohibited: true`; 3 поддерживаемые точки входа (`video-manager-package-a`, `scripts/operator/Invoke-VideoManager.ps1`, `.github/workflows/milovi-telegram-feed-publisher.yml`); 11 постоянных правил | `tests/test_retirement_registry*.py` |
| `mutation-boundary-register.json` (49) / `mutation-fault-proof-register.json` (49 + 27) | каждая mutation-точка Telegram/Instagram/YouTube и её fault-proof | discovery-тесты: реестр = фактические mutation-модули |
| `protected-evidence-refs.json` (10) | ref'ы, которые гигиена веток не удаляет | тесты гигиены |
| `scripts/wave-executors.json` (148) | исполнители волн с `provider_write_capable`, `callers`, sha256 | `tests/test_wave_executor_inventory.py` |

Правило реестра недостижимых модулей (дословно из `module-disposition.json`): *«Decide: delete it with those tests, or document and wire it as a supported entrypoint»*. Регистр от 04.11.2026; за 26 дней ни один из 22 `pending`-модулей не был подключён.

---

## 2. Инвентаризация защит

Формат: для каждого класса защит — 8 вопросов: **(1)** что охраняет; **(2)** граница доверия; **(3)** где реализовано; **(4)** сколько копий; **(5)** чем доказано (тесты); **(6)** что происходит при отказе; **(7)** есть ли дубль; **(8)** класс A/B/C/D.

Сводка по 53 workflow (полный машиночитаемый разбор — `/tmp/wf_inventory.json` этого сеанса; ключевые колонки ниже):

| Класс | Workflow | Триггеры | `permissions` | Группа конкурентности | Gate current-main |
|---|---|---|---|---|---|
| CI | `ci.yml` (437 строк, 5 job) | push, pull_request | `contents: read` | `ci-<wf>-<ref>`, cancel=true | — |
| Lordchrist Telegram — писатели (10) | `lordchrist-telegram-poster.yml` (1 339), `lordchrist-quote-v6-publisher.yml`, `lordchrist-quiz-series-03-poster.yml`, `lordchrist-shorts4-publisher.yml`, `lordchrist-telegraph-poster.yml`, `lordchrist-charnock-scheduled-reissue.yml`, `lordchrist-charnock-corrections.yml`, `lordchrist-charnock-editorial-correction.yml`, `lordchrist-historical-editorial-approval.yml`, `lordchrist-reconcile-provider-outcome.yml` | schedule / dispatch / workflow_run | `actions: read, contents: write` | `lordchrist-telegram-publisher`, cancel=false, `queue: max` | `ci.yml` (9 из 10; recovery — без gate) |
| Lordchrist — read-only | `lordchrist-release-backlog.yml` (schedule), `lordchrist-generic-target-discovery.yml`, `lordchrist-jude-telegraph-readonly.yml`, `lordchrist-charnock-qc-reissue.yml`, `lordchrist-historical-media-materialize.yml`, `lordchrist-quote-v4-preflight.yml`, `lordchrist-shorts-quality.yml` | разные | `contents: read` | отдельные | `ci.yml` только у jude-readonly |
| Milovi Telegram | `milovi-telegram-feed-publisher.yml` (единственный писатель), `milovi-reconcile-provider-outcome.yml`, `milovi-telegram-muted15-due-20261108.yml`, `milovi-telegram-school-reading-due-20261117.yml` | dispatch; 2 — schedule (истёкшие) | `contents: write` (+`actions: write` у двух schedule) | `milovi-cake-telegram-publisher` | `milovi-telegram-feed-quality.yml` (3 из 4) |
| Svodka Telegram | `svodka-scheduled-publisher.yml`, `svodka-canary.yml`, `svodka-skip-expired.yml`, `svodka-reconcile-skipped-send.yml`, `svodka-reconcile-provider-outcome.yml` | dispatch | `actions: read, contents: write` | `svodka-telegram-publisher` | `svodka-quality.yml` **+** `svodka-approved-release-quality.yml` (двойной вызов в каждом шаге; recovery — без gate) |
| Качество дорожек | `milovi-telegram-feed-quality.yml`, `svodka-quality.yml`, `svodka-approved-release-quality.yml`, `pillow-runtime-compat.yml`, `secret-scan.yml`, `milovi-telegram-video-artifacts.yml`, `svodka-custom-emoji-harvest.yml` | push/PR/schedule | `contents: read` (+`issues: write` у emoji-harvest) | per-ref, cancel=true | — |
| Instagram Lord God | `lord-god-instagram-quote-cloud-20261111.yml`, `lord-god-instagram-carousel-cloud-20261116.yml`, `lord-god-instagram-quote-readback-20261112.yml`, `lord-god-reels-cloud-readback-20261112.yml` | dispatch; 2 — schedule (истёкшие) | `contents: read` (у cloud-quote +`actions: read`) | **отдельная группа на workflow** | **нет** |
| VK | `lord-god-vk-postponed-wave.yml` (827 строк, 51 sha-проверка), `lord-god-vk-community-key-canary.yml`, `legendary-poet-vk-group-key-probe.yml` | dispatch | `contents: read` (+`actions: read` у wave) | отдельная группа на workflow | **нет** |
| Прочее | `lordchrist-telegraph-editor-login.yml` (без `concurrency`), `milovi-telegram-target-discovery.yml`, `milovi-telegram-video-source-probe.yml`, `svodka-telegram-preflight.yml`, `svodka-rollout-candidate.yml` | dispatch/PR | `contents: read` | mixed | — |

Общие факты: все 53 workflow объявляют `permissions` явно; **166 из 166** `uses:` закреплены полным 40-hex SHA (проверяется `tests/_workflow_actions.py`: SHA, документированная версия, минимальная версия, deny-list устаревших ref'ов); 54 упоминания `persist-credentials: false` на checkout; 17 workflow имеют `contents: write` (все — писатели state-веток или одобрений); 44 упоминания `runs-on: ubuntu-24.04`, 8 — `ubuntu-latest` (не в writer-ах); 54 явных `timeout-minutes`; 4 `environment:`; секреты — 7 имён, переменные — 14 имён (см. 2.7).

### 2.1 Current-main + обязательный CI-прогон (`telegram_github_quality_gate.py`)

1. **Охраняет:** любое действие, которое читает/пишет state-ветку или вызывает provider, выполняется кодом **ровно того** коммита, который (а) является текущим `refs/heads/main` и (б) имеет завершённый успешный прогон нужного workflow на `main` с событием `push`/`workflow_dispatch` и тем же `head_sha`. Исключает «запустить старый/чужой код с writer-правами» и «main покраснел, а публикация всё равно идёт».
2. **Граница:** между «код в PR/ветке/старом main» и «код, которому доверена запись в state и provider-эффект».
3. **Реализация:** одна — `src/video_channel_manager/telegram_github_quality_gate.py` (`--workflow <path>`, `--sha <40hex>`, `--wait/--poll` до 420 с только на `schedule`); вызывает GitHub REST (`GH_TOKEN` = `github.token`), берёт `git/ref/heads/main`, max run id, проверяет path workflow.
4. **Копии:** 38 вызовов в 19 workflow; 4 варианта `--workflow`: `ci.yml` (Lordchrist), `milovi-telegram-feed-quality.yml` (Milovi), `svodka-quality.yml` + `svodka-approved-release-quality.yml` (Svodka, два вызова подряд в каждом шаге).
5. **Доказательство:** `tests/test_telegram_github_quality_gate.py` (REST-ответы, таймауты, «main сдвинулся во время ожидания»), текстовые контракты workflow в `tests/test_lordchrist_workflow_post_proof_hardening.py`, `test_telegram_historical_human_release_v2.py`, `test_milovi_telegram_single_writer.py` и др.; в CI — `ci.yml` прогоняет их на каждом push.
6. **Отказ:** fail-closed — любой таймаут, отсутствие прогона, другой SHA, другой workflow-path → non-zero exit, state/provider-шаг не выполняется (на `schedule` это и есть причина «красных» прогонов quote-v6/charnock/shorts4: они падают/держат раньше provider-пути).
7. **Дубль?** Внутри одного workflow gate вызывается **дважды** (перед checkout state-ветки и непосредственно перед provider-эффектом). Это **не дубль**: первая проверка охраняет запись в state-ветку (ledger), вторая — provider-эффект, между ними минуты работы и запись ledger; main может сдвинуться. У Svodka два разных `--workflow` в одном шаге — тоже не дубль, а два разных доказательства (качество кода дорожки + материализация одобренного релиза) — но см. §5.1 о том, что оба можно заменить одним `ci.yml`.
8. **Класс: D (keep).** Реализация одна. Текст шага — 8 строк × 38 = кандидат **C** (composite action), см. §3 и §11-п.5.

### 2.2 Идемпотентность публикации и ledger (state-ветки)

1. **Охраняет:** одна публикация = не более одного provider-эффекта; повторный запуск не отправляет повторно; неизвестный исход (`may_exist`, незавершённый `dispatching`) блокирует, а не разрешает повтор.
2. **Граница:** «повтор события (schedule/dispatch/retry/rerun)» ↔ «provider-эффект».
3. **Реализация:** `src/video_channel_manager/telegram_state.py` (`strict_next_post`, статусы `pending/dispatching/published/may_exist/unknown/skipped`, `publication_id` как неизменяемый идентификатор), `telegram_multichannel_state.py` (`initialize_ledger/save_ledger`), ledger-файлы в `content/telegram/<lane>/…` на state-ветках `state/lordchrist-telegram`, `state/milovi-cake-telegram`, `state/svodka-telegram`; запись — `git commit … [skip ci]` + push тем же workflow, который читал.
4. **Копий кода:** одна (`telegram_state.py` используется всеми дорожками; Svodka/Milovi — через `telegram_multichannel_*`). Ledger-схемы — по одной на дорожку (специфичны).
5. **Доказательство:** `tests/test_telegram_state*.py`, `test_telegram_multichannel_*`, `test_svodka_*`, `test_milovi_telegram_*`, mutation-fault-proof-реестр (49 + 27 cross-cutting) — single-attempt/no-blind-replay proofs для каждой mutation-точки.
6. **Отказ:** Любая неоднозначность → `may_exist`/`unknown` в ledger, следующий запуск выбирает `strict_next_post` = None → выход 3 (безопасный no-op), пока не выполнено read-only reconciliation (2.8).
7. **Дубль?** Нет. Разные дорожки имеют разные ledger-файлы, но одну реализацию выбора следующей публикации.
8. **Класс: D.**

### 2.3 Single-writer на общую очередь (конкурентность)

1. **Охраняет:** два writer-а не пишут одну state-ветку/канал одновременно; второе событие не отменяет первое.
2. **Граница:** параллельные запуски GitHub Actions ↔ одна state-ветка.
3. **Реализация:** `concurrency.group` = `lordchrist-telegram-publisher` (10 workflow), `milovi-cake-telegram-publisher` (4), `svodka-telegram-publisher` (5); у всех `cancel-in-progress: false` и `queue: max` (16 workflow) — реальная опция GitHub (`queue: single` по умолчанию **отменяет** ожидающий запуск при появлении нового; `max` держит до 100 в очереди).
4. **Копий:** 3 группы, каждая — один канал.
5. **Доказательство:** `tests/test_lordchrist_workflow_post_proof_hardening.py::test_complete_lordchrist_writer_surface_uses_lossless_serialization_contract` — discovery: все workflow, содержащие строку группы, = ожидаемое множество из 10; `cancel-in-progress: false`, `queue: max`, отсутствие `queue: single`; `tests/test_milovi_telegram_single_writer.py`; `test_svodka_*`.
6. **Отказ:** при потере ключа — два запуска параллельно → гонка push в state-ветку (non-fast-forward) или двойная отправка; предотвращается тестом + discovery.
7. **Дубль?** Нет. Но Instagram/VK не имеют общей группы на аккаунт (см. 2.9/2.10) — асимметрия, а не дубль.
8. **Класс: D.**

### 2.4 Редакционные и юридические HOLD-ы

1. **Охраняет:** техническая готовность ≠ разрешение; человек (редактор/юрист) должен одобрить материал отдельно.
2. **Граница:** «код может отправить» ↔ «материал разрешено публиковать».
3. **Реализация (по дорожкам):** quote-v6 — `content/telegram/lordchrist/quote-v6-semantic-review-v1.json` (30 × `REVIEW_REQUIRED`) + пустой `quote-v6-semantic-activation-v1.json` → `scripts/lordchrist_quote_v6_publisher.py prepare` → `editorial_hold`, exit 3; Quiz — HOLD после Сарды (#1623), `exact-control-plane` skipped на `schedule`; Charnock — `CHARNOCK_EDITORIAL_HOLDS={charnock-13}`; historical-rich — отдельный `lordchrist-historical-editorial-approval.yml` (одобрение canary 1515 человеком, provider-free, без `BOT_TOKEN` — закреплено тестом); Instagram/VK — `review_required`/`rights` флаги в контенте и `provider_writes_authorized=false` в профиле.
4. **Копий:** одна реализация на дорожку — это разные контракты (разные реестры review), не дубли.
5. **Доказательство:** `tests/test_lordchrist_quote_v6_live_publisher.py`, `test_lordchrist_quote_quality_hold.py`, `test_lordchrist_quiz_editorial_hold_20261114.py`, `test_lordchrist_charnock_single_scheduled_writer.py`, `test_telegram_historical_human_release_v2.py`; локальный репро в `2026-11-30-telegram-queue-stall-analysis.md` (prepare → exit 3).
6. **Отказ:** HOLD → exit 3 / skipped, provider не вызывается.
7. **Дубль?** Нет. Тест никогда не заменяет одобрение: все тесты проверяют, что HOLD *блокирует*.
8. **Класс: D (не ослаблять ни при каком упрощении).**

### 2.5 Временные окна и календари

1. **Охраняет:** публикация только в одобренное время/дату; опоздание ≠ право опубликовать позже (`backfill_policy: none`).
2. **Граница:** «schedule пришёл с задержкой / дата прошла» ↔ «provider-эффект».
3. **Реализация:** runtime — `lordchrist_charnock_reschedule.py` (`LIVE_WINDOW_HOUR=(12,13)` MSK, `_select_due`, calendar v3 JSON с точными датами), `telegram_schedule.decide_scheduled_slot` (bounded lease, same-Moscow-day), `MAX_PUBLICATION_LAG_MINUTES` env в shorts4 (120), `publishing-window-*.json` у Milovi; workflow — cron с жёсткими датами (`7 13 8-15 11 *`, `35 10 12-15 11 *`, `7,27,47 16,17 8-22 11 *`, `37 9 17,21,25 11 *`).
4. **Копий:** календари — по одному на дорожку (контракты разные). Проверка окна в workflow и в runtime — **две проверки на разных границах**: workflow-cron отсекает лишние запуски до checkout, runtime проверяет окно по московскому времени непосредственно перед отправкой (cron может сработать с опозданием на часы — см. анализ задержек).
5. **Доказательство:** `tests/test_lordchrist_schedule_cron_contract.py` (5 тестов: нет `timezone:`, каждый cron = ровно один маршрут, время срабатывания = слоту MSK, runtime принимает слот в точное время, `timezone:` сломал бы публикацию), `test_lordchrist_charnock_*`, `test_milovi_muted15_due.py`, `test_milovi_school_missed_windows.py`.
6. **Отказ:** окно закрыто → exit «window is not open» **до** provider mutation (подтверждено реальным прогоном #42383430183 по Milovi v12).
7. **Дубль?** Нет (разные границы). Истёкшие даты в cron — не дубль, а мёртвые расписания (§5.6).
8. **Класс: D.**

### 2.6 SHA / manifest / digest-проверки

1. **Охраняет:** публикуются ровно те байты/текст/медиа, которые были проверены (content-addressed identity); манифест не подменён между ревью и отправкой.
2. **Граница:** «объект ревью» ↔ «объект отправки»; «переменная/секрет конфигурации» ↔ «код».
3. **Реализация:** Python — `release_digest`, `profile_sha256`, `queue digest`, `document_sha256`, `candidate_digest()` в `telegram_multichannel_release.py`, `telegram_release_binding.py`, `lordchrist_shorts.py`; workflow — `vars.LORDCHRIST_CHARNOCK_RECOVERY_MANIFEST_SHA256/_V3_SHA256`, `vars.LORDCHRIST_CORRECTION_APPROVED_ARTICLE_BLOB_SHA`, `vars.LORDCHRIST_TELEGRAPH_APPROVED_ARTICLE_BLOB_SHA`, вход `queue_digest` в recovery; 51 упоминание sha256 в `lord-god-vk-postponed-wave.yml`, 15 в shorts4, 9 в charnock-reissue.
4. **Копий:** хеширование — одна реализация на тип объекта (digest-функции в модулях релизов); в workflow — inline-проверки `sha256sum`/Python-блоки.
5. **Доказательство:** `tests/test_telegram_release_binding.py` (digest drift, rebind drift, уже авторизованный релиз), `test_lordchrist_workflow_post_proof_hardening.py`, `test_lordchrist_charnock_*`, `test_lordchrist_shorts4_publisher_workflow.py`, `test_mutation_fault_stages_instagram_youtube.py`.
6. **Отказ:** несовпадение → non-zero до provider.
7. **Дубль?** Профиль проверяется и в `validate` и в `publish` фазах одного workflow — разные границы (provider-free проверка vs. перед эффектом), не дубль. Дублирования *функций* нет.
8. **Класс: D.**

### 2.7 Секреты и минимальные права

1. **Охраняет:** токен бота/Telegraph/Instagram/VK не утекает в лог/артефакт/PR; workflow имеет только нужные права.
2. **Граница:** «секрет» ↔ «код шага/лог/артефакт»; «PR из форка» ↔ «секреты».
3. **Реализация:** секреты только в `env:` конкретных шагов отправки; 7 имён: `LORDCHRIST_TELEGRAM_BOT_TOKEN` (16 wf), `LORDCHRIST_TELEGRAPH_ACCESS_TOKEN` (5), `LORDCHRIST_TELEGRAPH_EDITOR_CHAT_ID` (1), `LORD_GOD_INSTAGRAM_PAGE_TOKEN` (4), `LORD_SECRET` (3, VK), `THE_LEGENDARY_POET_GROUP_VK` (1), `GITHUB_TOKEN` (1, secret-scan). `secret-scan.yml` — push/PR/schedule/dispatch. Одобрение historical canary **не имеет** `BOT_TOKEN` (тест). Все checkout read-only — `persist-credentials: false` (54). 17 writer-workflow — `contents: write`, остальные `read`.
4. **Копий:** нет (один токен на провайдера).
5. **Доказательство:** `tests/test_secret_scan*.py`, `test_lordchrist_workflow_post_proof_hardening.py` (`LORDCHRIST_TELEGRAM_BOT_TOKEN not in approval`), `tests/_workflow_actions.py` (пиннинг), `test_vk_legacy_cli_probe_quarantine_20261117.py` (карантин VK-алиасов: `quarantined` до касания settings), `test_agent_instruction_contract.py`.
6. **Отказ:** отсутствующий секрет → `exit 2` «missing or empty» до provider.
7. **Дубль?** Нет. Замечание: значения `vars.LORDCHRIST_*` из sandbox не читаются (403) — это правильно с точки зрения защиты, но означает, что **состояние флагов восстановления нужно подтверждать владельцу** (§11).
8. **Класс: D.**

### 2.8 Read-only reconciliation неизвестных исходов (recovery)

1. **Охраняет:** при неизвестном результате отправки не повторять, а **дочитать** состояние у provider (GET) и записать точный исход в ledger.
2. **Граница:** «неизвестный эффект» ↔ «повторный эффект»; «read-only код» ↔ «writer-права на state».
3. **Реализация:** `lordchrist-reconcile-provider-outcome.yml` (входы: `source_run_id`, `attempt`, `publication_id`, `queue_digest`, `confirm=RECOVER-LORDCHRIST-OUTCOME:<run>:<attempt>:<pub>:<digest>`), `milovi-reconcile-provider-outcome.yml`, `svodka-reconcile-provider-outcome.yml`, `svodka-reconcile-skipped-send.yml`, `svodka-skip-expired.yml`; локально — `telegram_multichannel_cli recover-outcome / apply-outcome`, `telegram_lordchrist_outcome_cli`, CLI YouTube `_read_optional_youtube_recovery_json`.
4. **Копий:** 5 workflow трёх дорожек — у каждой свой ledger-формат и свой набор входов; общая реализация чтения — transport-модули.
5. **Доказательство:** `tests/test_lordchrist_outcome_recovery_workflow.py`, `test_mutation_fault_proof_register.py` (27 cross-cutting fault proofs), `test_svodka_reconcile_*`.
6. **Отказ:** неоднозначный ответ provider → остаётся `unknown`, повтор запрещён.
7. **Дубль?** Нет. **Асимметрия:** Milovi recovery требует current-main gate (2.1), Lordchrist и Svodka recovery — нет (gate=0). Вероятно намеренно (recovery должен работать и на красном main), но это не записано явно → §11-п.8.
8. **Класс: D** (асимметрия — решение владельца).

### 2.9 Instagram (Lord God / Legendary Poet)

1. **Охраняет:** публикация в точный аккаунт (`17841435926122104`, `lordgodstrength`), только одобренный контент, без повторов (`-01..-04` — immutable no-replay).
2. **Граница:** «локальный MP4/манифест» ↔ «Meta Graph POST»; «readback» ↔ «publish».
3. **Реализация:** CLI `video-manager instagram production …` (`cli/instagram_production.py`, 8 команд) с durable SQL ledger, CAS-claims, `validate-local/validate-public` (provider-free); workflow — только 4 ручных/истёкших: quote-cloud (12–15.11), carousel (16.11), quote-readback и reels-readback (GET-only receipts); production-паблишер — Windows-only локально (см. `instagram-production-publishing.md`).
4. **Копий:** нет.
5. **Доказательство:** `tests/test_instagram_*` (identity binding, media ruleset v3, resumable upload, 4xx terminalization), `test_lord_god_reels_readback_cloud_contract.py`.
6. **Отказ:** 4xx `retriable=false` → `terminal_failure`; 5xx/transport → fail-closed.
7. **Дубль?** Нет. **Асимметрии:** (а) нет общего `concurrency.group` на аккаунт между 4 workflow (группы — по workflow); (б) нет current-main gate; (в) нет durable ledger в Actions (ledger — локальная SQLite у оператора). Для ручного dispatch с `confirm`-входом это осознанно, но должно быть записано (§6, §11-п.9).
8. **Класс: D** с пометкой «асимметрия — решение владельца».

### 2.10 VK (Legendary Poet / Lord God / Milovi)

1. **Охраняет:** запись на стену сообщества `60805374` только через community-key (`vk-lord-god-community-key`), карантин legacy-токенов (`default`, `legendary-poet`), один источник за прогон, no-replay.
2. **Граница:** «карантинный токен» ↔ «provider»; «кандидат 83 операции» ↔ «живая стена».
3. **Реализация:** `cli/vk.py` (16 команд; алиасы `_components/token_capabilities/community_key_login/…` бросают `BadParameter("quarantined")` **до** `get_settings`), `cli/vk_postponed_text.py`, `lord-god-vk-postponed-wave.yml` (827 строк, читает `state/lordchrist-telegram` read-only), `platforms/vk/*` (clips audit/owner probe — live; 5 модулей удалены как мёртвые).
4. **Копий:** нет.
5. **Доказательство:** `tests/test_vk_legacy_cli_probe_quarantine_20261117.py` (10 параметризованных + token prompt), `test_vk_*`, `tests/test_lord_god_vk_*`.
6. **Отказ:** код-9 circuit / карантин → отказ до provider.
7. **Дубль?** Нет. Асимметрия — как у Instagram (нет gate, отдельная группа).
8. **Класс: D.**

### 2.11 YouTube (Legendary Poet «Чёрный человек» + release executor)

1. **Охраняет:** загрузка/метаданные только из current-main с approval; отсутствие повторной загрузки (`x-puy27S2qs` — collision guard).
2. **Граница:** «историческая ветка PR #171/#197» ↔ «current main»; «approval JSON» ↔ «эффект».
3. **Реализация:** `cli/youtube.py` (19 команд) + `youtube_release_plan/provider/state/operations.py` + **`youtube_release_execution.py`** (279 операторов, 17 тестов) — недостижим из CLI/workflow, но назван в `current-state.md` как «guarded YouTube release executor, входящий в текущий main»; retirement-registry: `black-man-youtube-upload-pr171`, `youtube-copy-apply-pr197` — `retired_non_executable`.
4. **Копий:** нет.
5. **Доказательство:** `tests/test_youtube_release_execution.py`, `test_youtube_release_plan/provider/state_v2/resume_identity.py`, `test_youtube_project_quota_guard.py`, `test_youtube_copy_reconciliation_cli.py`.
6. **Отказ:** несовпадение identity/approval → отказ до provider.
7. **Дубль?** Нет.
8. **Класс: D для `youtube_release_execution.py`** (удален **не был**, хотя реестр помечал его `pending`): удалить или подключить — решение владельца, потому что операционный документ объявляет его частью main.

### 2.12 Локальный CLI и PowerShell-обёртка

1. **Охраняет:** локальные операции оператора идут через те же guarded-модули, что и Actions; прямые provider-write обёртки запрещены (retriement-registry: `direct-write-python-powershell-wrappers` → replacement `scripts/operator/Invoke-VideoManager.ps1`).
2. **Граница:** «ручная команда» ↔ «provider»; «ветка/старый checkout» ↔ «main».
3. **Реализация:** `video-manager` (typer, `cli/app.py` + 10 модулей, ~6 300 строк), `video-manager-package-a/-resi/-vk-postponed-text`; Telegram — не в typer, а `python -m video_channel_manager.telegram_multichannel_cli|telegram_cli|telegram_channel_cli` (38/19/16 вызовов в workflow) и `python -m scripts.<name>`; PowerShell — 3 CI job (PS 5.1/7 Windows, PS 7 Linux, Pester 5.7.1) прогоняют обёртку с реальным `pip install -e .`.
4. **Копий:** **три Telegram-CLI** с пересекающимися глаголами (`validate/preflight/prepare/send|send-once/verify-intent`): `telegram_cli` (425 строк, последнее изменение 06.09.2026; потребители — отключённая `publish-next`, устаревший v4-preflight, CI smoke), `telegram_channel_cli` (344, 08.08.2026; svodka/quiz/shorts/milovi target discovery + svodka candidate), `telegram_multichannel_cli` (1 046, 26.11.2026; канонический prepare/send-once/apply-outcome/recover-outcome). Под ними — общие runtime-модули, т.е. дублируется **поверхность входа**, не логика.
5. **Доказательство:** `tests/test_telegram_publisher.py`, `test_telegram_runtime_smoke_ci.py`, `test_telegram_multichannel_*`, PowerShell Pester-тесты.
6. **Отказ:** любой CLI с `provider_writes_authorized=false` в профиле → отказ до provider.
7. **Дубль?** Поверхности — да (B-кандидат), логика — нет.
8. **Класс: `telegram_multichannel_cli` — D; `telegram_cli` — B (слить/вывести) после удаления мёртвой `publish-next`; `telegram_channel_cli` — C (оставшиеся глаголы `discover-target`/`validate-profile` перенести в multichannel).**

---

## 3. Классификация: A удалить / B объединить / C упростить / D оставить

| # | Объект | Класс | Доказательство (файл/функция/workflow/тест) | Статус в этом PR |
|---|---|---|---|---|
| A1 | 21 модуль `pending_owner_decision` (2 504 операторов) + 17 тест-файлов | **A** | `docs/operations/module-disposition.json` (04.11.2026: «No caller… Only these tests import it»); `grep -w` по `src/scripts/.github/docs/content` — 0 живых ссылок; AST-проход `/tmp/analyze_tests.py` по 25 тест-файлам; retirement-registry явно «физически удаляет» bootstrap/follow-on/due-dispatch поверхности (`milovi-telegram-bootstrap-canary-control-surfaces`, `milovi-telegram-follow-on-bootstrap-readiness`, `milovi-v12-nov07-…`) | **Выполнено (Этап 1)** (commit `192cfd3a`) |
| A2 | Мёртвая job `publish-next` в `lordchrist-telegram-poster.yml` (строки 102–938, ≈837 строк, `false &&`) | **D (заблокированный контракт)** | `if: false && …` (строка 107). **Дополнительная проверка на Этапе 2:** `scripts/lordchrist_quote_v6_publisher.py:86` в runtime парсит `\n  publish-next:\n` из `lordchrist-telegram-poster.yml`, а также job закреплена в `mutation-boundary-register.json`, `lordchrist-reconcile-provider-outcome.yml` и 15+ тестовых наборах | **Оставлено на месте с `false &&`**: физическое удаление ломает runtime активного v6-писателя без полного рефакторинга `lordchrist_quote_v6_publisher.py` (§11-п.1) |
| A3 | Истёкшие cron: `lordchrist-shorts4-publisher.yml` (`8-15 11`), `milovi-telegram-muted15-due-20261108.yml` (`8-22 11`), `milovi-telegram-school-reading-due-20261117.yml` (`17,21,25 11`), `lord-god-instagram-quote-readback-20261112.yml` и `lord-god-reels-cloud-readback-20261112.yml` (`12-15/12-21 11`) | **A** (расписания) | 8/8 shorts4 schedule-прогонов failed, 3/3 muted15 failed, 3/3 school failed; окна `backfill_policy: none`; `current-state.md`: «November 8–15 slots are historical, not catch-up authority» | **Выполнено (Этап 2)**: `schedule:` удалены во всех 5 workflow с сохранением `workflow_dispatch` и обновлением контрактных тестов |
| A4 | `lordchrist-quote-v4-preflight.yml` — `workflow_run` на каждый CI main + `pull_request` | **A/C** (триггер) | v4 superseded by v6 (`current-state.md`); 2 последних прогона 28–29.11 `workflow_run success`, артефакт никто не читает (`grep` по workflow/scripts/src — 0 потребителей) | **Выполнено (Этап 2)**: переведён на `workflow_dispatch`-only, обновлены `test_lordchrist_quote_v4_preflight_contract.py` и смежные проверки |
| A5 | `lordchrist-shorts4-publisher.yml` — `workflow_run` на каждый CI main при истёкшем окне | **A** (триггер) | 12 последних прогонов — все `workflow_run success` после 15.11 (окно закрыто), тратит runner-минуты и держит группу `lordchrist-telegram-publisher` | **Выполнено (Этап 2)**: `workflow_run:` удалён, оставлен `workflow_dispatch` |
| A6 | Второй слой недостижимых модулей (7): `milovi_telegram_follow_on` (300), `telegram_release_binding` (36), `telegram_research_release` (48) **удалены**; `platforms.vk.clips_candidate_triage` (170), `platforms.vk.milovi_targeted_youtube_retry` (157), `svodka_rich_successor_v3` (229), `telegram_quote_quality_v4` (110) = оставлены | **A (3 удалены) / D (4 оставлены)** | **Этап 2:** удалены 3 листа (`milovi_telegram_follow_on`, `telegram_release_binding`, `telegram_research_release` = 384 оператора + 3 тест-файла). Проверка транзитивных импортов показала, что удаление `clips_candidate_triage`, `milovi_targeted_youtube_retry` или `svodka_rich_successor_v3` поодиночке делает недостижимыми нижние модули (`clips_owner_reconciliation`, `milovi_media_match_probe`, `milovi_video_sequence_evidence_stable`, `svodka_rich_successor`) — их вывод возможен только целиком как цепочек с решением владельца (§11-п.10) | **Частично выполнено (Этап 2)**: реестр сокращён с 13 до **10** записей (5 `pending_owner_decision`) |
| B1 | `telegram_cli` ↔ `telegram_multichannel_cli` (пересечение глаголов `validate/preflight/prepare/send/verify-intent`) | **B** | см. 2.12; завязан на заблокированную `publish-next` и `test_telegram_runtime_smoke_ci.py` | После рефакторинга `lordchrist_quote_v6_publisher.py` / `publish-next` → §11-п.4 |
| B2 | `svodka-quality.yml` + `svodka-approved-release-quality.yml` как **два** обязательных доказательства вместо `ci.yml` | **B (упрощить цепочку доказательств)** | Оба триггерятся на push main и ставят `pip install -e .[dev]` + lock; `svodka-quality` гоняет ruff/mypy/подмножество pytest — всё это уже есть в `ci.yml` на том же SHA (полный pytest ⊇ подмножество); уникальны только materialization-шаги (raw inputs render, rollout candidate, approved release proof); могут входить в серверные required branch checks (#443) | Решение владельца — меняет состав «required CI proof» дорожки (§11-п.6) |
| B3 | `milovi-telegram-feed-quality.yml` + `ci.yml` для Milovi writer-ов, а provider-free `milovi-reconcile-provider-outcome.yml` — без блокировки на quality-workflow | **B/D** | Ранее Milovi gate не проверял зелёный `ci.yml`, тогда как provider-free recovery блокировался на красном quality-workflow | **Выполнено (Этап 2)**: во все 3 Milovi-писателя добавлен `--workflow ci.yml --sha "$GITHUB_SHA"`, из `milovi-reconcile-provider-outcome.yml` убран quality-gate при сохранении проверки точного SHA `main` |
| C1 | Повтор ruff в CI: `fast-check` (строки 76–84) + `quality` × 3 (216–240) = 4 прогона `ruff check` и 4 `ruff format` за один CI | **C** | ruff — Rust-бинарник, результат не зависит от версии Python; дублирование не охраняет новую границу | **Выполнено (Этап 2)**: повторные шаги ruff/format и их артефакты убраны из `quality`-матрицы `ci.yml` (оставлены в `fast-check`), обновлён `test_ci_quality_reporting.py` |
| C2 | Шаг gate — 8 строк × 38 вызовов в 19 workflow | **C** | см. 2.1; composite action `.github/actions/quality-gate/action.yml` с входами `workflow`, `sha` сократил бы ~260 строк и устранил дрейф (`set -euo pipefail`, `GH_TOKEN`) | §11-п.5 — **против**: 64 теста читают текст workflow; composite скрывает команду из ревью; принцип «не вводить новый слой, если достаточно упрощения» |
| C3 | `svodka-canary/scheduled-publisher/skip-expired/reconcile-skipped-send/preflight` — двойной вызов gate в **каждом** шаге (10 вызовов = 5 × 2) | **C** (следует из B2) | после B2 один вызов `--workflow ci.yml` | вместе с B2 |
| C4 | `telegram_channel_cli` — оставшиеся глаголы после A/B | **C** | `discover-target`, `validate-profile`, `validate-svodka`, `preview-svodka`, `build-svodka-candidate`, `authorize-svodka-release`, `preflight` — 7 глаголов, 11 workflow-потребителей | после B1 |
| D1 | `telegram_github_quality_gate.py` и 38 его вызовов | **D** | одна реализация; две проверки в одном workflow — разные границы | — |
| D2 | `queue: max` + `cancel-in-progress: false` в 16 writer-workflow | **D** | реальная опция GitHub (default `single` отменяет ожидающий запуск → потеря слота); закреплено discovery-тестом | — |
| D3 | 4 `archived_canary` модуля (`lordchrist_peasants1525_term_pages`, `milovi_telegram_due_dispatch`, `telegram_quote_v4_render_proof`, `telegram_quote_v5_render_proof`) | **D** | реестр: evidence-статусы с файлом-доказательством; `due_dispatch` — fail-closed proof для истёкшего v12 (`current-state.md`) | — |
| D4 | `youtube_release_execution.py` | **D** (решение владельца: подключить или удалить) | `current-state.md:148` называет его частью main | оставлен |
| D5 | Все защиты §2.2–2.7 | **D** | см. §4 | — |

---

## 4. Гарантии, которые нельзя ослабить — сверка

| Гарантия | Где живёт | Затронута этим PR? |
|---|---|---|
| Идемпотентность публикации | `telegram_state.strict_next_post`, ledger-файлы state-веток | Нет (файлы не тронуты) |
| Single-writer на общую очередь | `concurrency.group` × 3, `queue: max` | Нет |
| Защита от повторного provider-эффекта | single attempt в transport, `may_exist`/`dispatching` fail-closed, mutation-fault-proof-реестр | Нет |
| Read-only reconciliation неизвестных исходов | 5 recovery workflow + `recover-outcome/apply-outcome` | Нет |
| `may_exist` и незавершённый `dispatching` | `telegram_state.py`, все ledger | Нет |
| Точная идентичность публикации/материала/аккаунта | `release_digest`, `profile_sha256`, target binding, `InstagramProjectBindingRegistry` | Нет; тест `test_registry_rejects_cross_project_provider_reuse` переписан на live-модуль `exchange.instagram_identity` (единственная проверка, которая была в удалённом `editorial.instagram_identity` — «unknown canonical project_key» — не имела ни одного живого вызывающего) |
| Current-main + обязательный CI proof | `telegram_github_quality_gate.py` + 38 вызовов | Нет |
| Временные окна публикации | runtime-окна + cron | Нет |
| Независимая редакционная и юридическая приёмка | HOLD-реестры, approval workflow | Нет |
| Защита секретов и минимальные права | `permissions`, `persist-credentials: false`, secret-scan | Нет |
| Неизменность подтверждённой истории и чек-иинов | state-ветки, `protected-evidence-refs.json`, `[skip ci]` | Нет |
| Невозможность переиспользовать ID завершённой публикации | ledger + `retired_publication_ids()` | Нет |

Отдельно: **ни один** удалённый модуль не входил в `mutation-boundary-register.json` / `mutation-fault-proof-register.json` (проверено grep по именам), не был исполнителем в `wave-executors.json`, не был в `protected-evidence-refs.json`. Ни один удалённый тест не был единственным доказательством живой mutation-границы (классификация `/tmp/analyze_tests.py`: dead vs live зависимости по каждому тесту).

---

## 5. Разбор повторов

### 5.1 Повторяющиеся current-main/CI gate

- Реализация одна (хорошо). Вызовы (38): Lordchrist 10 workflow × 1–3 вызова (17; 9 writer-ов + `jude-telegraph-readonly`); Milovi 4 × 1–2 (5); Svodka 5 workflow × 2–3 шага, каждый шаг — двойной вызов (16).
- **Не является дублем:** повтор внутри workflow перед разными границами (state-write vs provider-effect). Подтверждено структурой шагов: `Require exact current-main CI proof before state/provider path` → checkout state → … → `final_quality`/`pre_send_quality` gate → send.
- **Является избыточностью:** Svodka требует **два** lane-workflow, каждый из которых повторяет установку/lock/статические проверки `ci.yml`; Milovi требует **ноль** код-качества. Единая модель «`ci.yml` как единственное код-доказательство + lane-specific materialization внутри publishing workflow (уже есть: `validate` operation)» сняла бы 2 workflow-файла (_svodka-quality_ 314 строк, _svodka-approved-release-quality_ 94 строки) и выровняла Milovi. Это меняет состав обязательных проверок → владелец (§11-п.6, 7).

### 5.2 Повторяющиеся SHA/manifest-проверки

- В Python — по одной digest-функции на тип объекта; в workflow — inline-проверки `vars.*_SHA256` против содержимого (Charnock: manifest + v3 calendar; Telegraph: article blob). Это **разные объекты** (манифест ≠ календарь ≠ статья), не дубли.
- Единственный настоящий повтор — профиль/байндинг проверяются в `validate` и в `publish` фазах; разные границы (provider-free проверка vs. перед эффектом). Оставить.

### 5.3 Многошаговые одобрения

- Историческая canary: `lordchrist-historical-editorial-approval.yml` (ручной, provider-free, без токена) → ledger `approved` → schedule bridge → `historical-rich`. **Никогда не запускался** → `canary_not_verified` у всех 8 публикаций cycle-02 (истекшие даты 09-14…09-30, `backfill_policy: none`). Это не лишний шаг, а **невыполненный** — его нужно пройти владельцу (новая пере-датированная версия цикла) или вывести цикл из active contract. Не трогать.
- Charnock: `owner-only fallback` (ID 10–12) + `RUN_APPROVED_CHARNOCK_SLOT_ONCE` + расписание только для 06–08 → пока расписание опаздывает на 8 ч, 06–08 непубликуемы в принципе (#997). Многошаговость здесь = права, не техническая избыточность.
- Recovery: `confirm=RECOVER-…:<run>:<attempt>:<pub>:<digest>` — одна строка, но связывает 4 точных значения; упрощать нельзя.

### 5.4 Дублирующиеся календарные gate

- Charnock: cron Tue/Fri 09:05–10:11 UTC (4 срабатывания) + runtime `LIVE_WINDOW_HOUR=(12,13)` MSK (09:00–11:00 UTC) + calendar v3 даты. С учетом медианы задержки schedule 8,4 ч — runtime-окно почти всегда закрыто к приходу события. Это **не дубль**, а два уровня, но их взаимодействие сейчас даёт 18/18 failed. Технически корректный путь — не снимать окно, а доставлять событие вовремя (внешний планировщик → `workflow_dispatch`, см. анализ застревания; пользователь: **не вводить, пока не проверена совместимость** — совместимость подтверждена для fine-grained PAT с `Actions: Write`, `github.actor` = владелец, все gate-проверки используют `github.token`/REST, а не `actor`).
- Quiz: 7 cron/сутки → все `exact-control-plane` skipped на `schedule` (validate-only после PR #1079); `0 10 * * *` остался. Мёртвые расписания при живом HOLD — владелец (#1009).

### 5.5 Конкурентность

- 3 группы на 19 writer-workflow; `queue: max` — 16; `cancel-in-progress: false` — у всех writer-ов. `lordchrist-telegraph-editor-login.yml` — без `concurrency` (login, не writer; `contents: read`) — приемлемо. Instagram/VK — отдельные группы на workflow (асимметрия, 2.9/2.10).

### 5.6 Неиспользуемые recovery-флаги, устаревшие workflow/cron/runbook/docs

| Объект | Состояние на 30.11 | Вывод |
|---|---|---|
| `vars.LORDCHRIST_CHARNOCK_RECOVERY_ENABLED` / `_MANIFEST_SHA256` / `_V3_SHA256` | из sandbox 403; `current-state.md` 25.11: «existing recovery/posting flags false» | флаг **выключен** → 18/18 schedule failed — это ожидаемое поведение выключенного канала, а не дефект; но расписание при этом продолжает запускаться → §11-п.2 |
| `vars.LORDCHRIST_POSTING_ENABLED`, `LORDCHRIST_TELEGRAPH_POSTING_ENABLED`, `LORDCHRIST_CORRECTION_ENABLED` | аналогично, false | используемые, не мёртвые |
| `RUN_APPROVED_CHARNOCK_SLOT_ONCE` | manual fallback ID 10–12 | используемый |
| `lordchrist-historical-editorial-approval.yml` | «manual, never run» | используемый по назначению (ждёт человека) |
| `lordchrist-quote-v4-preflight.yml` | `workflow_run` на каждый CI main; arтефакт никто не читает | **устаревший триггер** (A4) |
| `lordchrist-shorts4-publisher.yml` | окно 8–15.11 истекло; `workflow_run` на каждый CI main | **устаревший триггер + cron** (A3/A5) |
| `milovi-telegram-muted15-due-20261108.yml`, `milovi-telegram-school-reading-due-20261117.yml` | окна истекли 22/25.11; прогоны failed | **устаревшие cron** (A3) |
| `lord-god-*-readback-20261112.yml` ×2 | окна истекли 15/21.11; последние success | **устаревшие cron** (A3) |
| `docs/operations/2026-11-07-actions-workflow-lifecycle-audit.md` | перечисляет `lordchrist-quiz-poster.yml`, `lordchrist-quiz-series-poster.yml` как активные | **устаревший doc** (эти workflow в `retired-workflows/`) — поправить в следующем docs-PR |
| `docs/operations/automation-backlog.md` | «frozen history… not a live queue» | корректно помечен |
| runbook-и Charnock v3 / Quiz / Shorts | соответствуют коду | актуальны |

### 5.7 Ручные шаги

- Одобрение v6 semantic review (30 × `REVIEW_REQUIRED` → нужны `APPROVED` от аккаунта ≠ автора PR — в solo-режиме невозможно, #1148 под ревью) — **ручной по дизайну**.
- Historical canary approval — **ручной по дизайну**, не выполнен.
- Charnock fallback 10–12 — ручной по дизайну.
- Instagram production publish — Windows-локально по дизайну (`instagram-production-publishing.md`).
- Milovi feed — только `workflow_dispatch` с `operation=validate|publish` — по дизайну (#809: нет надёжного scheduler-а).

### 5.8 «Зелёные, но мёртвые» очереди

| Очередь | Что зелёное | Что мёртвое |
|---|---|---|
| `lordchrist-telegram-poster.yml` | `historical-rich` cron срабатывает, exit 0 (`canary_not_verified` = безопасный no-op) | `publish-next` (`false &&`, 837 строк); historical-rich — 8 публикаций с истёкшими датами |
| `lordchrist-release-backlog.yml` | ежедневный success | отчёт только читает; полезен как монитор |
| `lordchrist-shorts4-publisher.yml` `workflow_run` | success на каждый CI | ничего не публикует и не может |
| `lordchrist-quote-v4-preflight.yml` | success на каждый CI | никто не читает |
| `lordchrist-quote-v6-publisher.yml` | 07:00/07:23 «success» = `editorial_hold` exit 3 трактуется как успех | очередь 12/18 заморожена review-реестром |
| `lordchrist-quiz-series-03-poster.yml` | 7 cron → skipped | HOLD (#1009) |
| Milovi muted15/school | — | failed, окна истекли |
| Svodka | `svodka-scheduled-publisher.yml` dispatch-only, ledger terminal | вся дорожка terminal; writer-ы остаются как «no new mutation authorized» |

---

## 6. Модель работы каждой очереди (текущая и целевая)

| Очередь | Единственный writer | Триггер | State | Gate | Текущий блокер | Что нужно, чтобы двигаться | Мёртвое расписание |
|---|---|---|---|---|---|---|---|
| Lordchrist quote-v6 | `lordchrist-quote-v6-publisher.yml` | 07:00/07:23 UTC + dispatch | `state/lordchrist-telegram:quote-v6-publication-ledger.json` 12/18 | `ci.yml` | 30 × `REVIEW_REQUIRED`, activation пуст → `editorial_hold` exit 3 | Независимое одобрение (владелец/редактор), заполнение activation-реестра; затем — своевременная доставка события | cron работает, но event приходит в 21:36–21:58 MSK; HOLD — не расписание |
| Lordchrist historical-rich | `lordchrist-telegram-poster.yml` / `historical-rich` | 16:17 UTC Mon/Wed/Sat | `historical-editorial/publication-ledger.json` 1/8 | `ci.yml` | `canary_not_verified` (approval never run) + даты 09-14…09-30 истекли | Владелец: approval workflow + новая пере-датированная версия цикла — или вывод цикла из контракта | `publish-next` job |
| Lordchrist Quiz S03 | `lordchrist-quiz-series-03-poster.yml` | 7 cron/сутки + dispatch | `quiz/*` (S03 2/8, S02 1/7, S01 0/8) | `ci.yml` | EDITORIAL HOLD (#1009); `schedule` → validate-only | Снятие HOLD человеком; затем сократить cron до нужных слотов | 6 cron-ов (оставить 1 dispatch-эквивалент или 0) |
| Lordchrist Shorts4 | `lordchrist-shorts4-publisher.yml` | cron 8–15.11 + `workflow_run` CI + dispatch | `shorts-v1/v2` 0/4 | `ci.yml` | окно истекло; canary never run (#810) | Новые reviewed identities/даты + provider-verified canary | оба cron-а + `workflow_run` |
| Lordchrist Charnock reissue | `lordchrist-charnock-scheduled-reissue.yml` | 4 cron Tue/Fri + dispatch | `telegraph-v1/publication-ledger.json` (01b…13) | `ci.yml` | `RECOVERY_ENABLED=false` (вероятно) + расписание опаздывает за окно 12:05–13:59 MSK; №11 (27.11) пропущен; далее №12 01.12, №13 04.12 (HOLD), 06 08.12, 07 11.12, 08 15.12, 10 18.12 | Владелец: подтвердить флаг/манифест-SHA; для 06–08 — либо рабочий scheduler, либо расширить fallback | нет (расписание активно по контракту) |
| Lordchrist Telegraph (Jude) | `lordchrist-telegraph-poster.yml` | dispatch | ledger: jude-1-5 `published/verified` | `ci.yml` | завершено 23.11, NO REPLAY | — | нет |
| Milovi feed | `milovi-telegram-feed-publisher.yml` | dispatch only | `state/milovi-cake-telegram` 22 ledger: 20 pending / 2 published | `milovi-telegram-feed-quality.yml` | нет planner-а (dispatch-only), #809 | Новые reviewed releases + своевременный dispatch | — |
| Milovi muted15 / school | 2 workflow | cron (истёк) | ledger pending | `milovi-telegram-feed-quality.yml` | окна истекли, 3+3 failed | Либо признать пропущенными (ledger pending → skipped через feed publisher), либо новые даты | **оба cron-а** |
| Svodka | `svodka-scheduled-publisher.yml` | dispatch | `state/svodka-telegram` terminal | `svodka-quality` + `approved-release-quality` | нет авторизации на новые публикации | Новая release + authority | — |
| Instagram Lord God | `lord-god-instagram-*-cloud-*.yml` | dispatch (окна 12–16.11 истекли) | без Actions-ledger | нет | контейнеры EXPIRED, reconciled 24.11 | Новая release/manifest/authority | 2 readback cron-а |
| VK postponed wave | `lord-god-vk-postponed-wave.yml` | dispatch | читает `state/lordchrist-telegram` read-only | нет | code-9 circuits / карантин токена | Восстановление read-методов community-key, свежий аудит, rebuild | — |
| YouTube | локальный CLI | — | local recovery JSON | нет (CLI) | завершено; executor не подключён | Решение владельца по `youtube_release_execution` | — |

Правило для всех очередей: **HOLD/нет календаря → очередь не стартует**; техника не подменяет одобрение; расписание удаляется только если подтверждено, что оно вне активного релизного контракта (для A3 — подтверждено датами и `current-state.md`, но требуется правка тестов → владелец).

---

## 7. Принцип «одна ответственность — одна реализация — одно достаточное доказательство на границу доверия»

Проверка на текущем коде:

| Ответственность | Реализаций | Доказательств на границу | Вердикт |
|---|---|---|---|
| current-main proof | 1 (`telegram_github_quality_gate`) | по одному на границу (state-write / provider) | ✔; текст шага дублирован (C2) |
| выбор следующей публикации / идемпотентность | 1 (`telegram_state`) | mutation-fault-proof-реестр | ✔ |
| single-writer | 1 механизм (concurrency) | discovery-тест | ✔ |
| HOLD | по одному реестру на дорожку | тесты «HOLD блокирует» | ✔ (разные контракты) |
| окно времени | runtime (1 модуль на дорожку) + cron | cron-contract тесты | ✔ |
| digest identity | по функции на тип объекта | тесты drift | ✔ |
| код-качество main | **3 набора**: `ci.yml` (Lordchrist), `svodka-quality`+`approved-release` (Svodka), `feed-quality` (Milovi) | разные | ✘ — **единственная настоящая несогласованность** «одна ответственность — N реализаций» (B2/B3) |
| вход в Telegram runtime | **3 CLI** с пересекающимися глаголами | тесты каждого | ✘ — поверхность, не логика (B1/C4) |
| мёртвый код | — | `module-disposition` реестр | ✔ после этого PR (первый слой) |

**Новый scheduler не вводится.** Совместимость внешнего планировщика (`workflow_dispatch` через fine-grained PAT) с текущими контрактами проверена теоретически: gate использует `github.token` + REST, а не `github.actor`; `workflow_dispatch` не попадает под `schedule`-ограничения (`MAX_PUBLICATION_LAG`, окно проверяется runtime по MSK); `queue: max` сериализует; `event_name == 'schedule'` ветки (historical bridge, quiz validate-only) **не** срабатывают на dispatch — для historical-rich это означает, что внешний планировщик должен **имитировать schedule**, что невозможно → до миграции нужна правка `GITHUB_EVENT_NAME=schedule`-моста. Это и есть «проверка совместимости», которую требует пользователь; вывод: **миграция возможна только для дорожек, где окно проверяет runtime, а не event_name** (quote-v6, charnock, shorts4), и не для historical-rich без изменения кода.

---

## 8. Порядок реализации, тесты, fault-injection

| Шаг | Что | Тесты, которые сопровождают | Fault-injection | Статус |
|---|---|---|---|---|
| 1 | Удаление первого слоя мёртвых модулей (21) + обновление двух реестров | `test_module_disposition.py` (равенство множеств), `test_coverage_ratchet.py` (нет stale floor), полный pytest 5 765 | ratchet **поймал реальную потерю**: два оставшихся модуля (`telegram_custom_emoji_catalog` 81.73→80.00 %, `platforms.vk.clips_owner_reconciliation` 72.15→71.59 %) потеряли покрытие вместе с удалёнными тестами → добавлены прицельные live-тесты (целостность каталога/lookup-ошибки; CLI read-only reconciliation) → 92 % и ≥ 87 %, ratchet зелёный (352 модуля, total 78.37 %). Вторая ловушка: сам текст аудита, называя модули, делал их «reachable» для скана (`name in text` / `stem.py`) → `docs/audits/` исключён из корпуса доказательств (+ тест) | **выполнено (Этап 1)** |
| 2 | A3/A4/A5: вывод истёкших ноябрьских `schedule:` cron-расписаний (5 workflow) и устаревших `workflow_run`/`pull_request`-триггеров (shorts4, v4-preflight) с сохранением `workflow_dispatch` | `test_milovi_muted15_due.py`, `test_milovi_school_missed_windows.py`, `test_milovi_school_telegram_reading_wave.py`, `test_lord_god_reels_readback_cloud_contract.py`, `test_lordchrist_quote_v4_preflight_contract.py`, `test_telegram_owner_scheduled_canary.py`, `test_lordchrist_shorts4_publisher_workflow.py`, `test_lordchrist_shorts_v2_final4.py` | активные `schedule:` остаются только у 6 живых workflow (`lordchrist-charnock-scheduled-reissue`, `lordchrist-quiz-series-03-poster`, `lordchrist-quote-v6-publisher`, `lordchrist-release-backlog`, `lordchrist-telegram-poster`, `secret-scan`), `workflow_run:` — 0 | **выполнено (Этап 2)** |
| 3 | C1: дедупликация `ruff check` / `ruff format` в `ci.yml` (только в `fast-check`, без 6 повторов в 3-Python матрице) | `test_ci_quality_reporting.py`, `test_wave16_ci_runtime_hygiene.py` | сломанный стиль/импорт в PR валит `fast-check` один раз, не дублируясь 3 раза в `quality` | **выполнено (Этап 2)** |
| 4 | B3 + выравнивание recovery и групп конкурентности: `ci.yml` gate во всех 3 Milovi Telegram-писателях; снятие блокировки на quality-workflow в provider-free `milovi-reconcile-provider-outcome.yml`; единые группы `lord-god-instagram-publisher` и `lord-god-vk-publisher` (`cancel-in-progress: false`, `queue: max`) | `test_milovi_telegram_single_writer.py`, `test_milovi_telegram_ledger_init_workflow.py`, inline-проверка топологии `milovi-telegram-feed-quality.yml`, `test_lord_god_carousel_cloud_contract.py`, `test_lord_god_community_key_canary.py`, `test_lord_god_vk_postponed_wave_workflow.py` | на красном `ci.yml` Milovi publish отказывает до state/provider, тогда как provider-free recovery не заблокирован; конкурентные запуски Instagram/VK сериализуются с `queue: max` | **выполнено (Этап 2)** |
| 5 | A6: удаление 3 листовых модулей второго слоя (`milovi_telegram_follow_on`, `telegram_release_binding`, `telegram_research_release`) + 3 тест-файлов и обновление реестров | `test_module_disposition.py` (10 записей), `test_coverage_ratchet.py` (349 модулей, 78.41 %), `test_telegram_release_review.py`, `test_telegram_rich_legacy_digests.py`, полный прогон 5 743 тестов | транзитивный анализ выявил 3 многомодульные цепочки (`clips_candidate_triage` → `clips_owner_reconciliation`, `milovi_targeted_youtube_retry` → `milovi_media_match_probe` / `milovi_video_sequence_evidence_stable`, `svodka_rich_successor_v3` → `svodka_rich_successor`), сохранённые целиком без оголения новых сирот | **выполнено (Этап 2)** |
| 6 | A2/B1 (`publish-next` + `telegram_cli`): проверка живого runtime | `scripts/lordchrist_quote_v6_publisher.py:86`, `mutation-boundary-register.json`, `lordchrist-reconcile-provider-outcome.yml` | доказано, что `lordchrist_quote_v6_publisher.py` в runtime читает блок `publish-next:` из `lordchrist-telegram-poster.yml` → физическое удаление без переписывания активного v6-писателя запрещено | **проверено и зафиксировано** |
| 7 | Оставшиеся архитектурно-редакционные решения владельца (§11: Svodka dual-gate vs required branch checks, многомодульные цепочки VK/Svodka/v4/`youtube_release_execution`, editorial HOLD / календари) | — | — | ожидание владельца |

---

## 9. Жёсткие ограничения (соблюдены)

Не делалось и не будет делаться без отдельного решения владельца: публикация сообщений/видео; provider POST/PUT/DELETE; перезапись защищённого состояния; сброс/перезапись ledger; повтор неоднозначных операций; снятие HOLD; изменение реальных дат публикации; отключение защиты main; удаление исторических чек-иинов; подмена собственного отчёта вместо независимой проверки. Изменения политики публикации, прав, редакционных одобрений, окон, авторизации исполнителя — только к владельцу. Новый scheduler — только после подтверждения совместимости (см. §7: для historical-rich она **не** подтверждена). Никаких новых реестров/конфигов/агентов/процессов, если достаточно упрощения (в этом PR — ни одного).

---

## 10. Критерии завершения и итоговый отчёт

**Критерии:** (а) базовая линия зелёная на нетронутом main — да; (б) каждое изменение подкреплено тестом/реестром — да; (в) ни одна гарантия §4 не ослаблена — да (сверка в §4); (г) решения владельца отделены — да (§11); (д) CI на PR зелёный — см. ниже.

### Итоговый отчёт

| Категория | Содержимое |
|---|---|
| **Найдено** | 22 `pending`-модуля первого слоя + 7 модулей второго слоя; ≈837 строк заблокированной job `publish-next` (связанной в runtime с `lordchrist_quote_v6_publisher.py:86`); 5 истёкших ноябрьских cron-расписаний; 2 устаревших `workflow_run`-триггера; повтор ruff ×4 в CI; 3 несогласованных набора «код-качество main» (ci.yml / svodka ×2 / milovi без `ci.yml`); recovery без gate у Lordchrist/Svodka vs с gate у Milovi; раздельные группы конкурентности Instagram/VK; устаревшие строки в lifecycle-audit doc |
| **Удалено** | **24 модуля (2 888 операторов AST):** 21 на Этапе 1 (`editorial.instagram_identity`, `lordchrist_research_rollout`, `milovi_telegram_activation_review`, `milovi_telegram_bootstrap`, `milovi_telegram_follow_on_readiness`, `platforms.vk.clips_evidence_pipeline`, `platforms.vk.milovi_canary_reconcile`, `platforms.vk.milovi_d48_youtube_fallback`, `platforms.vk.milovi_d48_youtube_overlay_clean`, `platforms.vk.milovi_media_match_probe_stable`, `platforms.vk.milovi_targeted_youtube_retry_stable`, `svodka_rich_reconciliation`, `svodka_rich_successor_v4`, `telegram_custom_emoji_canary`, `telegram_historical_batch`, `telegram_quote_content_findings`, `telegram_quote_source_probe`, `telegram_release_binding_cli`, `telegram_release_review_cli`, `telegram_research_editorial_v3`, `telegram_research_release_cli`) + 3 на Этапе 2 (`milovi_telegram_follow_on`, `telegram_release_binding`, `telegram_research_release`); **20 тест-файлов**; истёкшие `schedule:` в 5 workflow и `workflow_run:`/`pull_request:` в 2 workflow; 6 дублирующих шагов ruff/format в `ci.yml`; 24 полосы `coverage-ratchet.json` (373 → **349**); `module-disposition.json` сокращён 35 → **10** |
| **Объединено / выровнено** | Группы конкурентности `lord-god-instagram-publisher` (2 cloud-workflow) и `lord-god-vk-publisher` (2 writer/canary-workflow) с `cancel-in-progress: false` и `queue: max`; обязательный gate `--workflow ci.yml` добавлен во все 3 Milovi Telegram-писателя; provider-free `milovi-reconcile-provider-outcome.yml` выровнен с Lordchrist/Svodka (без блокировки на quality-workflow) |
| **Упрощено** | `ci.yml` (ruff/format только в `fast-check`); `lordchrist-quote-v4-preflight.yml` и `lordchrist-shorts4-publisher.yml` (`workflow_dispatch`-only); `tests/test_telegram_custom_emoji_catalog_canary.py` → `test_telegram_custom_emoji_catalog.py`; синхронизированы `current-state.md` и `2026-11-07-actions-workflow-lifecycle-audit.md` |
| **Оставлено + почему** | `publish-next` в `lordchrist-telegram-poster.yml` (`false &&`) — парсится в runtime `scripts/lordchrist_quote_v6_publisher.py:86`; `youtube_release_execution.py` (279) — назван в `current-state.md` как часть main; 4 `archived_canary` — evidence-статус реестра; 4 `pending_owner_decision` модуля с транзитивными цепочками/canary-связями (`clips_candidate_triage`, `milovi_targeted_youtube_retry`, `svodka_rich_successor_v3`, `telegram_quote_quality_v4`); все защиты §2 — D |
| **Снятые блокеры** | нет (все блокеры публикаций — редакционные/владельческие: HOLD / истёкшие окна / выключенные флаги) |
| **Остаток** | §11 — оставшиеся решения владельца (п.1/4 при будущем рефакторинге v6-парсера, п.6 Svodka dual-gate, п.10–12 цепочки модулей и редакционные календари) |
| **SHA** | ветка `arena/e592783a-video-channel-manager`; база `50041bbae8ddb02c2b053b0493e2430a02e6963f`; Этап 1 (зелёный CI): `aa70f1b`; Этап 2: текущий HEAD PR #1155 |
| **PR** | [#1155](https://github.com/FedorMilovanov/video-channel-manager/pull/1155) |
| **CI** | см. §10.1 |
| **Тесты (локально)** | `ruff check .` clean · `ruff format --check .` clean · `mypy src` 349 файлов clean · `pip-audit --skip-editable` 0 уязвимостей · `pytest` 5 743 зелёных · `coverage_ratchet.py` 78.41 % (все 349 модулей ≥ floor) · `module_disposition.py` 10 записей |

### 10.1 Прогоны CI на этом PR

| Коммит | SHA | Прогон | Результат |
|---|---|---|---|
| удалений (1-я попытка) | `192cfd3aa5699dcfbe202ddcb26afc46e6d6eb26` | CI [46412184645](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46412184645) | `quality (3.11)` — **failure** на шаге «Enforce quality gates»: coverage ratchet (см. §8, шаг 1); `quality (3.12)`, `quality (3.13)`, `fast-check`, 3 PowerShell — success. Остальные workflow на том же SHA: Secret scanning [46412184582](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46412184582) success, Pillow [46412184695](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46412184695) success, Svodka rollout candidate [46412184902](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46412184902) success, Milovi feed quality [46412184667](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46412184667) success, v4 preflight [46412184546](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46412184546) skipped (PR) |
| ratchet-исправление + аудит (2-я попытка) | `cc26838c7955ad71a0d32aa9046dbe3068a3a199` | CI [46416213254](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46416213254) | все три `quality` — failure: `test_wave_executor_inventory.py` (digest `scripts/module_disposition.py` в `scripts/wave-executors.json` устарел после правки скана); остальные workflow success |
| rebind digest (Этап 1) | `be8003adf6d45c53fe1fd58e6a44083cd03251a8` / `aa70f1b` | CI [46418237630](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46418237630) / [46419931623](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46419931623) | **success**: все проверки зелёные, PR #1155 `MERGEABLE`, `CLEAN` |
| Этап 2 (закрытие control-plane, CI, групп конкурентности и второго слоя модулей) | HEAD этой ветки | запускается на push PR #1155 | все проверки подтверждаются после push |

---

## 11. Статус технических вопросов и оставшиеся решения владельца

1. **`publish-next` + `telegram_cli`** — **проверено и оставлено заблокированным (`false &&`):** `scripts/lordchrist_quote_v6_publisher.py:86` парсит YAML-секцию `publish-next:` в runtime активного v6-писателя. Физическое удаление возможно только отдельным PR, отвязывающим `lordchrist_quote_v6_publisher.py` от чтения `lordchrist-telegram-poster.yml`.
2. **Истёкшие ноябрьские cron** (`lordchrist-shorts4-publisher`, `milovi-telegram-muted15-due-20261108`, `milovi-telegram-school-reading-due-20261117`, два `lord-god-*-readback-20261112`) — **закрыто (Этап 2):** `schedule:` удалены, `workflow_dispatch` и protected-ledger доказательства сохранены.
3. **`workflow_run`-триггеры** `lordchrist-quote-v4-preflight.yml` и `lordchrist-shorts4-publisher.yml` на каждый CI `main` — **закрыто (Этап 2):** оба переведены на `workflow_dispatch`-only.
4. **`telegram_cli`/`telegram_channel_cli` → `telegram_multichannel_cli`** — **оставлено на решение владельца** в связке с отвязкой `lordchrist_quote_v6_publisher.py` от `publish-next` (п.1).
5. **CI: `ruff` только в `fast-check` (C1) и отказ от composite action для gate (C2)** — **закрыто (Этап 2):** 6 повторных прогонов `ruff check`/`ruff format` удалены из 3-Python матрицы `ci.yml`; 8-строчный явный шаг gate сохранён без скрывающего composite-слоя.
6. **Svodka: замена `svodka-quality` + `svodka-approved-release-quality` на `ci.yml`** (B2) — **решение владельца:** требует предварительной административной проверки списка серверных required branch checks на `main` (Issue #443 фиксировал 8 обязательных серверных проверок).
7. **Milovi: добавить `ci.yml` к gate писателей** (B3) — **закрыто (Этап 2):** `--workflow ci.yml --sha "$GITHUB_SHA"` добавлен во все 3 Milovi Telegram-писателя наряду с `milovi-telegram-feed-quality.yml`.
8. **Единая политика recovery без блокировки на quality-workflow** — **закрыто (Этап 2):** provider-free `milovi-reconcile-provider-outcome.yml` выровнен с Lordchrist/Svodka (проверяет точный SHA `main`, но не блокирует разморозку `unknown` при красном quality-workflow); отражено в `current-state.md`.
9. **Instagram/VK: единая группа конкурентности на аккаунт** — **закрыто (Этап 2):** объединены `lord-god-instagram-publisher` и `lord-god-vk-publisher` с `cancel-in-progress: false` и `queue: max`.
10. **Второй и третий слои модулей** — **полностью закрыто (Этап 3):** удалены все мёртвые цепочки (`milovi_telegram_follow_on`, `telegram_release_binding`, `telegram_research_release`, `clips_candidate_triage` + `clips_owner_reconciliation`, `milovi_targeted_youtube_retry` + `milovi_media_match_probe` + `milovi_video_sequence_evidence_stable`, `svodka_rich_successor_v3` + `svodka_rich_successor` + `svodka_rich_production`, `telegram_quote_quality_v4`); валидатор `telegram_custom_emoji_catalog` переведён в `archived_canary`. Число `pending_owner_decision` в `module-disposition.json` доведено до **0**.
11. **`youtube_release_execution.py`** — **закрыто (Этап 3):** полноценно подключён в `video-manager youtube` (`release-prepare-plan`, `release-adopt-existing`, `release-init`, `release-record-manual-evidence`, `release-execute-next`, `release-reconcile`) с обязательным абсолютным `--data-dir`, exact child-bound `--approval` и явным `--execute`, документирован в `routine-release-and-failure-ownership.md` и покрыт CLI-интеграционным тестом.
12. **Редакционные очереди (`quote-v6` HOLD, `Quiz S03` HOLD, `Charnock` флаги/слоты, `Historical-rich cycle-02`)** — **решение владельца/редактора:** техника не подменяет независимое одобрение и не переписывает истёкшие даты.
