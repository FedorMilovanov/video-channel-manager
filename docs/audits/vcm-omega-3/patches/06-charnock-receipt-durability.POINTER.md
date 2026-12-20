# Charnock receipt durability — handoff pointer (не патч)

**Статус: FORTIS НЕ применяет и НЕ дублирует.** Зона Charnock — CHRONOS.

## Почему здесь нет патча

FORTIS OMEGA III сначала подготовил два proposed-патча (`04-charnock-receipt-artifact`,
`05-charnock-persist-retry`). Независимая проверка VERITAS (PR #1315, комментарий от
`a0915097`) показала:

- `04` **устарел** относительно `origin/main@aa52647f` (PR #1313 изменил
  `.github/workflows/lordchrist-charnock-scheduled-reissue.yml`): `git apply --check`
  падает на `lordchrist-charnock-scheduled-reissue.yml:177`;
- `05` (авто-rebase при конфликте push) — **конкурирующая реализация** того же исправления
  и, по замечанию VERITAS, менее безопасен: rebase при конкурентной правке того же
  `publication-ledger.json` может скрыть конфликт.

Указание пользователя: «не создавать конкурирующие реализации одинаковых исправлений».
Поэтому оба патча **отозваны**, а не пересобирались.

## Эталонная реализация (не наша)

`arena/a0915097-video-channel-manager` (PR #1314),
`docs/audits/2026-12-19-omega-ii/patches/patch-3-charnock-receipt-durability.diff`

Проверено: применяется к `aa52647f` (`git apply --check` — OK). Содержит

- `always()`-архивацию `.runtime/charnock-receipts` до выхода job;
- сохранение ledger-снимка при сбое push (без rebase, fail-fast + копия);
- готовый тест `tests/test_lordchrist_charnock_receipt_durability.py` с проверкой
  конкурентного push и `returncode == 3`.

## Кому передано

- **CHRONOS** — через issue #997 (комментарий FORTIS + обновление о сносе патчей).
- **VERITAS** — реализация и тест у них; возможно им потребовался анализ
  `persist "prepare"` против `exit 3` из уже закоммиченного ledger.
