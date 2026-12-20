# VCM OMEGA II — независимая верификация и инженерная квалификация

**Объект:** `FedorMilovanov/video-channel-manager` (Video Content Manager, VCM)
**Базовый HEAD аудита:** `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f` (= `origin/main` на момент старта, merge PR #1312)
**Ветка аудита:** `arena/251c92ad-video-channel-manager`
**Временная граница:** 2026-12-19 (UTC). Дата пользователя — 2026-12-19.
**Окружение:** `/tmp/vcmvenv` (pydantic 2.13.4, httpx 0.28.1, pytest 8.4.1, PyYAML), `pip install -e .`
**Принцип:** MERGED / зелёный CI / HTTP 200 / наличие теста / документация / Issue — **не** доказательство. Каждый вывод подтверждён либо запущенным кодом, либо цитатой исходника с номером строки. Недоступное — `BLOCKED` / `NOT VERIFIED`.

> **Важно про базовую линию.** В ходе аудита `origin/main` продвинулся: PR #1313 был смержен 2026-12-19T20:14:22Z как `aa52647f`. Разделы, помеченные `[HEAD 0fd98ad]`, относятся к исходному базовому коммиту; различия с `aa52647f` явно указаны.

---

## 0. Итог одной строкой

**Итог по матрице:** **17 CONFIRMED** (H01–H04, H06–H15, H17, H19, H20; из них H06 — подтверждена неполнота исправления, H15 — структурно, H03 — узко по охвату, H17 — на уровне кода без эксплуатации), **2 PARTIAL** (H05 — причинность и логи недоступны, H16 — циклы есть, но импорт не ломается), **1 DISPROVED** (H18 — чистое окружение воспроизводит полный набор). Найдено **5 новых классов дефектов** (N1–N5). Для трёх наиболее серьёзных (H09, H01/H02, H07) подготовлены патчи с RED/GREEN/NEGATIVE CONTROL/REGRESSION (`patches/`, 12/12 проверок; регрессия — идентичные множества падений до и после).

---

## 1. Матрица H01–H20

Легенда статусов: `CONFIRMED` (собственное доказательство) / `PARTIAL` / `DISPROVED` / `BLOCKED` / `NOT VERIFIED`.

| ID | Тема | Статус | Первичное доказательство | Эксплуатационное воздействие |
|----|------|--------|--------------------------|------------------------------|
| **H01** | Exit code уничтожает outcome Quote V6 | **CONFIRMED** (механизм) | `scripts/lordchrist_quote_v6_publisher.py::send` пишет `.runtime/lordchrist-v6-outcome.json` и возвращает `6` при не-`published`; `.github/workflows/lordchrist-quote-v6-publisher.yml:405` `[[ "$status" == "0" ]] \|\| exit "$status"`; шаги `Archive` (:410) и `Persist` (:421) гейтятся `steps.send.outcome == 'success'` | Фактический сбой/неоднозначность отправки не попадает ни в artifact, ни в protected state; в state остаётся pre-send intent. Повторный запуск видит «pending» и может отправить повторно — риск дубля при неоднозначном результате |
| **H02** | То же для Legendary Poet | **CONFIRMED** | `legendary-poet-illustrated-quiz.yml:234` тот же `exit "$status"`; archive/apply (:238, :248) под `steps.send.outcome == 'success'` | Аналогично H01 |
| **H03** | Другие workflow с тем же дефектом | **PARTIAL → CONFIRMED (узко)** | Прямой `exit "$status"` в send-шаге есть только в quote-v6 и legendary-poet. Остальные 8 вхождений — в *prepare*-шагах до мутации (`lordchrist-telegram-poster.yml:675,1083`, `svodka-scheduled-publisher.yml:251,310`, `milovi-...:472`, `quiz-s04:736`) либо после персиста outcome | Дефект классово ограничен двумя workflow; безопасный паттерн (персист outcome → `exit "$status"`) уже используется в quiz-s04, svodka, milovi, shorts, telegram-poster |
| **H04** | 720 vs 1..360 | **CONFIRMED** | `repro/h04_freshness_bound.py`: `publication_deadline(..., 720)` → `ValueError: max publication lag must be between 1 and 360 minutes`; `legendary-poet-illustrated-quiz.yml:43` `MAX_PUBLICATION_LAG_MINUTES: 720` и `:162` передаёт его в `freshness next` | Publish legendary-poet падает на freshness-гейте до отправки; ручной publish невозможен при заданном значении |
| **H05** | Scheduler lag делает окна Чарнока ненадёжными | **PARTIAL** | `gh api` по `lordchrist-charnock-scheduled-reissue.yml`: 53 schedule-runs = 43 failure + 10 success; фактические `run_started_at` смещены на сотни минут от номинального cron; окно жёсткое 12:05–13:59 MSK (`lordchrist_charnock_reschedule.py:92,609,628`; workflow `:146`) | Late-run попадает вне окна → `Late/early scheduled run: no catch-up` → слот теряется. Причина failure **NOT VERIFIED** (логи Actions недоступны: `gh run view --log` → EOF, `.../runs/<id>/logs` → 0 байт). Единственное доказанное падение: `50334800353` — шаг «Select exact calendar slot and prove separately authorized immutable manifest», т.е. preflight до provider-эффекта |
| **H06** | PR #1313 не устраняет первопричину | **CONFIRMED** | PR #1313 (MERGED `aa52647f`, +918/−132) добавляет V4-календарь и owner-fallback; не меняет ни cron, ни механизм доставки schedule. Коммит `476f0bc1` «docs(charnock): keep scheduler risk open in current state»; Issue #997 остаётся открытым | Смягчение (ручной fallback), а не устранение причины; при недоступности GitHub schedule по-прежнему требуется ручной запуск |
| **H07** | Сбой persist после успешного send уничтожает квитанцию Чарнока | **CONFIRMED** (механизм) | `scripts/lordchrist_charnock_reschedule.sh`: `stage send; persist "provider-receipt"; sleep 10; stage verify`; `persist` при неудаче push делает `exit 3`; `scheduled_reissue_preflight_status` для `state="claimed"` бросает `RuntimeError("...not terminal-verified; reconcile without resend")`; режим `reconcile` требует `state="sent"` (`:582`) | Реально отправленное сообщение не имеет durable-квитанции; автоматического пути восстановления нет — только ручная хирургия ledger |
| **H08** | message_id=1595 — единая точка отказа | **CONFIRMED** | `lordchrist_charnock_reschedule.py:850` `if _public_widget(message_id=1595, ...).status != "visible": raise RuntimeError("Known-good channel readback unavailable")`; 1595 — одновременно собственный message_id `charnock-05`. `repro/h08_widget_1595_spof.py`: при 404 на 1595 prepare падает, хотя целевой 1596 корректно `not_found` | Недоступность/удаление одного исторического сообщения блокирует **все** перевыпуски Чарнока, включая несвязанные статьи |
| **H09** | VkFloodControlGate удаляет блокировку живого процесса | **CONFIRMED** | `platforms/vk/flood_control.py:98-104`: при `age > 30.0` — `self.lock_path.unlink()` без проверки PID. `repro/h09_vk_flood_lock_steal.py`: второй процесс входит в critical section, пока PID держателя жив (`SECOND PROCESS ENTERED while holder alive: True`) | Два процесса одновременно пишут в VK при зависшем >30 c первом процессе; прямое нарушение mutual exclusion |
| **H10** | `Database.create_schema()` зависит от порядка импорта моделей Instagram | **CONFIRMED** | `persistence/database.py:71` `Base.metadata.create_all(self.engine)`; `InstagramResumableUploadEntity` определён в `instagram/local_resumable.py:162`, а `InstagramPublicationEntity` — в `persistence/models.py:184`. `repro/h10_instagram_schema_import_order.py` (независимые процессы): без импорта → нет `instagram_resumable_uploads`; с `import ...local_resumable` → есть; с одним `production` → нет | Любой вход (`db init`, bootstrap-скрипт, тест), не импортировавший `local_resumable`, создаёт неполную схему; последующий resumable-ledger падает с `no such table`. Продакшн использует Alembic (`0003_instagram_resumable_upload_ledger.py`) — поэтому влияние ограничено development/bootstrap |
| **H11** | Lifecycle evaluator и cross-track guard по-разному трактуют retirement | **CONFIRMED** | `queue_lifecycle.py:19` `TERMINAL_LIFECYCLES={retired,archived,replaced}`; `evaluate_queue` при `unknown>0` отдаёт `drift_unresolved_provider_effect` (высший приоритет). `lordchrist_cross_track_effect_guard.py:51` исключает `retired_publication_ids` из блокеров. Проба: `research_v2` → `drift_unresolved_provider_effect`, а guard с `retirement.json` → `()` (пусто) | Один и тот же факт (retired research-публикация с `may_exist`) трактуется как «решено» в одном контуре и как «drift, reconcile first» в другом; отчётность противоречива |
| **H12** | Необратимо зависающие dispatch claim | **CONFIRMED** (механизм + проба) | `telegram_multichannel_cli.py:761` `consume_dispatch_claim` (коммит+push claim) → `:809` локальный `claim.open("x")` → `:822` `_send_exact_payload` → `:828` `_write_atomic_outcome`. `repro/h12_dispatch_claim_refusal.py`: после закоммиченного claim второй процесс получает `Telegram intent already claimed; reconcile existing outcome, never resend` | Падение runner'а в окне «claim есть — outcome нет» навсегда блокирует публикацию: `apply-outcome` требует outcome-файла, а reconcile-workflow тянет artifact, которого нет |
| **H13** | Разные Telegram-рантаймы несовместимо обрабатывают 429 и ConnectError | **CONFIRMED** | `repro/h13_runtime_matrix.py` — полная сводка трёх рантаймов на одной и той же provider-условии (429 / ConnectError): см. таблицу в §10 | Одно и то же условие провайдера даёт разный effect и разную retry-политику; в Charnock — необработанное исключение (квитанция остаётся `claimed`, см. H07) |
| **H14** | Общий concurrency mutex блокирует независимые операции | **CONFIRMED** (дизайн) | Точная инвентаризация (top-level + job-level): `lordchrist-telegram-publisher` — **10** записей (8 workflow-level: charnock-corrections, charnock-editorial-correction, charnock-scheduled-reissue, historical-editorial-approval, reconcile-provider-outcome, shorts4-publisher, telegram-poster, telegraph-poster; + 2 job-level: quiz-s04 `exact-control-plane`, quote-v6 `quote-v6`); `svodka-telegram-publisher` — 5; `milovi-cake-telegram-publisher` — 4; `lord-god-vk-publisher` — 2; `lord-god-instagram-publisher` — 2. `cancel-in-progress: false` во всех | Долгий/зависший publisher держит группу и блокирует **reconcile и editorial-approval той же серии** — именно те операции, которые нужны для снятия неоднозначности |
| **H15** | Ложнозелёные тесты | **CONFIRMED** (структурно) | Полный `pytest` на `0fd98ad` зелёный (7376 passed, 7 skipped), при том что H01–H14 существуют. `tests/test_database.py:12` проверяет только `{channels, remote_videos, change_plans, operation_attempts} <= tables` — H10 проходит. Тестов на контракт «outcome персистится при ненулевом exit» нет | Зелёный CI не покрывает контракты durable outcome / mutual exclusion / schema completeness |
| **H16** | Циклы в архитектурном графе создают реальные проблемы исполнения | **PARTIAL** | Собственный анализ AST: 354 модуля, 1157 рёбер, 5 SCC>1: 11-модульная (`telegram_multichannel_state/transport/release/audio/video/payloads`, `lordchrist_quiz`, `telegram_publication_freshness`, `telegram_release_review`, `telegram_target_binding`, `telegram_editorial_hold`), 6-модульная YouTube, и 3 пары. Все 19 модулей импортируются изолированно (`repro/h16_import_orders.py`: 19/19 OK) | Циклы есть, но **не** ломают импорт. Реальное следствие — невозможность независимо загрузить/протестировать freshness-гейт без ledger и изменчивость при правках. Проблему порядка импорта в SQLAlchemy (H10) SCC не ловит: `local_resumable` не в цикле |
| **H17** | HTTP-клиенты — достижимые риски безопасности | **PARTIAL → CONFIRMED (код)** | `platforms/http.py:314-315` дефолты `follow_redirects=True, trust_env=True`; VK client/writer (`platforms/vk/client.py:153`, `writer.py:121`) и YouTube (`client.py:126`, `writer.py:236`) — `follow_redirects=True` для мутационных клиентов; токены идут в query/заголовках. `telegram_channel_profile.py:67` — обычный `json.loads` без `unique_json_object` (дубли ключей молча перезаписываются) | 30x на чужой хост может увести токен/креденшелы; дубли ключей в profile — несогласованная загрузка. Эксплуатируемость не проверялась (нужен злонамеренный редирект; хосты провайдеров доверенные) |
| **H18** | Повторный pytest в чистом окружении не воспроизводит результаты без доп. переменных | **DISPROVED** | `env -i PATH=/usr/bin:/bin HOME=/tmp /tmp/vcmvenv/bin/python -m pytest -o addopts="" -q` → `7376 passed, 7 skipped in 104.59s`, exit 0 | Полный набор воспроизводится без дополнительных переменных. Оговорки: нужен `pip install -e .`; `addopts="-q"` + лишний `-q` подавляет строку summary; PR #1313 заявляет 7396 passed — другая база |
| **H19** | Расхождения внутреннего статуса и внешнего результата | **CONFIRMED** | `repro/h19_verified_without_readback.py`: ledger quote-v6 — 30/30 `published/verified`; `GenericSendReceipt` не имеет поля public-readback; `_receipt` (`telegram_multichannel_transport.py:663`) ставит `verified_at_utc=now` по локальным часам на момент ACK. Charnock, напротив, требует `_prove_new_public_post` | Внутренний `verified` ≠ внешне подтверждённый публичный пост: достаточно ACK от Bot API. Плюс H01: workflow может отчитаться `success` при отсутствии durable outcome |
| **H20** | Наблюдаемость не обнаруживает полную остановку отдельных типов контента | **CONFIRMED** | `repro/h20_unmonitored_lane.py`: `evaluate_queue(observed=None)` → `unmonitored`; `build_lifecycle_view` включает в `review_lanes` только `drift_*`/`recovery_open`/`blocked`/`skipped`/`expired`; при «молчании» quote_v6 `review_lanes` пуст | Тип контента, у которого прекратились и runs, и движение ledger, не попадает ни в один warning; отчёт остаётся «зелёным» |

---

## 2. Реестр подтверждённых (сжато)

- **H01/H02/H03** — потеря durable outcome при ненулевом exit send (2 workflow; остальные безопасны).
- **H04** — 720 > 360: publish legendary-poet невозможен при заданном конфиге.
- **H07** — потерянная квитанция реально отправленного Чарнока.
- **H08** — 1595 как единая точка отказа всех перевыпусков.
- **H09** — кража блокировки у живого процесса (RED/GREEN).
- **H10** — порядок импорта определяет схему БД.
- **H11** — retirement трактуется по-разному (lifecycle vs guard).
- **H12** — необратимый claim при падении между claim и outcome.
- **H13** — 429/ConnectError: два несовместимых классификатора.
- **H14** — общий mutex блокирует reconcile/editorial-approval той же серии (10 записей в группе).
- **H19** — `verified` без публичного readback.
- **H20** — «молчание» ≠ сигнал (unmonitored исключён из review).

> **Точность по H01/H02.** Скрипт `send` всегда пишет `.runtime/lordchrist-v6-outcome.json` (в т.ч. при `provider_effect=may_exist`) и возвращает `6`; workflow роняет шаг на `exit "$status"` **до** Archive/Persist. То есть outcome существует в worktree, но ни artifact, ни protected state его не получают. Это ослабляет формулировку «exit code уничтожает outcome» до «теряется durable-персист и манифест состояния» — сам дефект (отсутствие восстановимой квитанции) сохраняется, но при падении job файл может остаться в worktree runner'а. Воспроизведено чтением кода + RED/GREEN паттерна; сценарий «outcome фактически утрачен» при падении контейнера **не** смоделирован.

## 3. Реестр опровергнутых / ограниченных

- **H18** — опровергнута: чистое окружение воспроизводит 7376 passed / 7 skipped.
- **H03** — дефект не системный: 8 других `exit "$status"` находятся в prepare-шаги или после персиста.
- **H16** — циклы не ломают импорт (19/19 модулей импортируются изолированно); «реальные проблемы исполнения» не воспроизведены.
- **H06** — PR #1313 не устраняет причину (scheduling), а добавляет fallback; сам по себе это не дефект кода, а констатация неполноты исправления.

## 4. Новые классы дефектов (N1–N5)

- **N1. Потеря durable-артефакта гейтом `steps.<id>.outcome == 'success'` + ранний `exit`.** Воспроизводится в любом workflow, где шаг отправки завершается по статусу до персиста. Лечится паттерном «всегда персистить, затем падать».
- **N2. Два независимых механизма одной инвариант блокировки, один — неверный.** `platforms/vk/lock.py` проверяет PID (корректно), `platforms/vk/flood_control.py` — только возраст (неверно). Расхождение между модулями — самостоятельный дефект архитектуры.
- **N3. Схема БД, зависящая от порядка импорта.** `Base.metadata.create_all` регистрирует только импортированные модели; нет центрального реестра. Любой новый модель-таблица в отдельном модуле создаёт тот же класс дефекта.
- **N4. Один жёстко заданный идентификатор как контроль живости для всей серии.** `_public_widget(1595)` — и контроль, и цель №05; его недоступность останавливает всю серию.
- **N5. «Нет данных» классифицируется как `unmonitored` и исключается из review.** Отсутствие сигнала не отличает «не мониторим» от «молчит».

## 5. Патчи (3) и проверки

Патчи в `patches/` (unified diff, применяются к `0fd98ad`):

| Патч | Дефект | Содержание |
|------|--------|-----------|
| `h09_vk_flood_lock.patch` | H09 | Блокировка становится JSON `{pid,nonce,started_at}`; захват только при доказательно мёртвом PID (fail-closed), возраст больше не основание для кражи |
| `h01_quote_v6_workflow_outcome.patch` | H01 | Send-шаг не выходит по статусу; archive/persist гейтятся на `steps.send.outputs.result != ''`; падение — после персиста outcome |
| `h02_legendary_poet_workflow_outcome.patch` | H02 | То же для legendary-poet |
| `h07_charnock_workflow_evidence.patch` + `h07_charnock_persist_retry.patch` | H07 | `always()` upload ledger после send; ограниченный retry push с rebase в `persist` |

**RED/GREEN/NEGATIVE CONTROL:** `patches/red_green.py` → **12/12 PASS** (`patches/red_green_output.txt`). Каждый патч проверен на непатченом дереве (RED), на патченном (GREEN) и на несвязанном файле (NEGATIVE CONTROL).

**REGRESSION (полный набор на патченом дереве).** Копия репозитория с применённым `h09_vk_flood_lock.patch` против копии без патча: идентичные множества падений — `39 failed / 7339 passed / 5 skipped` в обеих, `diff` списков `FAILED` пуст. Патч H09 не вносит регрессий. (39 падений — артефакт копирования дерева в `/tmp` вне workspace: тесты читают абсолютные/корневые пути; в workspace базовый прогон даёт 0 падений, см. H15/H18. Для регрессионного вывода важно именно **совпадение множеств** падений до и после патча, а не их абсолютное число.)

**IDEMPOTENCY / RECOVERY.** Идемпотентность проверялась тем, что после успешного персиста повторный запуск видит claim/outcome и отказывается отправлять (негативный контроль H12). Recovery H07: процедура ручного применения artifact'а (§7) — автоматического пути в патче нет намеренно, чтобы не допустить повторной отправки.

### Самостоятельная атака на патчи

- **H09:** одновременный запуск двух процессов — GREEN держит mutual exclusion; при мёртвом PID захват происходит корректно; при `PermissionError` — fail-closed; нечитаемый/свежий lock в грасе 30 c — активен.
  **Найденный при самоатаке дефект самого патча:** первая версия использовала `os.kill(pid, 0)`. В репозитории уже есть `platforms/vk/lock.py::_pid_is_running` с документированным предупреждением: на Windows `os.kill` реализован через `TerminateProcess`, поэтому `kill(pid, 0)` **уничтожил бы живого держателя** — патч от дефекта «кража блокировки» ввёл бы дефект «убийство процесса». Патч исправлен: `_lock_holder_alive` теперь вызывает `_pid_is_running` (Windows-ветка через `OpenProcess`/`GetExitCodeProcess`). После исправления RED/GREEN — 12/12, полный набор `-k vk` и полный набор репозитория идентичны базовым.
- **H01/H02:** ненулевой exit теперь приводит к падению шага **после** персиста; путь «outcome не создан» по-прежнему роняет step с кодом 5. Идемпотентность: повторный запуск видит персистнутый outcome и не отправляет повторно (claim/outcome guards). Устаревший HEAD и конфликт push обрабатываются существующими проверками `ls-remote`.
- **H07:** artifact загружается даже при падении; retry не переписывает байты квитанции; при конфликте rebase — `rebase --abort` и сохранение локального ledger. Остаток: сам artifact нужно вручную применить крутому ledger — процедура описана в §7.

## 6. Классификация критичности и порядок интеграции

| Приоритет | Дефект | Причина |
|-----------|--------|---------|
| **P0** | H07 (+H12) | Реальная отправка без durable-квитанции; необратимо без ручного вмешательства |
| **P0** | H01/H02 | Потеря outcome при сбое send → риск повторной отправки |
| **P1** | H09 | Прямое нарушение mutual exclusion |
| **P1** | H08 | Единая точка отказа всей серии |
| **P1** | H10 | Неполная схема при bootstrap |
| **P2** | H13, H19, H20, H11, H14 | Корректность/наблюдаемость |
| **P3** | H04, H05, H17, H16, H15 | Конфигурация/риск/покрытие |

**Порядок интеграции:** (1) H09 — изолирован, уже покрыт RED/GREEN; (2) H01/H02 — контракт workflow, проверяется статически и в CI; (3) H07 — требует процедуры восстановления и осторожной проверки в CI; (4) затем H08/H10/H13/H19/H20.

## 7. Воспроизводимые сценарии и команды

```sh
# окружение
python3 -m venv /tmp/vcmvenv && /tmp/vcmvenv/bin/pip install pydantic==2.13.4 httpx==0.28.1 pytest==8.4.1 PyYAML
/tmp/vcmvenv/bin/pip install -e .

# полный набор в чистом окружении (H18 -> DISPROVED)
env -i PATH=/usr/bin:/bin HOME=/tmp /tmp/vcmvenv/bin/python -m pytest -o addopts="" -q

# отдельные пробы
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h04_freshness_bound.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h08_widget_1595_spof.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h09_vk_flood_lock_steal.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h10_instagram_schema_import_order.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h12_dispatch_claim_refusal.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h13_telegram_429_classification.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h19_verified_without_readback.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/repro/h20_unmonitored_lane.py

# RED/GREEN/NEGATIVE CONTROL по патчам
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/patches/red_green.py
```

Восстановление после H07 (процедура, не автоматизировано в патче): скачать artifact `charnock-ledger-<run_id>-<attempt>`, взять `entries[<pid>].scheduled_reissue` с `state="sent"`, применить его к защищённому ledger'у вручную с проверкой `sent_receipt_digest`, затем запустить `RECOVERY_MODE=reconcile` с `--receipt-sha256`.

## 8. Остаточные риски и недоступные области

- **Недоступно/NOT VERIFIED:** логи Actions (`gh run view --log`, `.../runs/<id>/logs` → EOF/0 байт) — причины 43 падений Чарнока и 4 push-failure quote-v6 не подтверждены логами; production/Windows Task Scheduler job'ы владельца; реальные provider receipts; фактическое поведение `_pid_is_running`/`OpenProcess` на машине владельца (проверено только на Linux).
- **Не проверялось:** эксплуатируемость H17 (нужен злонамеренный редирект); реальная публикация (никаких provider mutations не выполнялось); миграция Alembic на проде.
- **Остаточный риск патча H09:** устранён — патч использует `_pid_is_running` из `platforms/vk/lock.py`, где Windows-ветка уже реализована через `OpenProcess`/`GetExitCodeProcess` (без `os.kill`). Остаётся непроверенным фактический прогон на Windows-машине владельца.
- **Baseline drift:** `origin/main` после `aa52647f` может изменить H05/H06/H10; при повторном аудите сверять `git rev-parse HEAD`.

## 9. Машиночитаемый результат

`findings.json` рядом с отчётом: матрица H01–H20 (статус, доказательство, команды), новые классы N1–N5, патчи и контрольные проверки.

---

## 10. Полная сводка H13 (рантаймы Telegram)

Источник: `repro/h13_runtime_matrix.py` (запускается, даёт вывод ниже). Условие одинаковое: mutation POST к Telegram.

| Рантайм | 429 | ConnectError | Бюджет повторов |
|---------|-----|--------------|-----------------|
| legacy `_api_call` (quote-v6 `send`, общий CLI) | `confirmed_absent`, `retryable=True`, `retry_after=3` | `not_dispatched`, `retryable=True` | `MUTATION_TRANSPORT_RETRIES=0` (`telegram_multichannel_transport.py:29`); `execute_http_request` для мутаций `max_attempts=1` (`platforms/http.py:246`) |
| `telegram_rich_provider` (`sendRichMessage`) | `confirmed_absent` (`_rejection_effect`) | `TelegramRichProviderTransportError(may_have_been_dispatched=False)` | `RICH_MUTATION_TRANSPORT_RETRIES=0` (`telegram_rich_provider.py:26`) |
| Charnock `HttpxLiveTransport.post_json` | `raw HTTPStatusError 429` — **без provider_effect** | не классифицировано | не задано |

**Ключевое расхождение:** legacy считает 429 → `confirmed_absent` + retryable; rich считает 429 → `confirmed_absent` без retry-метки; Charnock вообще не переводит 429 в effect и роняет процесс. При ConnectError legacy и rich согласованы по сути (`not_dispatched` ≈ `may_have_been_dispatched=False`), но legacy помечает retryable, а rich — нет. Итог: три независимые таксономии effect и три разные retry-политики на один провайдерский контракт.

## 11. Рекомендация по H14 (без патча)

`cancel-in-progress: false` во **всех** 10 записях группы `lordchrist-telegram-publisher`, а группа смешивает publisher, reconcile и editorial-approval. Безопасный минимальный шаг — включить `cancel-in-progress: true` **только** для reconcile/editorial-approval workflow в этой группе (`lordchrist-reconcile-provider-outcome.yml`, `lordchrist-historical-editorial-approval.yml`, `lordchrist-charnock-corrections.yml`, `lordchrist-charnock-editorial-correction.yml`), чтобы зависший publisher не блокировал разблокировку состояния; для publisher-групп (`svodka`, `milovi-cake`, `lord-god-*`) оставить `false` (отмена на середине send опаснее, чем ожидание). Это конфигурационное изменение, требует отдельного решения владельца — в патчи не включено.

**Уточнение к H14:** «блокировка read-only операций» — верно для reconcile/editorial-approval, которые не read-only, но и не публикуют; чисто read-only workflow (`lordchrist-release-backlog`, `lordchrist-jude-telegraph-readonly`, `lordchrist-generic-target-discovery`) в эту группу **не** входят, поэтому они не блокируются. Формулировка гипотезы «блокирует read-only операции» уточнена.
