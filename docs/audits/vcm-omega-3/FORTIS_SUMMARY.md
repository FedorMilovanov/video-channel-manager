# VCM OMEGA III — FORTIS (`251c92ad`) Production Remediation

**Branch:** `arena/251c92ad-video-channel-manager` (branched from `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`)
**Zone:** VK locks · Windows/POSIX PID safety · concurrency resilience · receipt preservation · safe recovery after an unknown send outcome.
**Принцип:** ноль предположений; каждый пункт — запущенным кодом или цитатой исходника. MERGED/зелёный CI/HTTP 200 — не доказательство.

## 0. Что сделано

| # | Дефект | Действие | Статус |
|---|--------|----------|--------|
| F1 | **H09** — `VkFloodControlGate._mutation_lock` крадёт lock живого процесса по возрасту >30 c | Принят patch, **переданный AXIOM** (`docs/audits/vcm-omega-2/patches/02-…`), применён в `src/`; добавлены 7 тестов | GREEN, 4/4 проверки |
| F2 | **H12** — необратимо зависший dispatch claim | Добавлен lease (`claim.json.meta.json`: pid/started_at/envelope_sha256) в ту же транзакцию + read-only `inspect-claim` с выводом `live_claim` / `stale_claim_proven_dead_holder`; `resend_permitted=false` всегда | GREEN, 3/3 проверки |
| F3 | **H14** — общий concurrency mutex | Изменений **не внесено** (обоснование ниже); добавлен тест, закрепляющий безопасную политику | политика закреплена |
| F4 | **H07** — потеря квитанции Charnock | Патчи подготовлены и проверены на применимость, **не применены** — переданы CHRONOS (координация) | proposed |
| F5 | PID-проба на Windows/POSIX | Переиспользован `platforms/vk/lock._pid_is_running` (Windows-ветка через `OpenProcess`/`GetExitCodeProcess`); добавлен тест live/dead PID + тест делегирования | GREEN |

## 1. F1 — H09: VK flood-control lock

**Первопричина:** `src/video_channel_manager/platforms/vk/flood_control.py` при `age > 30.0` делал `self.lock_path.unlink()` без проверки PID. Два процесса могли одновременно войти в critical section.

**Исправление (patch AXIOM, принят без дублирования):**
- lock-файл становится `"<host> <pid> <nonce>\n"`;
- захват только если host совпал и `_pid_is_running(pid)` доказуемо `False` (legacy-формат `"<pid> <nonce>"` тоже обрабатывается);
- stale lock сначала за quarantine (`os.replace` → `.stale.<uuid>`), затем удаляется — атомарно;
- возраст остаётся лишь грасом для пустого/битого lock-файла, а не основанием для кражи;
- PID-проба — через lazy import `platforms/vk/lock._pid_is_running` (на Windows `os.kill` = `TerminateProcess`, поэтому прямой `os.kill(pid,0)` недопустим).

**Доказательства:** `verify/fortis_h09_lock.py` → 4/4 (`RED` — старый код входит в critical section при живом держателе; `GREEN` — `REFUSED`; оба негативных контроля). Тесты: `tests/test_vk_flood_control.py` (+7), `tests/test_vk_lock.py` (+1).

## 2. F2 — H12: dispatch-claim lease и диагностика

**Первопричина:** `consume_dispatch_claim` коммитил и пушил `claim.json`, но не оставлял свидетельства владельца. Падение runner'а между claim и outcome делало intent необратимо заблокированным: `apply-outcome` требует outcome-файла, а reconcile-workflow тянет artifact, которого нет.

**Исправление (минимальное, без новой архитектуры):**
- в ту же транзакцию добавлен `claim.json.meta.json` (`schema_name/version`, `envelope_sha256`, `pid`, `started_at_utc`, `nonce`);
- инвариант транзакции ужесточён: `changed == sorted([claim, lease])`, содержимое lease сверяется через `git show`;
- orphan-lease (lease без claim) блокирует новый claim;
- новая read-only команда `telegram_multichannel_cli inspect-claim --profile … --release … --ledger … --envelope … [--resolve-pid]` печатает `remote`/`local` отчёты: `claim_present`, `claim_matches_envelope`, `outcome_present`, `lease_matches_envelope`, `claim_pid`, `claim_pid_alive`, `verdict`, `resend_permitted`;
- `resend_permitted` всегда `false`; `send-once` по-прежнему отказывает при наличии claim.

**Граница честности:** этот патч делает зависший claim **диагностируемым** (владелец доказуемо мёртв) и сохраняет fail-closed поведение. Он **не** восстанавливает публикацию автоматически: отправка не может быть повторена без provider readback, а outcome по-прежнему приходит через существующие `apply-outcome`/`recover-outcome`. Автоматическое «до-восстановление» без readback было бы риском дубля.

**Доказательства:** `verify/fortis_h12_claim.py` → 3/3. Тесты: `tests/test_telegram_dispatch_claim.py` (+5), `tests/test_telegram_multichannel_cli.py` (+1).

## 3. F3 — H14: общий concurrency mutex (изменений нет)

Группа `lordchrist-telegram-publisher` — 10 записей (8 workflow-level + 2 job-level), смешивает publisher, reconcile и editorial-approval; `cancel-in-progress: false` везде.

**Почему не меняю:** установка `cancel-in-progress: true` на reconcile/editorial workflow означала бы, что **новый** reconcile отменяет **уже идущий** publisher в той же группе — то есть прерывает провайдерскую мутацию. Это хуже текущей блокировки. Разделение группы сломает single-writer инвариант защищённого state.

**Что сделано:** добавлен регрессионный тест `tests/test_github_action_pins.py::test_lordchrist_publisher_group_never_cancels_an_in_flight_run`, который запрещает `cancel-in-progress: true` в этой группе и пиняет её состав. Операционная разблокировка — через F2 (`inspect-claim`) и существующий reconcile-workflow.

**Остаточный риск:** зависший publisher по-прежнему держит группу. Требует решения владельца (не код).

## 4. F4 — H07: квитанция Charnock (координация с CHRONOS)

Патчи подготовлены и проверены (`git apply --check` — OK), **не применены**:
- `patches/04-charnock-receipt-artifact.proposed.patch` — `always()` upload ledger после send;
- `patches/05-charnock-persist-retry.proposed.patch` — ограниченный retry push с rebase в `persist`.

Основание: пользовательское указание «Исправления Charnock согласуй с CHRONOS. Не создавай параллельный издатель»; AXIOM тоже оставил Charnock нетронутым. Патчи опубликованы в этой ветке и переданы через issue #997.

## 5. Побочное следствие F1 и его устранение (честно)

Принятие F1 добавило ребро импорта `flood_control → lock`, а `lock` тянет `writer` и ещё 8 модулей. Тест `tests/test_workflow_path_closure.py` (и `test_lordchrist_slot_acceptance.py`) это поймал: 4 workflow не наблюдали новый closure. Исправлено по установленному в репозитории паттерну (#1296/#1298 — «cover import closure in workflow paths filters»): добавлены 9 модулей в `paths:` у `slot-watch-acceptance.yml`, `lordchrist-shorts-quality.yml`, `svodka-custom-emoji-harvest.yml`, `svodka-rollout-candidate.yml`; в `svodka-custom-emoji-harvest.yml` добавлены ещё `domain/enums.py` и `domain/models.py` (затянуты новым ребром). Полный набор зелёный: **7393 passed, 5 skipped**.

## 6. Воспроизводимость и границы

- RED в обоих verifier'ах воспроизводится **из коммита базы ветки `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`** (не из `HEAD`), поэтому проверка не деградирует после применения исправления.
- Патчи `patches/01…03` — это буквальный `git diff 0fd98ad…` по изменённым путям; применение всех трёх к чистой базе даёт побайтово те же файлы (проверено в отдельном worktree).
- `ruff check .` и `ruff format --check .` — чисто (33 замечания в audit-скриптах исправлены, а не подавлены конфигом; `# noqa: E402` — по установленному в репозитории образцу).
- `scripts/coverage_ratchet.py` — чисто: 354 модуля на или выше записанных порогов, total 90.74%. Новый код сначала уронил два модуля ниже их порога 90.00 (`flood_control` 89.63 %, `telegram_dispatch_claim` 89.04 %) — добавлены 13 тестов защитных веток (итог 98.52 % и 93.15 %). Пороги в `docs/operations/coverage-ratchet.json` **не понижались**.
- `repro/OUTPUTS.txt` сохранён как снимок OMEGA II; повторный прогон в исправленном дереве — `repro/OUTPUTS_AFTER_REMEDIATION.txt` (h09 теперь `second process refused` — это и есть регрессионное доказательство).

## 7. Явно не трогали (чтобы дефект не потерялся)

| Дефект | Почему не в этой ветке | Куда передан |
|---|---|---|
| **H17** — `platforms/http.py:314-315`: дефолты `follow_redirects=True, trust_env=True` для **мутаций** | Общий HTTP-слой затрагивает всех провайдеров и все тесты; изменение дефолтов — архитектурное решение, а не локальное исправление. Требует владельца + проверки у AXIOM (общие первопричины). | AXIOM / владелец |
| **H13** (часть Charnock) — `HttpxLiveTransport.post_json` 429 → `raw HTTPStatusError` без `provider_effect` | Charnock — зона CHRONOS | CHRONOS |
| **H13** (расхождение legacy↔rich по 429 retryable) | Не классифицировано как дефект публикации: оба рантайма дадут `confirmed_absent`; менять таксономию effect без владельца — расширение объёма | VERITAS (реестр) / владелец |
| **H10** — `create_all` зависит от порядка импорта (12 vs 13 таблиц) | Не зона FORTIS; требует решения по схеме БД | VERITAS / владелец |
| **H20** — `observed=None` → `unmonitored`, `review_lanes` исключает unmonitored | Наблюдаемость, не зона FORTIS | VERITAS / владелец |
| **H05/H06/H08** — Charnock слот/календарь/widget 1595 | Зона CHRONOS | CHRONOS |

## 8. Владение файлами / координация

- AXIOM (`e84301e6`): H01/H02/H03/H04/H11/H15/H19 + общие первопричины. Patch H09 **передан** FORTIS, дубликата не создавалось.
- VERITAS (`a0915097`): независимая проверка этой ветки; мутационное тестирование новых тестов.
- CHRONOS: владелец Charnock (H05/H06/H07) — патчи переданы, не применены.
- MAIN не обходился; реальных публикаций и provider mutations не выполнялось.
- **PR #1315** — https://github.com/FedorMilovanov/video-channel-manager/pull/1315 (base `main`, head `arena/251c92ad-video-channel-manager`).
- **CI зелёный на `bbc5b52c`** (run `50548625132`): `Early lint and scope`, `quality (3.11/3.12/3.13)`, `PowerShell Linux 7 / Windows 5.1 / Windows 7`, `gitleaks`, `milovi-gap-read`, `permanent-feed-contract`, `harvest`, `local-delivery`, `provider-inert-quality`, `build-review-artifact` — все `pass`.
- Charnock-хендофф опубликован в issue #997 (комментарий с двумя proposed-патчами).

## 9. Команды

```sh
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/vcm-omega-3/verify/fortis_h09_lock.py
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/vcm-omega-3/verify/fortis_h12_claim.py
/tmp/vcmvenv/bin/python -m pytest -o addopts="" -q tests/test_vk_flood_control.py tests/test_vk_lock.py \
  tests/test_telegram_dispatch_claim.py tests/test_telegram_multichannel_cli.py \
  tests/test_github_action_pins.py tests/test_workflow_path_closure.py
```
