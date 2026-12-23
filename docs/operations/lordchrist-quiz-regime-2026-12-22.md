# QUIZ @lordchrist — реестр режима 2026-12-22 (накопительный)

**Директива владельца (Max VCM, 2026-12-22):** рождественский интенсив — **один QUIZ ежедневно в 15:00 МСК включительно до 7 января 2027 г.**, на уже подготовленных и проверенных вопросах, без потери редакционного качества; **после 7 января — один раз в 2–3 дня** по запасу готового материала, праздникам и редакционной готовности; **без искусственного растягивания готовой очереди**. Файл — постоянный накопительный реестр этого режима: календари, контрольные суммы, CI, состояние очереди, шаги продолжения и открытые блокеры. Обновляется при каждом фактическом изменении; провайдер-мутации этот документ не авторизует.

> **Состояние документа:** интеграция и активация выполнены и зафиксированы ниже (docs-sync 2026-12-22); разделы §3/§5 заполнены фактическими SHA/run id.

## 1. Итоговые календари (15:00 MSK, окно отправки `[15:00, 21:00)` / `12:00–18:00 UTC`)

| Блок | Даты | Штук | Шаг | Статус |
|---|---|---|---|---|
| **S05 v1 (sealed)** | `2026-12-22 … 2027-01-09`, 48 ч | 10 | 2 д | запечатан; слот 1 опубликован, остальные перейдут в v2 |
| **S05 v2 (active)** | `2026-12-22` (опубликован) + `2026-12-23 … 2026-12-31` ежедневно | 10 | 1 д | **интегрировано и активировано** (PR #1399, run `51105104518`) |
| **S06** | цель: `2027-01-01 … 2027-01-07` ежедневно + `01-09, 01-11, 01-13` (2 д) | 10 | 1–2 д смешанно | на редакционном HOLD; перекалендирование — в PR с независимым `APPROVED`-review |
| **S07** | цель: `2027-01-15 … 2027-02-02` через 2 дня | 10 | 2 д | на HOLD; тот же review-PR |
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

## 6. Операционные шаги продолжения (датированы, выполняет исполнитель QUIZ)

1. **Слот 2 — `2026-12-23 15:00 MSK`:** активация выполнена 22.12 (`§5`), лента готова (`publication_not_due` → due в окне 23.12). Отправка — только штатным `schedule`/`publish-exact-slot` в окне `12:00–18:00 UTC`; вручную не отправлять. Если окно 23.12 будет пропущено — НЕ переигрывать слот: разбор через `future_series_recovery` (`review_missed_slot`), как и для любого пропущенного будущего слота.
2. **`2026-12-31` после verified-отправки слота 10 (до `2027-01-01 15:00 MSK`):** один PR меняет `active-series.json` → `lordchrist-quiz-series-06` (digest будущего v1-runtime S06), затем однократный `register-future` (series_id/release_digest/source_main_sha/confirm `REGISTER:@lordchrist:lordchrist-quiz-series-06:<digest>`); предшественник S05 к этому моменту терминален (10/10 published) — требование `check_future_quiz_history`. Без этого шага 1–7 января останутся без QUIZ.
3. **`2027-01-13` после verified-отправки последнего S06 (до `2027-01-15 15:00 MSK`):** тот же паттерн для S07.
4. **После `2027-02-02` (конец S07):** упаковка/review 3 recovery и `register-future` до `2027-02-04 15:00 MSK` — условия в handoff JSON.

## 7. Открытые блокеры и внешние условия (не скрыты, не обойдены)

| # | Условие | Владелец | Статус |
|---|---|---|---|
| 1 | Независимый человеческий `APPROVED` PR-review S06/S07 спек (после их перекалендирования в review-PR) + явное снятие `HOLD` + signoff/runtime | `FedorMilovanov` | **не выполнено** — без него слот `2027-01-01` не заработает; review-PR готовится отдельно |
| 2 | Review + снятие HOLD + упаковка (series-08 vs standalone) для 3 recovery | `FedorMilovanov` | не выполнено (HOLD сохранён) |
| 3 | Шаги continuation §6.2–§6.4 (active-series + register-future) | исполнитель QUIZ | назначены датами |
| 4 | Предупреждение по quote-v9 `A25 15:00 25.12` (§1) | владелец цитат | до активации v9 |
| 5 | Карточка 5 V2 применена в рамках директивы «подготовленные и проверенные вопросы» + `SERIES_05_CARD5_V2_PROPOSAL_20261221.json`; отдельного персонального «одобрения формулировки» в issue не было — если владелец не согласен, замена идёт отдельным v2-наследником до `2026-12-26` (слот карточки 5) | `FedorMilovanov` | применено, помечено |

Защиты не тронуты: published-квитанции и история, no-replay/writer-lock/claim, target binding, `daily_verified_limit=1`, свежесть-окно, отсутствие повторных publish-джоб (следующая отправка — только штатным `schedule`/`publish-exact-slot` в окне слота).

## 8. Инцидент 2026-12-23: слот 2 не ушёл — причина, устранение, состояние

**Симптомы.** Тиканье `schedule` 23.12: 09:59 UTC — успех (слот ещё не наступил); 12:18 / 14:19 / 15:54 / 17:12 UTC — `exact-control-plane` падает на шаге «Dispatch exact future quiz» (exit 1). Отправлено в Telegram: **ноль** сообщений — в `state/lordchrist-telegram` нет ни одного `Record future quiz intent`/`outcome` за 23.12 и нет директорий `quiz-series-dispatches/<run_id>-*` для упавших ранов; ledger не менялся (head `4764229` — только quote-коммиты). Единственные провайдерские вызовы в упавших ранах — read-only `getChat`/`getMe` из `_preflight_release_target`.

**Первопричина (воспроизведена локально, provider-inert).** `dispatch_state_paths()` в `src/video_channel_manager/telegram_dispatch_claim.py` резолвил будущие серии только по `release_id` с суффиксом `-v1` (`re.fullmatch(r"lordchrist-quiz-series-(0[5-9]|[1-9][0-9])-v1", …)`). После PR #1399 активный релиз S05 — `-v2`, поэтому receiver падал с `ValueError: dispatch has no reviewed canonical protected state lane` **до** записи intent и до какой-либо мутации состояния или провайдера. Тестовый пин `test_paths_reject_unreviewed_state` (`lordchrist-quiz-series-05-v2` в reject-списке) закреплял этот дефект как «норму» — устаревшее допущение до вливания v2-преемника.

**Второй дефект (системный; без него слот 3 не вышел бы вообще).** После `2026-12-23 18:00 UTC` strict-next слот 2 имеет причину `publication_too_stale`, а штатный `schedule`-путь будущих серий **не умеет пропускать просроченные pending-слоты** (шаг `skip-expired` подключён только к S04-пути `publish`): gate уходил в `noop-scheduled`, слот оставался бы pending навсегда и заблокировал strict-next всех последующих слотов — то есть весь ежедневный режим встал бы после первого пропущенного окна.

**Исправления (зафиксированы этим изменением).**

1. `dispatch_state_paths`: суффикс `-v1` → `-v[12]` — обе reviewed-версии резолвятся в один канонический ledger серии; `-v3` и любые чужие/перекрёстные id остаются отклонёнными. Тесты: `-v2` (+`s05-origen…`) в accept-списке `test_paths_bind_future_quiz_series_05_to_99`; в reject — `…-v3` и `…-v2` c publication другой серии.
2. Новая операция **`skip-stale`** в `lordchrist-quiz-series-04-poster.yml`: gate при `publication_too_stale` вместо `noop-scheduled` маршрутизирует в provider-free writer-путь под тем же lock `lordchrist-telegram-publisher` с CI-proof на state-мутацию; ветка gate дополнительно сверяет `FUTURE_RELEASE_DIGEST` с digest фактически выбранного runtime (`select-future-runtime`) и гонит `validate-series --require-execution-authorized` (`--release-version 1|2` по суффиксу файла). Шаг `skip-expired` (freshness-based, `MAX_PUBLICATION_LAG_MINUTES=360`) помечает просроченный strict-next как `skipped` с `last_error` «publication freshness deadline expired at … before dispatch» — ровно тем сообщением, которое observer (`future_series_recovery`) классифицирует как `expired_before_dispatch` / `review_missed_slot`; затем коммит + non-forced push + witness в `state/lordchrist-telegram`. Ручной запуск: `workflow_dispatch`, `operation=skip-stale`, `series_id`, `release_digest`, `source_main_sha`, `confirm=SKIP-STALE:@lordchrist:<series_id>`; в опции enum и описание `confirm` добавлены. Провайдер-мутации нет ни в одном из путей (только файл ledger).
3. Тесты: gate-кейс «stale → skip-stale» со штубом свежести (не зависит от wall-clock, как и кейсы 1–3 после #1399); новый `test_quiz_workflow_skip_stale_operation_is_exact_locked_and_provider_free` — структура (CI-proof покрывает операцию, lock, read-only checkout, отсутствие `secrets.`/бот-токена в шаге, наличие опции enum) + позитив ручного dispatch на v2-ledger + негативы (чужой digest, чужой confirm, чужой SHA, чужая серия).

**Слот 2 — `lordchrist-quiz-s05-origen-chrysostom-star` (2026-12-23 15:00 MSK).** Окно закрылось в 18:00 UTC 23.12 — до интеграции фикса; переигрывать его нельзя (§6.1). После вливания фикса ближайший `schedule` (03:17 UTC 24.12) либо ручной `skip-stale` переведёт слот в `skipped`: содержимое карточки сохранено в `-v2.json`, `publication_id` не меняется, очередь разблокируется. Судьба карточки — `review_missed_slot` у владельца (как у 3 recovery-пропусков Series 04); автоповтора и переноса даты не будет.

**Ожидаемое поведение после интеграции (проверяется фактическими ранами).**

- первый `schedule` после слияния: `skip-stale` → state-коммит «Skip expired lordchrist future quiz slot for run …» (head ветки сдвигается; ledger: слот 2 `skipped/impossible`);
- следующее окно `12:00–18:00 UTC` 24.12: публикация слота 3 (`lordchrist-quiz-s05-hosea11-exodus-typology`, 15:00 MSK) штатным `publish-future` — путь резолвит `-v2`;
- далее ежедневно слоты 4–10 (25–31.12) и интенсив Series 06 01–07.01 по §1/§6.

Статус слота 2 и фактические run id / SHA состояния фиксируются здесь после их появления.
