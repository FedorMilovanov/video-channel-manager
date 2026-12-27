# QUIZ @lordchrist — реестр режима 2026-12-22 (накопительный)

**Директива владельца (Max VCM, 2026-12-22):** рождественский интенсив — **один QUIZ ежедневно в 15:00 МСК включительно до 7 января 2027 г.**, на уже подготовленных и проверенных вопросах, без потери редакционного качества; **после 7 января — один раз в 2–3 дня** по запасу готового материала, праздникам и редакционной готовности; **без искусственного растягивания готовой очереди**. Файл — постоянный накопительный реестр этого режима: календари, контрольные суммы, CI, состояние очереди, шаги продолжения и открытые блокеры. Обновляется при каждом фактическом изменении; провайдер-мутации этот документ не авторизует.

> **Состояние документа:** интеграция и активация выполнены и зафиксированы ниже (docs-sync 2026-12-22); разделы §3/§5 заполнены фактическими SHA/run id.

## 1. Итоговые календари (15:00 MSK, окно отправки `[15:00, 21:00)` / `12:00–18:00 UTC`)

| Блок | Даты | Штук | Шаг | Статус |
|---|---|---|---|---|
| **S05 v1 (sealed)** | `2026-12-22 … 2027-01-09`, 48 ч | 10 | 2 д | запечатан; слот 1 опубликован, остальные перейдут в v2 |
| **S05 v2 (active)** | `2026-12-22` (опубликован) + `2026-12-23 … 2026-12-31` ежедневно | 10 | 1 д | **интегрировано и активировано** (PR #1399, run `51105104518`) |
| **S06** | `2027-01-01 … 2027-01-07` ежедневно + `01-09, 01-11, 01-13` (2 д) | 10 | 1–2 д смешанно | спека перекалендирована в отдельном review-PR; **HOLD до независимого `APPROVED`-review** (candidate `sha256:bcf9a0f6…`) |
| **S07** | `2027-01-15 … 2027-02-02` через 2 дня | 10 | 2 д | спека перекалендирована в том же review-PR; **HOLD до того же review** (candidate `sha256:c7054345…`) |
| **3 × S04 recovery** | `2027-02-04 / 02-06 / 02-08` | 3 | 2 д | перекалендированы этим PR; HOLD до review/упаковки |

Сплошной ежедневный ряд `2026-12-22 … 2027-01-07` (17 слотов): S05 — `12-22…12-31` (10), S06 — `01-01…01-07` (7). После `01-07` все интервалы 2–3 дня вплоть до последнего recovery `02-08`. Ритм даётся официальным шагом серии (серии ≥05 теперь принимают шаг 1–3 дня в любом сочетании; серий 01–04 заморожены на 48 ч), не «дотягиванием» холостых дней.

Координаты с другими линиями: Charnock V4 — `12:05–13:59 MSK` (вт/пт), цитаты — `10:00 / 20:00 MSK` (+ `midday 15:00–16:00` только у **неактивных** кандидатов v9/v10). Все quiz-слоты в `15:00` не пересекаются с активными линиями. ⚠ **Предупреждение для будущей активации quote-v9:** её кандидатский слот `A25 midday 2026-12-25 15:00` теперь совпадает с окном quiz-слота `2026-12-25` — перед активацией v9 слот надо сдвинуть (сами файлы кандидатов не правились, они инертны; тесты плана цитат сверяются с v1-runtime и остаются зелёными).

## 2. Контрольные суммы (SHA-256)

| Артефакт | Значение |
|---|---|
| S05 v1 спека (файл, sealed) | `sha256:5e9b517c6f1ae934ebeeed5c3061aa664c33afa8bd7410c963f5cf73837c229a` |
| S05 v1 runtime (файл, sealed) | `sha256:4cd98562cdafc863a0df4dadf2ecac0d59f7d8a4374ca3f661390cabdb75dcf0` |
| S05 v1 release digest (ledger до активации) | `sha256:106a5e3d50e31edb811e51528ceef126c7cde46daa09c94280f06dc4886b3bcb` |
| **S05 v2 release digest (active)** | **`sha256:c0b22bfb2bd1fd12fb980874a30acc2fa20ddd0b4f64a01ce585b20a3a640638`** |
| S05 v2 candidate digest | `sha256:49747bf63e52d709703e23a8254693fb2a05eb0f6a018a7d41596dd7c057b60e` |
| S05 v2 signoff `owner_series_authorization` / пины | `OWNER_SERIES05_V2_AUTHORIZATION` / `OWNER_SERIES05_V2_APPROVED_ITEMS` в `src/video_channel_manager/lordchrist_quiz.py` (10 пар id+source_sha256) |
| Hold-пин v2 | `AUTHORIZED_FUTURE_V2_DIGESTS["lordchrist-quiz-series-05"] = sha256:c0b22bfb…` |
| Защищённый ledger snapshot (state `52dac09`, до активации) | `sha256:b7655f1822d230487599ae25ef03ac3abfc8d2f6b921571f7ad333c5faa239cc` |
| Recovery candidate digests | melchizedek `sha256:1a910b2a…`, one-sacrifice `sha256:e23f0816…`, adam-christ `sha256:4db7deba…` (в handoff JSON) |

Валидности: `validate-series S05 --release-version 1|2 --require-execution-authorized` — зелёные; `require_future_series_editorial_signoff` v1+v2 — зелёные; полный прогон provider-free активации на реальных байтах ledger (см. §4) — зелёный.

## 3. Состав изменений этого этапа (интегрировано: [PR #1399](https://github.com/FedorMilovanov/video-channel-manager/pull/1399), squash `d74d54083ba9ec1e16869acaa644632095dfa7dc`, 2026-12-22)

- **Контент:** новый `lordchrist-quiz-series-05-v2.json` (перекалендирование + карточка 5 V2), `lordchrist-quiz-series-05-v2-runtime.json`, `lordchrist-quiz-series-05-v2-editorial-signoff.json`; `active-series.json` → v2 digest; recovery-спеки `2027-02-04/06/08` + handoff (`proposed_scheduled_at`, `candidate_digest`, checklist).
- **Код (минимальные снятия системных лимитов):**
  1. шаг серии ≥05: `1–3` дня в любом сочетании (было «единообразно 1 или 2») — лимит, запрещавший режимные интервалы;
  2. `preview/activate_future_series_v2_cutover`: нетронутые **pending**-слоты можно переставлять (новая дата строго в будущем на момент активации); терминальные слоты и их даты — неприкосновенны (был запрет любого изменения даты);
  3. `build-series-runtime --release-version 2` (раньше v2-runtime физически не собирался штатным CLI);
  4. `telegram_editorial_hold`: v2-наследники принимаются только по точному digest-пину `AUTHORIZED_FUTURE_V2_DIGESTS` (до этого **любой** v2 падал в HOLD — штатный `activate-future-v2`/рассылка были блокированы);
  5. owner-пины v1/v2 разделены: запечатанные `OWNER_SERIES05_APPROVED_ITEMS` не тронуты, v2 получил отдельные пины и отдельный текст авторизации.
- **Тесты:** новый `tests/test_lordchrist_quiz_regime_calendar_20261222.py` (заморозка v1-байтов, даты v2, пины/hold/activation, цутовка с сохранением `message_id 1666`, freshness следующего слота, recovery); обновлены cadence-контракт, card5-cutover (перестановка pending разрешена, терминальная — нет), активационные ожидания, штатный `test_queue_lifecycle` (26 очередей), time-flake в `test_lordchrist_workflow_runtime_recovery` (штуб свежести вместо зависимости от wall-clock).
- **Review-PR (следующий шаг):** перекалендирование спек `S06`/`S07` (контент не меняется, только `scheduled_at`) + обновлённые таблицы/чеклисты их editorial-review, цепочные тесты и контракт `check-sequential-continuation` (теперь читает активный v2-спек S05) — этот PR запрашивает независимый `APPROVED`-review у владельца через #1009.
- **Документы:** `SERIES_05_EDITORIAL_REVIEW_20261220.md` §6; `QUIZ_STOCK_EDITORIAL_AUDIT_20261222.md` (33 карточки, 0 дефектов); этот реестр; `queue-lifecycle-registry-v1.json` (+4 очереди, `as_of 2026-12-22`); абзац режима в `lordchrist-future-quiz-execution.md`.

## 4. Проверка цепочки (provider-free, до интеграции)

1. **Свежесть:** на реальных байтах ledger `b7655f18…` прогон `activate-future-v2-cutover` с confirm  
   `ACTIVATE-QUIZ-V2:@lordchrist:lordchrist-quiz-series-05:sha256:49747bf63e52d709703e23a8254693fb2a05eb0f6a018a7d41596dd7c057b60e:sha256:b7655f1822d230487599ae25ef03ac3abfc8d2f6b921571f7ad333c5faa239cc`  
   → exit 0; мигрированный ledger: `release_id=-v2`, слот 1 `published/verified message_id=1666` байт-в-байт, 9 pending с v2 payload sha (карточка 5 → `sha256:72450320…` = из proposal).
2. **Следующий слот:** `next_publication_freshness` на мигрированном ledger: `2026-12-23T11:59Z` → `publication_not_due`; `2026-12-23T12:05Z` → eligible `lordchrist-quiz-s05-origen-chrysostom-star`, deadline `2026-12-23T18:00Z`.
3. **Реестр/дайджесты:** `select-future-runtime` после миграции → `…-v2-runtime.json`; `active-series.release_digest == v2.digest == hold-пин`.
4. **Тесты:** 3150 `test_telegram_*`+`test_lordchrist_*` зелёные локально; ruff/mypy чистые; полный matrix даёт CI на точном head PR.
5. **Публичный слот 1:** https://t.me/lordchrist/1666 — открыт, текст/варианты совпадают со спекой (виджет: 19 answered / 67 views на момент проверки 2026-12-22).

## 5. Интеграция и активация (факты, 2026-12-22)

- **PR:** [#1399](https://github.com/FedorMilovanov/video-channel-manager/pull/1399) (`arena/c41f9482-video-channel-manager` → `main`), 13/13 checks green на точном head `44b05ff8…`.
- **Merge (squash) в `main`:** `d74d54083ba9ec1e16869acaa644632095dfa7dc` (16:00:53 UTC); push-matrix `main CI` run [`51103400232`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51103400232) — **success** на `d74d5408` (full pytest + coverage ratchet + Pester, требование `telegram_github_quality_gate` для state-путей).
- **Диспетч `activate-future-v2`:** run [`51105104518`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51105104518) (workflow_dispatch, 16:08:17 UTC), `exact-control-plane=success`; шаг «Activate separately authorized future v2 successor without provider access» — success; Telegram-секрет в шаге не использовался.
- **Состояние после активации:** `state/lordchrist-telegram` head **`01f4f3e`** («Activate exact lordchrist-quiz-series-05 v2 successor [skip ci]», 16:08:42 UTC); ledger `release_id=lordchrist-quiz-series-05-v2`, `release_digest sha256:c0b22bfb…` == `active-series.json`; слот 1 — `published/verified`, `message_id 1666`, `https://t.me/lordchrist/1666` (байты префикса не менялись); 9 × `pending/impossible` с v2 payload digests; sha256 файла ledger после миграции `sha256:9a01b261396c08593eb1c963b3d744c05f70da3b61b36ae98dca5ec912ecb87e`.
- **Пост-проверки:** `select-future-runtime` → `lordchrist-quiz-series-05-v2-runtime.json`; `next_publication_freshness`: `now` → `publication_not_due`; `2026-12-23T12:05Z` → eligible `lordchrist-quiz-s05-origen-chrysostom-star`, deadline `2026-12-23T18:00Z`; live read-only `lordchrist_cloud_dispatch.py` dry-run (`main@d74d5408`) → quiz lane `action=noop, reason=publication_not_due, publication_id=lordchrist-quiz-s05-origen-chrysostom-star` (quote/charnock noop). Следующая отправка — только штатным `schedule` в окне `2026-12-23 12:00–18:00 UTC`.
- **Ожидаемые run-и:** первый полный ежедневный цикл под v2 — тик `schedule` 23.12 (окно 15:00–21:00 MSK); свидетельство публикации — ledger `published/verified` + receipt в `quiz-series-dispatches/` + ссылка на сообщение (фиксируется здесь после отправки, см. §6.1).
- **Инцидент 2026-12-23 (слот 2 не отправлен; дефект диспетчер-ланы):** все четыре запланированных прогона в окне слота 2 — `51330367912` (12:19 UTC), `51354344312` (14:20), `51374567046` (15:55), `51391314967` (17:13) — завершились `exact-control-plane=failure` на шаге «Dispatch exact future quiz through the existing writer» (2–6 с, **до** записи intent: в state нет commit-ей dispatch/outcome, ledger нетронут, `.runtime/…outcome.json` отсутствует). Причина воспроизведена локально на точных байтах слитого `main` `5e560ee9` + реального `state/lordchrist-telegram@4764229c`: `dispatch_state_paths` принимал только `…-v1` release_id, активированный v2 даёт `lordchrist-quiz-series-05-v2` → `ValueError: dispatch has no reviewed canonical protected state lane` (шаг receiver'а после target-preflight, `telegram_dispatch_claim.py`). Дедлайн слота `2026-12-23T18:00Z` истёк — **слот 2 не отправлен и переигрываться не будет**; штатный `schedule` уходил в `noop-scheduled` на воротах (writer запускался, gate не находил свежего слота) — до вливания PR #1402 это оставляло слот 2 pending навсегда и блокировало все последующие; PR #1402 добавляет автоматический `skip-stale` для `schedule` (§8). Исправление — в этом же PR: лана `-v1` → `-v[12]` + явный ручной recovery-оптин `recover_stale_predecessors` (ворота → receiver → preflight; skip переживает только успешный exact-intent commit); merge-SHA и датированный recovery-диспатч фиксируются в #1009.

## 6. Операционные шаги продолжения (датированы, выполняет исполнитель QUIZ)

1. **Слот 2 — `2026-12-23 15:00 MSK` — ПРОПУЩЕН (инцидент, §5):** окно истекло `2026-12-23T18:00Z` из-за дефекта ланы; поздняя отправка запрещена — **НЕ переигрывать слот 2**. Disposition: слот 2 остаётся в спеке неотправленным и снимается только явным ручным recovery-диспатчем (шаг 1a) вместе с первым свежим слотом; разбор фиксируется через `future_series_recovery` (`review_missed_slot`) в #1009.
   **1a. Recovery просроченных предшественников (выполняется исполнителем QUIZ В ОКНЕ свежего слота, `12:00–18:00 UTC`, после merge PR с fix ланы; первый кандидат — слот 3 `2026-12-24`):** `workflow_dispatch` → `operation=publish-exact-slot`, `series_id=lordchrist-quiz-series-05`, `publication_id=<свежий слот>` (напр. `lordchrist-quiz-s05-hosea11-exodus-typology`), `release_digest=sha256:c0b22bfb2bd1fd12fb980874a30acc2fa20ddd0b4f64a01ce585b20a3a640638` (= `active-series.json`), `source_main_sha=<текущий head merged main>`, `confirm=PUBLISH-SLOT:@lordchrist:lordchrist-quiz-series-05:<свежий слот>`, `recover_stale_predecessors=true`. Ворота отклоняют флаг вне ручного `publish-exact-slot` (schedule получить его не может); receiver снимает **только** слоты с истёкшим freshness-deadline (`skipped/impossible`, без какой-либо отправки) и отправляет ровно запрошенный свежий слот; skip переживает только вместе с успешно подготовленным exact-intent. Если пропущено несколько слотов подряд — один recovery-диспатч в окне очередного свежего слота снимает все истёкшие сразу. Пропуск каждого слота остаётся видимым оператору (`review_missed_slot`) — автоматика расписания recovery-флаг не получает.
2. **`2026-12-31` после verified-отправки слота 10 (до `2027-01-01 15:00 MSK`):** один PR меняет `active-series.json` → `lordchrist-quiz-series-06` (digest будущего v1-runtime S06), затем однократный `register-future` (series_id/release_digest/source_main_sha/confirm `REGISTER:@lordchrist:lordchrist-quiz-series-06:<digest>`); предшественник S05 к этому моменту терминален (10/10 published) — требование `check_future_quiz_history`. Без этого шага 1–7 января останутся без QUIZ.
3. **`2027-01-13` после verified-отправки последнего S06 (до `2027-01-15 15:00 MSK`):** тот же паттерн для S07.
4. **После `2027-02-02` (конец S07):** упаковка/review 3 recovery и `register-future` до `2027-02-04 15:00 MSK` — условия в handoff JSON.

## 7. Открытые блокеры и внешние условия (не скрыты, не обойдены)

| # | Условие | Владелец | Статус |
|---|---|---|---|
| 1 | Независимый человеческий `APPROVED` PR-review S06/S07 спек (перекалендированы в открытом review-PR из `arena/c41f9482-video-channel-manager`; тот же PR несёт производственный fix ланы v2 + manual-recovery, инцидент §5) + явное снятие `HOLD` + signoff/runtime | `FedorMilovanov` | **не выполнено** — без review слот `2027-01-01` не заработает; PR открыт, merge/статус фиксируется в #1009 |
| 2 | Review + снятие HOLD + упаковка (series-08 vs standalone) для 3 recovery | `FedorMilovanov` | не выполнено (HOLD сохранён) |
| 3 | Шаги continuation §6.2–§6.4 (active-series + register-future) | исполнитель QUIZ | назначены датами |
| 4 | Предупреждение по quote-v9 `A25 15:00 25.12` (§1) | владелец цитат | до активации v9 |
| 5 | Карточка 5 V2 применена в рамках директивы «подготовленные и проверенные вопросы» + `SERIES_05_CARD5_V2_PROPOSAL_20261221.json`; отдельного персонального «одобрения формулировки» в issue не было — если владелец не согласен, замена идёт отдельным v2-наследником до `2026-12-26` (слот карточки 5) | `FedorMilovanov` | применено, помечено |

Защиты не тронуты: published-квитанции и история, no-replay/writer-lock/claim, target binding, `daily_verified_limit=1`, свежесть-окно, отсутствие повторных publish-джоб (следующая отправка — только штатным `schedule`/`publish-exact-slot` в окне слота).

## 8. Инцидент 2026-12-23 (слот 2): статус исправлений и автоматический skip-stale

> §5 (инцидент-вход) и §6.1a (ручной recovery-процедур) описывают первопричина и ручной путь из PR #1401. Этот раздел фиксирует, что закрыто автоматически и чем дополняется ручной путь.

**Что уже в `main` (PR #1401, `73492c6c`):**
- первопричина — `dispatch_state_paths` принимал только `-v1` — исправлена на `-v[12]` (обе reviewed-версии резолвятся в канонический ledger серии; `-v3`/чужие id отклоняются);
- явный ручной recovery-оптин `recover_stale_predecessors` для `publish-exact-slot` (ворота → receiver → preflight; skip переживает только вместе с успешным exact-intent commit) — процедура в §6.1a;
- инцидент-вход в §5 (run ids `51330367912` / `51354344312` / `51374567046` / `51391314967`, ноль отправок, ledger нетронут).

**Что добавляет это изменение (PR #1402): автоматический `skip-stale` для `schedule`.**

Второй системный дефект: после `2026-12-23 18:00 UTC` strict-next слот 2 имеет причину `publication_too_stale`, а штатный `schedule`-путь будущих серий не умел пропускать просроченные pending-слоты (шаг `skip-expired` подключён только к S04-пути `publish`) — gate уходил в `noop-scheduled`, слот оставался бы pending навсегда и заблокировал strict-next всех последующих слотов: ежедневный режим вставал бы после первого пропущенного окна и требовал бы ручного recovery-диспатча **за каждый** следующий слот.

Операция `skip-stale` (та же файловая и логическая поверхность, что и остальные state-операции):
- gate при `publication_too_stale` вместо `noop-scheduled` маршрутизирует в provider-free writer-путь под lock `lordchrist-telegram-publisher` с CI-proof на state-мутацию; ветка сверяет `FUTURE_RELEASE_DIGEST` с digest фактически выбранного runtime (`select-future-runtime`) и гонит `validate-series --require-execution-authorized` (`--release-version 1|2`);
- шаг `skip-expired` (freshness-based, `MAX_PUBLICATION_LAG_MINUTES=360`) помечает просроченный strict-next как `skipped/impossible` с `last_error` «publication freshness deadline expired at … before dispatch» — ровно тем сообщением, которое observer классифицирует как `expired_before_dispatch` / `review_missed_slot`; затем коммит + non-forced push + witness;
- ручной запуск: `operation=skip-stale`, `confirm=SKIP-STALE:@lordchrist:<series_id>` (в опции enum и описание `confirm`); провайдер-мутации нет ни в одном пути (только файл ledger); флаг `recover_stale_predecessors` в `schedule` по-прежнему невозможен (§6.1a сохраняется как ручной инструмент — оба пути идемпотентны и совместимы: если skip-stale уже снял слот, ручной recovery просто не находит просроченных предшественников и публикует свежий слот как обычный exact-slot).

**Слот 2 — `lordchrist-quiz-s05-origen-chrysostom-star` (2026-12-23 15:00 MSK):** окно закрылось `2026-12-23T18:00Z` до интеграции; переигрывать нельзя (§6.1). После вливания PR #1402 ближайший `schedule` (03:17 UTC 24.12) либо ручной `skip-stale` переведёт слот в `skipped` (содержимое сохранено в `-v2.json`, `publication_id` не меняется), очередь разблокируется; судьба карточки — `review_missed_slot` у владельца (§6.1/§6.1a). Автоповтора и переноса даты не будет.

**Ожидаемое поведение после интеграции (проверяется фактическими ранами):**
- первый `schedule` после слияния: `skip-stale` → state-коммит «Skip expired lordchrist future quiz slot for run …» (ledger: слот 2 `skipped/impossible`);
- следующее окно `12:00–18:00 UTC` 24.12: публикация слота 3 (`lordchrist-quiz-s05-hosea11-exodus-typology`, 15:00 MSK) **штатным** `publish-future` — без ручного вмешательства (lane `-v[12]` уже в `main`);
- далее ежедневно слоты 4–10 (25–31.12) и интенсив Series 06 01–07.01 по §1/§6.

**Факты интеграции и первого исполнения (2026-12-23, зафиксировано сразу после):**

- **MAIN HEAD:** `66f2d286bb7972cbc3ab9edae3abcb266d0df096` — merge PR [#1402](https://github.com/FedorMilovanov/video-channel-manager/pull/1402) (2026-12-23T19:30:15Z), поверх PR [#1401](https://github.com/FedorMilovanov/video-channel-manager/pull/1401) `73492c6c4d2e` (19:02:08Z). Изменения #1402 относительно `73492c6c`: `.github/workflows/lordchrist-quiz-series-04-poster.yml` (операция `skip-stale`), `docs/operations/lordchrist-quiz-regime-2026-12-22.md` (§5/§8), `tests/test_lordchrist_workflow_runtime_recovery.py` (stale-routing + контракт операции), `tests/test_telegram_dispatch_claim.py` (reject-пин `-v3`); Python-код ланы — без изменений (фикс `-v[12]` уже в `main` от #1401).
- **CI:** head-CI PR #1402 — run [`51418052486`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51418052486) success (полный matrix); push-matrix `main CI` на `66f2d286` — run [`51419415975`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51419415975) success (pytest + coverage ratchet 361/361 модулей, total 90.75%, Pester).
- **Первый фактический `skip-stale`:** workflow_dispatch run [`51420914920`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51420914920) (19:37:46Z, `exact-control-plane=success`) → state-коммит **`0f56043`** «Skip expired lordchrist future quiz slot for run 51420914920/1» на `state/lordchrist-telegram`. Ledger S05 v2: слот 1 `published/verified` (message 1666) не тронут; слот 2 `skipped/impossible`, `last_error="publication freshness deadline expired at 2026-12-23T18:00:00+00:00 before dispatch"` (слоты 3–10 — `pending/impossible`). Идемпотентность доказана на живых повторах: ещё три dispatch'а той же операции ([`51420930289`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51420930289), [`51420945335`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51420945335), [`51420961236`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51420961236)) — все success без второй мутации; отложенный `schedule`-тик [`51420801889`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51420801889) — success (очередь лока, «No expired … to skip»).
- **Свежесть на реальных байтах ledger после skip:** `now` → `publication_not_due`, strict-next = слот 3 `lordchrist-quiz-s05-hosea11-exodus-typology`, admission подавлен (writer не нужен); `2026-12-24 12:00–18:00 UTC` → `publication_fresh`/eligible; дедлайн `2026-12-24T18:00Z`; после `18:01Z` → `publication_too_stale` (и снова штатный `skip-stale`, а не клин).
- **Полный pre-commit receiver-прогон на точном `main` (`66f2d286`)** для слота 3 (main-identity вживую; stand-in'ы — только target-proof, часы окна и стоп-сентинел перед коммитом): `REACHED COMMIT` — preflight/история/`dispatch_state_paths` v2/ledger/свежесть/prepare/intent-binding проходят; ноль провайдерских вызовов, ноль записей в состояние.
- **Следующая публикация (штатный выпуск):** слот 3 `lordchrist-quiz-s05-hosea11-exodus-typology`, `2026-12-24 15:00 MSK` (окно `12:00–18:00 UTC`), только штатным `schedule` → `publish-future` (run тика `17/43/23/11 5–10 * * *` с лаг-поглощением). Свидетельство — ledger `published/verified` + receipt `quiz-series-dispatches/<run>-1/` + ссылка `https://t.me/lordchrist/<message_id>` — фиксируется здесь после фактической отправки.
- **Состояние очереди:** S05 v2 — 1 published (#1666) / 1 skipped (слот 2, `review_missed_slot` у владельца: карточка `origen-chrysostom-star` сохранена в `-v2.json`, автоповтора не будет) / 8 pending (24–31.12 ежедневно); S06 — спека `2027-01-01…01-07` daily + `01-09/11/13` (HOLD, candidate `sha256:bcf9a0f6…`); S07 — `2027-01-15…02-02` через 2 дня (HOLD, candidate `sha256:c7054345…`); 3 × S04 recovery — `2027-02-04/06/08` (HOLD). Контрольные суммы v2 не менялись: release digest `sha256:c0b22bfb…` = `active-series.json` = hold-пин.
- **Открытые блокеры (§7):** независимый `APPROVED`-review S06/S07 + снятие HOLD + signoff/runtime (иначе слот `2027-01-01` не выйдет); review/упаковка recovery; решение владельца по карточке слота 2; quote-v9 `A25 15:00 25.12`; continuation-шаги §6.2–§6.4.

## 9. Автоматическая активация преемника (2026-12-27, директива владельца)

Ручные датированные шаги §6 пп. 2–3 (flip `active-series.json` PR'ом + `register-future`) заменены штатной автоматикой той же ланы; ручные операции остаются fallback и идемпотентны:

- resolver `resolve_activation_path` в `lordchrist_quiz_preflight`: main-указатель авторитетен, пока его серия не терминальна в protected state; после терминала — writer-подготовленный successor-указатель из protected state (digest по-прежнему пересчитывается против main-бандла в `_checked_active_release`; tracked-источник проверяется в том checkout, который хранит указатель). Используется scheduled-admission, gate-роутингом и receiver'ом; cloud-mirror повторяет тот же probe (main → state).
- детектор `future_series_preparation`: терминальный предшественник + авторизованный successor с полностью будущим первым слотом + пройденный `check_future_quiz_history` + отсутствие ledger преемника → `prepare`; терминальный предшественник без возможности подготовки → `blocked` (громкий `::warning::` в admission/prep-шаге, не тихий стоп); иначе `None`.
- scheduled `exact-control-plane` (тот же lock `lordchrist-telegram-publisher`, exact green main): prep-шаг пишет каноничный указатель successor'а в protected state (коммит только этого пути + push + witness), затем запускает существующий register CLI (`REGISTER:@lordchrist:<series>:<digest>`, первый ledger, HOLD не снимается). Публикация — следующим штатным `publish-future` (spec/runtime/signoff преемника уже на main после §6 п.1). Защищённый `main` workflow-токеном не пушится (required checks), state-ветка — санкционированная цель записи writer'а, как и все ledger-коммиты.
- итоговый цикл S05→S06 (окно 2026-12-31), S06→S07 (2027-01-13) и далее не требует ручных действий исполнителя; ручной `register-future`/`activate-future-v2` после ручного flip на main работает без изменений (resolver тогда возвращает main-указатель).
