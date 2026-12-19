# Архив: локальные резервные часы Windows для Charnock V3

> **Истёкший путь; не использовать для V4.** Все V3 даты закончились не позднее 18 декабря 2026 года. Ничего не устанавливать, не регистрировать, не перепривязывать к новому workflow и не запускать через `-Dispatch`. Скрипт намеренно закреплён за старым workflow blob и обязан завершиться отказом на V4. Новые публикации могут идти только после отдельного утверждения V4-календаря через единственный Actions writer и его gates. Этот архив сохранён для аудита прежнего fallback.

## Историческое назначение на момент V3

Issue [#997](https://github.com/FedorMilovanov/video-channel-manager/issues/997) фиксирует систематические поздние GitHub `schedule` runs в ноябре. Поэтому резервный ручной `workflow_dispatch` из [PR #1021](https://github.com/FedorMilovanov/video-channel-manager/pull/1021) (ограниченный в V3 выпусками `10–12`) дополнен **независимыми локальными часами**. Это не новый издатель: локальный скрипт вызывает только существующий owner-only GitHub Actions workflow. Он не знает Telegram/Telegraph токенов и не отправляет сообщения напрямую.

| Выпуск | Статус / утверждённый день V3 (МСК) | Резервные запуски |
|---|---|---|
| №09 | Терминален (`#1630`, 20.11.2026) — исключён (NO REPLAY) | — |
| №11 | Слот 27.11.2026 истёк без перевыпуска — исключён из установки (no catch-up) | — |
| №12 | 01.12.2026 | 12:05, 12:35, 13:05, 13:35 |
| №10 | 18.12.2026 | 12:05, 12:35, 13:05, 13:35 |

Два одноразовых Task Scheduler задания для будущих слотов (с повтором каждые 30 минут в течение 95 минут), никаких бесконечных ежедневных cron и никакого catch-up. Установщик `scripts/install_lordchrist_charnock_windows_backup.ps1` сначала проверяет будущие даты в **read-only** режиме и SHA-256 оригинального скрипта, а затем создаёт задания.

## Контроль и ограничения

`scripts/lordchrist_charnock_external_dispatch.ps1` проверяет текущего GitHub actor `FedorMilovanov`, SHA-256 исторического манифеста, актуальный SHA Git blob workflow `lordchrist-charnock-scheduled-reissue.yml` на `main`, структуру календаря V3 (`charnock-recovery-calendar-v3-20261124.json`), дату и точное окно `12:05–13:59 Europe/Moscow`, наличие непустых `release_approval.rights_receipt` и `release_approval.editorial_receipt` в режиме `-Dispatch`, оригинальную квитанцию в `state/lordchrist-telegram` и отсутствие любого `scheduled_reissue`. `-ProbeAt` разрешён только в режиме без отправки; с `-Dispatch` он запрещён. GitHub workflow сохраняет общий concurrency lock, runtime guards и запрет дублей. №06–08 (schedule-only в V3) и №13 (редакторский HOLD) в этот резерв не входят.

Исторически установщик требовал Windows с часовой зоной `Russian Standard Time`, `pwsh` 7 и ранее авторизованный `gh api user = FedorMilovanov`. Следующие команды — архивная справка, **не выполнять**: V3 слоты истекли.

```powershell
pwsh -NoProfile -File scripts/install_lordchrist_charnock_windows_backup.ps1
pwsh -NoProfile -File scripts/install_lordchrist_charnock_windows_backup.ps1 -Install
pwsh -NoProfile -File scripts/install_lordchrist_charnock_windows_backup.ps1 -Verify
Get-ScheduledTask -TaskName 'Lordchrist-Charnock-Reissue-*' |
  Select-Object TaskName, State
```

Первый вызов — только план, без изменений. Второй использует `Register-ScheduledTask`. Существующие одноимённые задания не перезаписываются. Установка копирует скрипт в `%LOCALAPPDATA%\LordchristCharnockScheduler` и удостоверяет SHA-256. Все команды используют уже существующую авторизацию `gh`, не сохраняют новый токен.

**Ограничение надёжности:** установлен тип входа Windows `Interactive` (наименьшие права). Пользователь Windows должен оставаться вошедшим, ПК должен работать/пробуждаться и иметь интернет. `WakeToRun` не гарантирует срабатывания на любом оборудовании. Сам запрос `workflow_dispatch` **не** доказывает публикацию: для закрытия выпуска требуются новая `scheduled_reissue.state=verified` в защищённом реестре и публичный Telegram readback. После завершения серии — проверить все четыре квитанции и удалить только эти четыре задачи.

**Учётная запись:** Планировщик Windows может отображать вход `DESKTOP-O3FDOA4\Fedor` как просто `Fedor`. Именно поэтому режим `-Verify` сверяет оба эквивалентных написания, а не объявляет установленную задачу ошибочной. Прочие параметры (точное время, число задач, hash, `WakeToRun`, action, `Interactive`, repetition) проверяются строго. Проверка не регистрирует и не меняет задания.
