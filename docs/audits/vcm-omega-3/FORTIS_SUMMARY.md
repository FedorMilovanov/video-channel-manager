# VCM OMEGA III — FORTIS (`251c92ad`) Production Remediation

**Branch:** `arena/251c92ad-video-channel-manager` (branched from `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`; synced through `origin/main@1923ef804a2dcba4016badc1d4ee589225aa02c1`, including VERITAS PR #1314, AXIOM PR #1316, quote-batch PR #1317, owner-authorized content PR #1318, and main updates through PR #1320)
**Zone:** VK locks · Windows/POSIX PID safety · concurrency resilience · receipt preservation · safe recovery after an unknown send outcome.
**Принцип:** ноль предположений; каждый пункт — запущенным кодом или цитатой исходника. MERGED/зелёный CI/HTTP 200 — не доказательство.

## 0. Что сделано

| # | Дефект | Действие | Статус |
|---|--------|----------|--------|
| F1 | **H09** — `VkFloodControlGate._mutation_lock` крадёт lock живого процесса по возрасту >30 c | Принят patch, **переданный AXIOM** (`docs/audits/vcm-omega-2/patches/02-…`), применён в `src/`; serialized revalidation и exact owner-snapshot validation покрыты regression tests | GREEN, 4/4 проверки |
| F2 | **H12** — необратимо зависший dispatch claim | Добавлен lease (`claim.meta.json`: pid/started_at/envelope_sha256) в ту же транзакцию + read-only `inspect-claim` с выводом `live_claim` / `stale_claim_proven_dead_holder`; `resend_permitted=false` всегда | GREEN, 3/3 проверки |
| F3 | **H14** — общий concurrency mutex | Изменений **не внесено** (обоснование ниже); добавлен тест, закрепляющий безопасную политику | политика закреплена |
| F4 | **H07** — потеря квитанции Charnock | Собственные proposed-патчи **отозваны** как устаревший дубликат (VERITAS: `04` не применяется к `aa52647f`, `05` — конкурирующая реализация); эталон — VERITAS `patch-3`, указатель `patches/06-…POINTER.md` | передано CHRONOS |
| F5 | PID-проба на Windows/POSIX | Переиспользован `platforms/vk/lock._pid_is_running` (Windows-ветка через `OpenProcess`/`GetExitCodeProcess`); добавлен тест live/dead PID + тест делегирования | GREEN |
| F6 | Мутационная сертификация H09/H12 | `verify/fortis_mutation_certification.py`: 14 one-line ослаблений безопасности, дерево восстанавливается побайтово | **14/14 KILLED** |

## 1. F1 — H09: VK flood-control lock

**Первопричина:** `src/video_channel_manager/platforms/vk/flood_control.py` при `age > 30.0` делал `self.lock_path.unlink()` без проверки PID. Два процесса могли одновременно войти в critical section.

**Исправление (patch AXIOM, принят без дублирования):**
- lock-файл становится `"<host> <pid> <nonce>\n"`;
- захват только если host совпал и `_pid_is_running(pid)` доказуемо `False` (legacy-формат `"<pid> <nonce>"` тоже обрабатывается);
- reclaimers синхронизируются process-local mutex + постоянный sidecar с OS advisory lock (`fcntl.flock` POSIX / `msvcrt.locking` Windows); пока sidecar удерживается, lock-файл повторно читается и PID перепроверяется. Перед quarantine читается payload и file identity (`device/inode/mtime_ns/size`); после `os.replace` полный snapshot повторно сверяется до unlink, а изменённый owner-файл возвращается на исходный путь. Это закрывает окна между первым probe, сериализацией, заменой pathname и удалением; sidecar намеренно не удаляется, иначе unlink locked inode мог бы разделить ожидающих по разным inode; kernel освобождает блокировку при завершении процесса;
- возраст остаётся лишь грасом для пустого/битого lock-файла, а не основанием для кражи;
- PID-проба — через lazy import `platforms/vk/lock._pid_is_running` (на Windows `os.kill` = `TerminateProcess`, поэтому прямой `os.kill(pid,0)` недопустим).

**Доказательства:** `verify/fortis_h09_lock.py` → 4/4 (`RED` — старый код входит в critical section при живом держателе; `GREEN` — `REFUSED`; оба PID-негативных контроля). `verify/fortis_h09_toctou_repro.log` фиксирует RED F_M13 и GREEN семи тестовых случаев: serialized contender race, same-/new-inode owner replacement with matching size/mtime but changed payload, POSIX inter-process serialization, simulated `msvcrt` retry/unlock, recovery после аварийного завершения держателя sidecar и same-host/same-PID three-token foreign-nonce release. Реальный Windows Python runtime пока не запускался локально.

## 2. F2 — H12: dispatch-claim lease и диагностика

**Первопричина:** `consume_dispatch_claim` коммитил и пушил `claim.json`, но не оставлял свидетельства владельца. Падение runner'а между claim и outcome делало intent необратимо заблокированным: `apply-outcome` требует outcome-файла, а reconcile-workflow тянет artifact, которого нет.

**Исправление (минимальное, без новой архитектуры):**
- в ту же транзакцию добавлен `claim.meta.json` (`schema_name/version`, `envelope_sha256`, `pid`, `started_at_utc`, `nonce`);
- инвариант транзакции ужесточён: `changed == sorted([claim, lease])`, содержимое обоих файлов сверяется через `git show`;
- общий read-only `verify_committed_dispatch_claim()` подтверждает exact parent/двухфайловый commit, точный envelope и строгую lease-схему (digest, PID, UTC timestamp, nonce); quote-batch effect guard и outcome persister используют этот verifier, а не требуют старый claim-only commit;
- orphan-lease (lease без claim) блокирует новый claim;
- новая read-only команда `telegram_multichannel_cli inspect-claim --profile … --release … --ledger … --envelope … [--resolve-pid]` печатает `remote`/`local` отчёты: `claim_present`, `claim_matches_envelope`, `outcome_present`, `lease_matches_envelope`, `claim_pid`, `claim_pid_alive`, `verdict`, `resend_permitted`;
- `resend_permitted` всегда `false`; `send-once` по-прежнему отказывает при наличии claim.

**Граница честности:** этот патч делает зависший claim **диагностируемым** (владелец доказуемо мёртв) и сохраняет fail-closed поведение. Он **не** восстанавливает публикацию автоматически: отправка не может быть повторена без provider readback, а outcome по-прежнему приходит через существующие `apply-outcome`/`recover-outcome`. Автоматическое «до-восстановление» без readback было бы риском дубля.

**Доказательства:** `verify/fortis_h12_claim.py` → 3/3. В `tests/test_telegram_dispatch_claim.py` добавлено 16 тестов относительно базы; CLI — +1 тест.

**Main-sync совместимость:** после merge quote-batch PR #1317 локальный full-suite обнаружил 24 ошибки: его guard и outcome persister ожидали claim-only commit, несовместимый с H12 атомарной парой. Оба batch-потребителя переведены на общий точный claim/lease verifier. Дополнительно обновлены найденные workflow-читатели: Legendary Poet проверяет точную пару плюс verifier до `apply-outcome`; Svodka skipped-send recovery закрывается при наличии `claim.json` **или** `claim.meta.json`. Добавлены положительная проверка пары и отрицательные контроли для path escape, stale HEAD, лишнего commit-файла и неверного digest; quote-batch guard также отказывает при изменённом lease. Предыдущий full-suite (7,671 passed, 5 skipped, 27 subtests) относился к дереву до этой последней серии изменений и не сертифицирует текущий diff. Текущие локальные результаты записаны отдельно в §7; exact-head CI после публикации diff ещё требуется.

## 3. F3 — H14: общий concurrency mutex (изменений нет)

Группа `lordchrist-telegram-publisher` — 10 записей (8 workflow-level + 2 job-level), смешивает publisher, reconcile и editorial-approval; `cancel-in-progress: false` везде.

**Почему не меняю:** установка `cancel-in-progress: true` на reconcile/editorial workflow означала бы, что **новый** reconcile отменяет **уже идущий** publisher в той же группе — то есть прерывает провайдерскую мутацию. Это хуже текущей блокировки. Разделение группы сломает single-writer инвариант защищённого state.

**Что сделано:** добавлен регрессионный тест `tests/test_github_action_pins.py::test_lordchrist_publisher_group_never_cancels_an_in_flight_run`, который запрещает `cancel-in-progress: true` в этой группе и пиняет её состав. Операционная разблокировка — через F2 (`inspect-claim`) и существующий reconcile-workflow.

**Остаточный риск:** зависший publisher по-прежнему держит группу. Требует решения владельца (не код).

## 4. F4 — H07: квитанция Charnock (координация с CHRONOS)

Изначально подготовлены два proposed-патча. Независимая проверка VERITAS в ревью FORTIS PR #1315 показала: `04` устарел относительно `origin/main@aa52647f` (PR #1313 изменил `lordchrist-charnock-scheduled-reissue.yml`), а `05` — конкурирующая и менее безопасная реализация (авто-rebase при конкурентной правке ledger). Оба **отозваны** (`git rm`), чтобы не плодить дубли: указание «не создавать конкурирующие реализации одинаковых исправлений».

Эталонная реализация — у VERITAS: PR #1314, `docs/audits/2026-12-19-omega-ii/patches/patch-3-charnock-receipt-durability.diff` (проверено: применяется к `aa52647f`). Указатель — `patches/06-charnock-receipt-durability.POINTER.md`. Передано CHRONOS через issue #997.

## 5. Побочное следствие F1 и его устранение (честно)

Принятие F1 добавило ребро импорта `flood_control → lock`, а `lock` тянет `writer` и ещё 8 модулей. Тест `tests/test_workflow_path_closure.py` (и `test_lordchrist_slot_acceptance.py`) это поймал: 4 workflow не наблюдали новый closure. Исправлено по установленному в репозитории паттерну (#1296/#1298 — «cover import closure in workflow paths filters»): добавлены 9 модулей в `paths:` у `slot-watch-acceptance.yml`, `lordchrist-shorts-quality.yml`, `svodka-custom-emoji-harvest.yml`, `svodka-rollout-candidate.yml`; в `svodka-custom-emoji-harvest.yml` добавлены ещё `domain/enums.py` и `domain/models.py` (затянуты новым ребром). Исторический full-suite после синхронизации с `main` и quote-batch claim/lease адаптации: **7671 passed, 5 skipped, 27 subtests passed**. Он был до текущих reader/H09 изменений и не заменяет свежий прогон (§7).

## 6. F6 — мутационная сертификация (закрывает замечание VERITAS)

VERITAS в ревью PR #1315 сообщил, что мутант «release не проверяет записанный nonce» выживает на тестах этой ветки. Собственная сертификация (`verify/fortis_mutation_certification.py`) нашла тот же класс плюс **ещё один пробел**: снятие post-commit проверки lease (`git show <commit>:<lease> == lease_json`) не ловилось вообще.

Метод: 14 однострочных ослаблений безопасности вносятся в дерево по одному, гоняются сторожевые тесты, файл восстанавливается **побайтово** (при несовпадении сертификация останавливается с ошибкой); зависший тест считается убитым мутантом (livelock — это тоже поражение).

| Мутант | Смысл | Итог |
|---|---|---|
| F_M1 | захват lock живого держателя | KILLED |
| F_M2 | release не сверяет host/nonce | KILLED |
| F_M3 | quarantine не убирает stale lock | KILLED (livelock, rc=124) |
| F_M4 | не ждать grace-период | KILLED |
| F_M5 | `describe_claim` разрешает resend | KILLED |
| F_M6 | существующий claim не отказ | KILLED |
| F_M7 | orphan lease не отказ | KILLED |
| F_M8 | lease исключён из проверяемой транзакции | KILLED |
| F_M9 | commit lease не верифицируется | KILLED (новый тест) |
| F_M10 | commit claim не верифицируется | KILLED (новый тест) |
| F_M11 | verifier принимает claim/lease с неверным envelope digest | KILLED (новый mutation test) |
| F_M12 | quote-batch witness ошибочно требует claim-only commit | KILLED (quote-batch regression test) |
| F_M13 | lock-reclaim пропускает revalidation после сериализации | KILLED (детерминированный TOCTOU-тест) |
| F_M14 | lock-reclaim сверяет inode/metadata, но игнорирует изменённый owner payload | KILLED (same-inode тест при тех же size/mtime) |

**Итог 14/14.** Mutation log: `verify/fortis_mutation_certification.log`; каждый мутированный исходник восстановлен до точных starting bytes. Дополнительные witness-тесты покрывают точную двухфайловую пару, path escape, stale HEAD, посторонний commit-файл и отказ при mismatch digest; F_M12 подтверждает совместимость атомарной пары; F_M13 убит воспроизводимым TOCTOU-тестом (RED: `entered == [True]`, GREEN: исходная реализация сохраняет lock второго contender); F_M14 доказывает, что после quarantine сверяется полный payload, а не только metadata. Исходные F_M9/F_M10 ловят подмену claim/lease между записью и `git add`.

## 7. Воспроизводимость и границы

- RED в обоих verifier'ах воспроизводится **из коммита базы ветки `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`** (не из `HEAD`), поэтому проверка не деградирует после применения исправления.
- Патчи `01…03` воспроизводят FORTIS-дельту на базе `0fd98ad1…`; `04` — main-sync quote-batch adapter, `05` — дополнительные workflow-читатели claim/lease на `origin/main@1923ef804a2dcba4016badc1d4ee589225aa02c1`. `verify/fortis_patch_reproduction.py` повторяет обе цепочки: 8/8 исходно-базовых путей и 20/20 main-synced путей побайтово совпали с текущим деревом; лог — `verify/fortis_patch_reproduction.log`.
- Текущая локальная регрессия: девять затронутых test files — **321 passed**; полный CI-style run `PYTHONPATH=src /tmp/vcmvenv/bin/python -m pytest --cov=video_channel_manager --cov-report=term-missing --cov-report=json:coverage.json` — **7680 passed, 5 skipped, 27 subtests** (242.27 s).
- Текущий coverage ratchet — **356/356 модулей** на/выше неизменённых порогов, total **90.731583%**; `telegram_dispatch_claim.py` — 90.81%, `flood_control.py` — 95.21%. Порог в `docs/operations/coverage-ratchet.json` не снижался.
- `ruff check .`, `ruff format --check .` (1659 файлов) и `mypy src --show-error-codes` (356 файлов) — чисто; YAML обоих workflow разобран, extracted Legendary Poet step проходит `bash -n`.
- F_M13/F_M14 and full mutation certification — **14/14 KILLED**; patch reproduction — 8/8 original-base и 20/20 main-synced файлов byte-identical. Локально симулирована Windows `msvcrt` ветка, но реальный Windows Python runtime остаётся NOT VERIFIED.
- Исторические 33 Ruff замечания в audit-скриптах были исправлены, а не подавлены конфигом; `# noqa: E402` — по установленному в репозитории образцу.
- `repro/OUTPUTS.txt` сохранён как снимок OMEGA II; повторный прогон в исправленном дереве — `repro/OUTPUTS_AFTER_REMEDIATION.txt` (h09 теперь `second process refused` — это и есть регрессионное доказательство).

## 8. Явно не трогали (чтобы дефект не потерялся)

| Дефект | Почему не в этой ветке | Куда передан |
|---|---|---|
| **H17** — `platforms/http.py:314-315`: дефолты `follow_redirects=True, trust_env=True` для **мутаций** | Общий HTTP-слой затрагивает всех провайдеров и все тесты; изменение дефолтов — архитектурное решение, а не локальное исправление. Требует владельца + проверки у AXIOM (общие первопричины). | AXIOM / владелец |
| **H13** (часть Charnock) — `HttpxLiveTransport.post_json` 429 → `raw HTTPStatusError` без `provider_effect` | Charnock — зона CHRONOS | CHRONOS |
| **H13** (расхождение legacy↔rich по 429 retryable) | Не классифицировано как дефект публикации: оба рантайма дадут `confirmed_absent`; менять таксономию effect без владельца — расширение объёма | VERITAS (реестр) / владелец |
| **H10** — `create_all` зависит от порядка импорта (12 vs 13 таблиц) | Не зона FORTIS; требует решения по схеме БД | VERITAS / владелец |
| **H20** — `observed=None` → `unmonitored`, `review_lanes` исключает unmonitored | Наблюдаемость, не зона FORTIS | VERITAS / владелец |
| **H05/H06/H08** — Charnock слот/календарь/widget 1595 | Зона CHRONOS | CHRONOS |

## 9. Владение файлами / координация

- AXIOM (`e84301e6`): H01/H02/H03/H04/H11/H15/H19 + общие первопричины. Patch H09 **передан** FORTIS, дубликата не создавалось.
- VERITAS (`a0915097`): независимая проверка этой ветки; мутационное тестирование новых тестов.
- CHRONOS: владелец Charnock (H05/H06/H07) — патчи переданы, не применены.
- MAIN не обходился; реальных публикаций и provider mutations не выполнялось.
- Ветка локально синхронизирована merge-коммитом `36b76b3005ba1be49cb94876abf58ab555b3340b` с `origin/main@1923ef804a2dcba4016badc1d4ee589225aa02c1` (включая обновления main после #1318); четыре пересекающих диапазон main-файла были не связаны с FORTIS и смёржились автоматически. Обновлённый patch stack независимо воспроизводит 8/8 исходно-базовых и 20/20 main-synced файлов; локальные проверки описаны в §7 и `verify/fortis_current_tree_validation.log`.
- **PR #1315** — https://github.com/FedorMilovanov/video-channel-manager/pull/1315 (base `main`, head `arena/251c92ad-video-channel-manager`). На последнем pre-push наблюдении GitHub PR ещё указывал старый published head `107fdb1a`; его проверки не сертифицируют локальный merge и последующую полную owner-snapshot revalidation. Exact-head hosted CI остаётся NOT VERIFIED до push нового HEAD; merge не выполнять. Реальные публикации и provider mutations не запускались.
- Charnock-патчи `04`/`05` отозваны. В issue #997 опубликована передача владельцу CHRONOS; эталон — VERITAS patch-3 и указатель `patches/06-charnock-receipt-durability.POINTER.md`, а не конкурирующие FORTIS-патчи.

## 10. Команды

```sh
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/vcm-omega-3/verify/fortis_h09_lock.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/vcm-omega-3/verify/fortis_h12_claim.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/vcm-omega-3/verify/fortis_mutation_certification.py
/tmp/vcmvenv/bin/python docs/audits/vcm-omega-3/verify/fortis_patch_reproduction.py
/tmp/vcmvenv/bin/python -m pytest -o addopts="" -q tests/test_vk_flood_control.py tests/test_vk_lock.py \
  tests/test_telegram_dispatch_claim.py tests/test_telegram_multichannel_cli.py \
  tests/test_lordchrist_quote_batch.py tests/test_github_action_pins.py \
  tests/test_workflow_path_closure.py tests/test_legendary_poet_illustrated_quiz.py \
  tests/test_svodka_reconciliation_workflow.py
PYTHONPATH=src /tmp/vcmvenv/bin/python -m pytest --cov=video_channel_manager \
  --cov-report=term-missing --cov-report=json:coverage.json
```
