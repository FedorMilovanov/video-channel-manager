# VCM OMEGA III — FORTIS (`251c92ad`) Production Remediation

**Branch:** `arena/251c92ad-video-channel-manager` (branched from `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`; original sync included VERITAS PR #1314, AXIOM PR #1316, quote-batch PR #1317 and owner-authorized content PR #1318; PR #1315 was later merged as `0e57a851`; follow-up base is `origin/main@68f77151` after PR #1321; VK source/test/cert commit `7500a6dc4fdb6dcbc6d25e7f39e042e5f42ae681` from PR #1323 is in main merge `d55e95947e820a6c51e73d3a1c6d868015cd7ffa`; audit-evidence commit `87fdc16bafe274f2d710f855d3d9b8daef2db688` was pushed afterward and remains only on this topic branch)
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
- lock acquisition, stale recovery и release сериализуются process-local mutex + постоянным OS-advisory sidecar на **весь срок жизни `_mutation_lock`**; guard использует общие `_try_acquire_os_lock` / `_release_os_lock` из `platforms/vk/lock` и сохраняет исторический суффикс `.reclaim`. Перед quarantine и после `os.replace` сверяется полный snapshot (`device/inode/mtime_ns/size/payload`) и PID перепроверяется; изменённый owner восстанавливается через hard link только если исходный pathname свободен, новый путь владельца не перезаписывается. Release проверяет inode, host, PID и nonce. Sidecar намеренно не удаляется, иначе unlink locked inode мог бы разделить ожидающих по разным inode; kernel снимает блокировку при завершении процесса;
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

- RED в обоих verifier'ах воспроизводится **из коммита исходной базы ветки `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`** (не из HEAD), поэтому исходное доказательство не деградирует после применения исправления.
- Исторический patch-reproduction checkpoint (`verify/fortis_patch_reproduction.py`) охватывал 8/8 исходно-базовых и 20/20 main-synced путей; он относится к раннему FORTIS snapshot, не к follow-up диффу ниже.
- **Текущий follow-up snapshot:** PR #1323, code commit `7500a6dc4fdb6dcbc6d25e7f39e042e5f42ae681`, parent/base `origin/main@68f77151dc63b135ffce64fa9d9f27e2cd798d0b` (merge PR #1321). Diff code commit относительно базы ограничен тремя файлами: `flood_control.py`, `test_vk_flood_control.py`, `fortis_mutation_certification.py`.
- На дереве code commit: целевой VK lock suite — **70 passed**; полный suite — **7700 passed, 5 skipped, 27 subtests**; coverage **90.739490% (53745/59230)**. Coverage ratchet подтвердил **356/356 модулей** на/выше неизменённых порогов; `flood_control.py` — **94.791667%**. `docs/operations/coverage-ratchet.json` не менялся.
- H09 — **4/4**, H12 — **3/3**, mutation certification — **14/14 mutants killed**; сертификационный скрипт подтвердил byte-identical восстановление наблюдаемых файлов.
- Mypy для `flood_control.py`, Ruff check, Ruff format check для трёх изменённых файлов и `git diff --check` — прошли. Локальный полный suite запускался на Python 3.11 с Playwright/Pillow не установленными (5 ожидаемых skips), без изменения coverage floors.
- **Hosted checks на исходном exact code head `7500a6dc…`: 14/14 SUCCESS** на PR #1323; в том числе quality 3.11/3.12/3.13, PowerShell Linux 7 и Windows 5.1/7, secret scan и связанные quality/delivery workflows. Это точный исходный коммит с тремя проверенными code/test/cert файлами. CI не заменяет проверку реального Python runtime под Windows: локально `msvcrt`-ветка симулирована, настоящий Windows Python runtime не запускался.
- Реальные публикации и VK/Telegram provider mutations не выполнялись; проверки — локальные fixtures/mocks и hosted quality checks.
- Исторические 33 Ruff замечания в audit-скриптах были исправлены, а не подавлены конфигом; `# noqa: E402` — по установленному в репозитории образцу.
- `repro/OUTPUTS.txt` сохранён как снимок OMEGA II; повторный прогон в исправленном дереве — `repro/OUTPUTS_AFTER_REMEDIATION.txt` (H09 теперь `second process refused` — регрессионное доказательство).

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
- Первоначальная FORTIS main-sync и patch-reproduction запись выше относится к историческому snapshot до merge PR #1321 и не считается проверкой follow-up.
- **PR #1315** — https://github.com/FedorMilovanov/video-channel-manager/pull/1315 — был MERGED (`0e57a851131b6812dc66d23ff8d5cfee0eb10a9e`); его CI относится к опубликованному тогда head и не сертифицирует последующую правку.
- **Follow-up PR #1323** — https://github.com/FedorMilovanov/video-channel-manager/pull/1323, base `main@68f77151dc63b135ffce64fa9d9f27e2cd798d0b`, VK source/test/cert commit `7500a6dc4fdb6dcbc6d25e7f39e042e5f42ae681`. На этом точном кодовом коммите hosted checks прошли **14/14**; GitHub сейчас показывает PR как MERGED в `d55e95947e820a6c51e73d3a1c6d868015cd7ffa` (merged by `FedorMilovanov`, 2026-12-20T11:36:18Z). Агент не запускал команду merge. Audit-evidence commit `87fdc16bafe274f2d710f855d3d9b8daef2db688` был создан в 11:37:52Z — уже после merge — поэтому три обновлённых audit-файла не вошли в `main` и остались в topic-ветке. Для этих документов отдельно открыт PR #1324 (documentation-only); его не мержили. Revert или повторное открытие PR #1323 не выполнялись. Реальные публикации и provider mutations не запускались.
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
