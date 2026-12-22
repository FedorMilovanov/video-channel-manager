# VCM OMEGA II — артефакты аудита (2026-12-19)

Базовый HEAD: `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f` (= `origin/main` на момент старта).
Ветка: `arena/251c92ad-video-channel-manager`.

| Файл | Назначение |
|------|-----------|
| `REPORT.md` | Отчёт: матрица H01–H20, реестры, новые классы N1–N5, патчи, критичность, порядок интеграции, сводка рантаймов H13 (§10), рекомендация H14 (§11), недоступные области |
| `findings.json` | Машиночитаемая матрица H01–H20 + N1–N5 + патчи + регрессия |
| `repro/*.py` | Воспроизводимые сценарии (`h04`, `h08`, `h09`, `h10`, `h12`, `h13_runtime_matrix`, `h16`, `h19`, `h20`) |
| `repro/OUTPUTS.txt` | Сохранённый вывод всех проб (фактические результаты запуска) |
| `patches/*.patch` | Патчи (unified diff, применяются к `0fd98ad`; в дерево НЕ применены) |
| `patches/red_green.py` | RED/GREEN/NEGATIVE CONTROL по патчам → 12/12 PASS |
| `patches/red_green_output.txt` | Сохранённый вывод контрольных проверок |
| `patches/_work/` | Патченые копии файлов для GREEN-фазы |

Запуск (интерпретатор аудита `/tmp/vcmvenv/bin/python`, `PYTHONPATH=src`):

```sh
PYTHONPATH=src /tmp/vcmvenv/bin/python docs/audits/2026-12-19-vcm-omega-ii/patches/red_green.py
```
