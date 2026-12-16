# EVAL — оценка рекомендаций

Методика: `scripts/eval_recs.py`, офлайн, БД — копия реальной. Протокол A (full-catalog): пользователи с `rtime_last_played > 0`, тест — последние 20% сыгранных игр (5–50), алгоритм ранжирует весь каталог. Протокол B (sampled negatives): fallback-сортировка по `playtime_forever`, на каждый тестовый appid — 1 позитив + 99 негативов вне библиотеки. Recall@12/NDCG@12 — бинарная релевантность; покрытие — доля каталога, попавшая в рекомендации; разнообразие — 1 − средний Jaccard топ-5 тегов внутри top-12; доля купленных в протоколе B считается без удержанного позитива. С 2026-12-10 `v1` — единственный ранкер (формула: IDF-профиль, MMR, качество, цена, content-gate top-50 с catalog-prior α=0,5); модель `v2` удалена, поэтому в старых секциях ниже остались исторические метрики `v2`.

> **Ограничение данных (2026-11-29).** В `usergame` 22 библиотеки с ≥20 играми, но `rtime_last_played > 0` только у одной: Steam не отдаёт поле для остальных профилей (приватные «game details»), пересинхронизация 2026-11-29 это подтвердила — `playtime_forever` и `playtime_2weeks` приходят, `rtime_last_played` отсутствует. Поэтому протокол A даёт 1 пользователя и нулевые метрики, а протокол B использует fallback по плейтайму и 20 пользователей. Для сравнения версий используется протокол B.

## 2026-11-29 21:04 — baseline (исходный ранкер)

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 15.8 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0012 | 0.998 | 0.000 | 0.083 |
| `popularity` | 0.000 | 0.000 | 0.0012 | 0.902 | 0.000 | 0.000 |
| `current` | 0.000 | 0.000 | 0.0012 | 0.735 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.105 | 0.043 | 0.996 | 0.000 | 0.002 |
| `popularity` | 0.889 | 0.712 | 0.970 | 0.000 | 0.001 |
| `current` | 0.709 | 0.432 | 0.936 | 0.000 | 0.003 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `current` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.913 | 10 |
| `sampled` | `user_02` | `current` | 10 | 0.700 | 0.324 | 7 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.455 | 8 |
| `sampled` | `user_03` | `current` | 10 | 0.600 | 0.452 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `current` | 10 | 0.300 | 0.177 | 3 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.702 | 9 |
| `sampled` | `user_05` | `current` | 10 | 0.600 | 0.334 | 6 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.652 | 10 |
| `sampled` | `user_06` | `current` | 10 | 0.900 | 0.447 | 9 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.100 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.688 | 9 |
| `sampled` | `user_07` | `current` | 10 | 0.500 | 0.267 | 5 |
| `sampled` | `user_08` | `random` | 10 | 0.300 | 0.089 | 3 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.703 | 9 |
| `sampled` | `user_08` | `current` | 10 | 0.900 | 0.605 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.033 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.893 | 10 |
| `sampled` | `user_09` | `current` | 10 | 0.800 | 0.331 | 8 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.800 | 0.726 | 8 |
| `sampled` | `user_10` | `current` | 10 | 0.700 | 0.374 | 7 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.932 | 10 |
| `sampled` | `user_11` | `current` | 10 | 0.900 | 0.721 | 9 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.043 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.604 | 10 |
| `sampled` | `user_01` | `current` | 10 | 0.900 | 0.559 | 9 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.832 | 10 |
| `sampled` | `user_12` | `current` | 10 | 0.800 | 0.556 | 8 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.719 | 9 |
| `sampled` | `user_13` | `current` | 10 | 0.500 | 0.335 | 5 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.810 | 10 |
| `sampled` | `user_14` | `current` | 10 | 0.800 | 0.481 | 8 |
| `sampled` | `user_15` | `random` | 10 | 0.200 | 0.056 | 2 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.615 | 8 |
| `sampled` | `user_15` | `current` | 10 | 0.500 | 0.219 | 5 |
| `sampled` | `user_16` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.856 | 10 |
| `sampled` | `user_16` | `current` | 10 | 0.900 | 0.482 | 9 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.800 | 0.750 | 8 |
| `sampled` | `user_17` | `current` | 10 | 0.900 | 0.669 | 9 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `current` | 10 | 0.700 | 0.539 | 7 |
| `sampled` | `user_19` | `random` | 10 | 0.200 | 0.076 | 2 |
| `sampled` | `user_19` | `popularity` | 10 | 0.500 | 0.261 | 5 |
| `sampled` | `user_19` | `current` | 10 | 0.500 | 0.234 | 5 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.569 | 7 |
| `sampled` | `user_20` | `current` | 9 | 0.778 | 0.542 | 7 |

## 2026-11-30 21:00 — первая версия ранкера v1

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 14.1 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0012 | 0.998 | 0.000 | 0.083 |
| `popularity` | 0.000 | 0.000 | 0.0012 | 0.902 | 0.000 | 0.000 |
| `current` | 0.000 | 0.000 | 0.0012 | 0.897 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.105 | 0.043 | 0.996 | 0.000 | 0.002 |
| `popularity` | 0.889 | 0.712 | 0.970 | 0.000 | 0.001 |
| `current` | 0.739 | 0.489 | 0.950 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `current` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.913 | 10 |
| `sampled` | `user_02` | `current` | 10 | 0.800 | 0.530 | 8 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.455 | 8 |
| `sampled` | `user_03` | `current` | 10 | 0.600 | 0.443 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `current` | 10 | 0.300 | 0.178 | 3 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.702 | 9 |
| `sampled` | `user_05` | `current` | 10 | 0.700 | 0.426 | 7 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.652 | 10 |
| `sampled` | `user_06` | `current` | 10 | 1.000 | 0.611 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.100 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.688 | 9 |
| `sampled` | `user_07` | `current` | 10 | 0.600 | 0.347 | 6 |
| `sampled` | `user_08` | `random` | 10 | 0.300 | 0.089 | 3 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.703 | 9 |
| `sampled` | `user_08` | `current` | 10 | 0.900 | 0.606 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.033 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.893 | 10 |
| `sampled` | `user_09` | `current` | 10 | 0.800 | 0.367 | 8 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.800 | 0.726 | 8 |
| `sampled` | `user_10` | `current` | 10 | 0.800 | 0.612 | 8 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.932 | 10 |
| `sampled` | `user_11` | `current` | 10 | 0.900 | 0.651 | 9 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.043 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.604 | 10 |
| `sampled` | `user_01` | `current` | 10 | 0.900 | 0.547 | 9 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.832 | 10 |
| `sampled` | `user_12` | `current` | 10 | 0.800 | 0.629 | 8 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.719 | 9 |
| `sampled` | `user_13` | `current` | 10 | 0.600 | 0.410 | 6 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.810 | 10 |
| `sampled` | `user_14` | `current` | 10 | 0.800 | 0.527 | 8 |
| `sampled` | `user_15` | `random` | 10 | 0.200 | 0.056 | 2 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.615 | 8 |
| `sampled` | `user_15` | `current` | 10 | 0.700 | 0.335 | 7 |
| `sampled` | `user_16` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.856 | 10 |
| `sampled` | `user_16` | `current` | 10 | 0.900 | 0.618 | 9 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.800 | 0.750 | 8 |
| `sampled` | `user_17` | `current` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `current` | 10 | 0.700 | 0.501 | 7 |
| `sampled` | `user_19` | `random` | 10 | 0.200 | 0.076 | 2 |
| `sampled` | `user_19` | `popularity` | 10 | 0.500 | 0.261 | 5 |
| `sampled` | `user_19` | `current` | 10 | 0.400 | 0.263 | 4 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.569 | 7 |
| `sampled` | `user_20` | `current` | 9 | 0.778 | 0.544 | 7 |

## 2026-11-30 21:31 — эксперимент v2 (SVD+LR)

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 24.3 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0012 | 0.998 | 0.000 | 0.083 |
| `popularity` | 0.000 | 0.000 | 0.0012 | 0.902 | 0.000 | 0.000 |
| `current` | 0.000 | 0.000 | 0.0012 | 0.897 | 0.000 | 0.000 |
| `v2` | 0.000 | 0.000 | 0.0012 | 0.975 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.105 | 0.043 | 0.996 | 0.000 | 0.002 |
| `popularity` | 0.889 | 0.712 | 0.970 | 0.000 | 0.001 |
| `current` | 0.739 | 0.489 | 0.950 | 0.000 | 0.000 |
| `v2` | 0.894 | 0.747 | 0.973 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `current` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `v2` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.913 | 10 |
| `sampled` | `user_02` | `current` | 10 | 0.800 | 0.530 | 8 |
| `sampled` | `user_02` | `v2` | 10 | 1.000 | 0.926 | 10 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.455 | 8 |
| `sampled` | `user_03` | `current` | 10 | 0.600 | 0.443 | 6 |
| `sampled` | `user_03` | `v2` | 10 | 0.600 | 0.429 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `current` | 10 | 0.300 | 0.178 | 3 |
| `sampled` | `user_04` | `v2` | 10 | 1.000 | 0.906 | 10 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.702 | 9 |
| `sampled` | `user_05` | `current` | 10 | 0.700 | 0.426 | 7 |
| `sampled` | `user_05` | `v2` | 10 | 0.900 | 0.752 | 9 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.652 | 10 |
| `sampled` | `user_06` | `current` | 10 | 1.000 | 0.611 | 10 |
| `sampled` | `user_06` | `v2` | 10 | 1.000 | 0.808 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.100 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.688 | 9 |
| `sampled` | `user_07` | `current` | 10 | 0.600 | 0.347 | 6 |
| `sampled` | `user_07` | `v2` | 10 | 0.800 | 0.602 | 8 |
| `sampled` | `user_08` | `random` | 10 | 0.300 | 0.089 | 3 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.703 | 9 |
| `sampled` | `user_08` | `current` | 10 | 0.900 | 0.606 | 9 |
| `sampled` | `user_08` | `v2` | 10 | 0.900 | 0.813 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.033 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.893 | 10 |
| `sampled` | `user_09` | `current` | 10 | 0.800 | 0.367 | 8 |
| `sampled` | `user_09` | `v2` | 10 | 1.000 | 0.876 | 10 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.800 | 0.726 | 8 |
| `sampled` | `user_10` | `current` | 10 | 0.800 | 0.612 | 8 |
| `sampled` | `user_10` | `v2` | 10 | 0.900 | 0.733 | 9 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.932 | 10 |
| `sampled` | `user_11` | `current` | 10 | 0.900 | 0.651 | 9 |
| `sampled` | `user_11` | `v2` | 10 | 1.000 | 1.000 | 10 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.043 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.604 | 10 |
| `sampled` | `user_01` | `current` | 10 | 0.900 | 0.547 | 9 |
| `sampled` | `user_01` | `v2` | 10 | 1.000 | 0.799 | 10 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.832 | 10 |
| `sampled` | `user_12` | `current` | 10 | 0.800 | 0.629 | 8 |
| `sampled` | `user_12` | `v2` | 10 | 0.900 | 0.806 | 9 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.719 | 9 |
| `sampled` | `user_13` | `current` | 10 | 0.600 | 0.410 | 6 |
| `sampled` | `user_13` | `v2` | 10 | 0.900 | 0.736 | 9 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.810 | 10 |
| `sampled` | `user_14` | `current` | 10 | 0.800 | 0.527 | 8 |
| `sampled` | `user_14` | `v2` | 10 | 1.000 | 0.876 | 10 |
| `sampled` | `user_15` | `random` | 10 | 0.200 | 0.056 | 2 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.615 | 8 |
| `sampled` | `user_15` | `current` | 10 | 0.700 | 0.335 | 7 |
| `sampled` | `user_15` | `v2` | 10 | 0.800 | 0.595 | 8 |
| `sampled` | `user_16` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.856 | 10 |
| `sampled` | `user_16` | `current` | 10 | 0.900 | 0.618 | 9 |
| `sampled` | `user_16` | `v2` | 10 | 1.000 | 0.880 | 10 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.800 | 0.750 | 8 |
| `sampled` | `user_17` | `current` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_17` | `v2` | 10 | 0.900 | 0.843 | 9 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `current` | 10 | 0.700 | 0.501 | 7 |
| `sampled` | `user_18` | `v2` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_19` | `random` | 10 | 0.200 | 0.076 | 2 |
| `sampled` | `user_19` | `popularity` | 10 | 0.500 | 0.261 | 5 |
| `sampled` | `user_19` | `current` | 10 | 0.400 | 0.263 | 4 |
| `sampled` | `user_19` | `v2` | 10 | 0.600 | 0.308 | 6 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.569 | 7 |
| `sampled` | `user_20` | `current` | 9 | 0.778 | 0.544 | 7 |
| `sampled` | `user_20` | `v2` | 9 | 0.889 | 0.608 | 8 |

## 2026-12-06 17:19 — финальный вариант v2 (SVD+LR)

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 26.0 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0012 | 0.998 | 0.000 | 0.083 |
| `popularity` | 0.000 | 0.000 | 0.0012 | 0.902 | 0.000 | 0.000 |
| `current` | 0.000 | 0.000 | 0.0012 | 0.897 | 0.000 | 0.000 |
| `v2` | 0.000 | 0.000 | 0.0012 | 0.971 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.105 | 0.043 | 0.996 | 0.000 | 0.002 |
| `popularity` | 0.889 | 0.712 | 0.970 | 0.000 | 0.001 |
| `current` | 0.739 | 0.489 | 0.950 | 0.000 | 0.000 |
| `v2` | 0.894 | 0.747 | 0.977 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `current` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `v2` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.913 | 10 |
| `sampled` | `user_02` | `current` | 10 | 0.800 | 0.530 | 8 |
| `sampled` | `user_02` | `v2` | 10 | 1.000 | 0.926 | 10 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.455 | 8 |
| `sampled` | `user_03` | `current` | 10 | 0.600 | 0.443 | 6 |
| `sampled` | `user_03` | `v2` | 10 | 0.600 | 0.429 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `current` | 10 | 0.300 | 0.178 | 3 |
| `sampled` | `user_04` | `v2` | 10 | 1.000 | 0.906 | 10 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.702 | 9 |
| `sampled` | `user_05` | `current` | 10 | 0.700 | 0.426 | 7 |
| `sampled` | `user_05` | `v2` | 10 | 0.900 | 0.752 | 9 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.652 | 10 |
| `sampled` | `user_06` | `current` | 10 | 1.000 | 0.611 | 10 |
| `sampled` | `user_06` | `v2` | 10 | 1.000 | 0.808 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.100 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.688 | 9 |
| `sampled` | `user_07` | `current` | 10 | 0.600 | 0.347 | 6 |
| `sampled` | `user_07` | `v2` | 10 | 0.800 | 0.602 | 8 |
| `sampled` | `user_08` | `random` | 10 | 0.300 | 0.089 | 3 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.703 | 9 |
| `sampled` | `user_08` | `current` | 10 | 0.900 | 0.606 | 9 |
| `sampled` | `user_08` | `v2` | 10 | 0.900 | 0.813 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.033 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.893 | 10 |
| `sampled` | `user_09` | `current` | 10 | 0.800 | 0.367 | 8 |
| `sampled` | `user_09` | `v2` | 10 | 1.000 | 0.876 | 10 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.800 | 0.726 | 8 |
| `sampled` | `user_10` | `current` | 10 | 0.800 | 0.612 | 8 |
| `sampled` | `user_10` | `v2` | 10 | 0.900 | 0.733 | 9 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.932 | 10 |
| `sampled` | `user_11` | `current` | 10 | 0.900 | 0.651 | 9 |
| `sampled` | `user_11` | `v2` | 10 | 1.000 | 1.000 | 10 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.043 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.604 | 10 |
| `sampled` | `user_01` | `current` | 10 | 0.900 | 0.547 | 9 |
| `sampled` | `user_01` | `v2` | 10 | 1.000 | 0.799 | 10 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.832 | 10 |
| `sampled` | `user_12` | `current` | 10 | 0.800 | 0.629 | 8 |
| `sampled` | `user_12` | `v2` | 10 | 0.900 | 0.806 | 9 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.719 | 9 |
| `sampled` | `user_13` | `current` | 10 | 0.600 | 0.410 | 6 |
| `sampled` | `user_13` | `v2` | 10 | 0.900 | 0.736 | 9 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.810 | 10 |
| `sampled` | `user_14` | `current` | 10 | 0.800 | 0.527 | 8 |
| `sampled` | `user_14` | `v2` | 10 | 1.000 | 0.876 | 10 |
| `sampled` | `user_15` | `random` | 10 | 0.200 | 0.056 | 2 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.615 | 8 |
| `sampled` | `user_15` | `current` | 10 | 0.700 | 0.335 | 7 |
| `sampled` | `user_15` | `v2` | 10 | 0.800 | 0.595 | 8 |
| `sampled` | `user_16` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.856 | 10 |
| `sampled` | `user_16` | `current` | 10 | 0.900 | 0.618 | 9 |
| `sampled` | `user_16` | `v2` | 10 | 1.000 | 0.880 | 10 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.800 | 0.750 | 8 |
| `sampled` | `user_17` | `current` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_17` | `v2` | 10 | 0.900 | 0.843 | 9 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `current` | 10 | 0.700 | 0.501 | 7 |
| `sampled` | `user_18` | `v2` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_19` | `random` | 10 | 0.200 | 0.076 | 2 |
| `sampled` | `user_19` | `popularity` | 10 | 0.500 | 0.261 | 5 |
| `sampled` | `user_19` | `current` | 10 | 0.400 | 0.263 | 4 |
| `sampled` | `user_19` | `v2` | 10 | 0.600 | 0.308 | 6 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.569 | 7 |
| `sampled` | `user_20` | `current` | 9 | 0.778 | 0.544 | 7 |
| `sampled` | `user_20` | `v2` | 9 | 0.889 | 0.608 | 8 |

### Итог по модели v2

- `v2` против `v1`: Recall@12 0,894 против 0,739; NDCG@12 **0,747 против 0,489**; разнообразие **0,977 против 0,950**; купленных и мусора — 0.
- Исследовательский слот (шаг 6) не изменил Recall/NDCG и поднял разнообразие 0,973 → 0,977, поэтому включён по умолчанию (`RECS_EXPLORE=0` отключает).
- `v2` обошёл `popularity` по NDCG (0,747 против 0,712), по Recall — на уровне (0,894 против 0,889). Разрыв с `popularity` по NDCG сокращён.
- Протокол A по-прежнему неинформативен: 1 пользователь, нулевые метрики.

## 2026-12-10 08:14 — формульный ранкер v1 (модель v2 удалена)

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 14.3 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0011 | 1.000 | 0.000 | 0.000 |
| `popularity` | 0.000 | 0.000 | 0.0011 | 0.902 | 0.000 | 0.000 |
| `v1` | 0.000 | 0.000 | 0.0011 | 0.897 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.110 | 0.042 | 0.997 | 0.000 | 0.005 |
| `popularity` | 0.904 | 0.728 | 0.971 | 0.000 | 0.000 |
| `v1` | 0.759 | 0.493 | 0.949 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `v1` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.100 | 0.050 | 1 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.950 | 10 |
| `sampled` | `user_02` | `v1` | 10 | 0.900 | 0.587 | 9 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.510 | 8 |
| `sampled` | `user_03` | `v1` | 10 | 0.600 | 0.495 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `v1` | 10 | 0.600 | 0.271 | 6 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.762 | 9 |
| `sampled` | `user_05` | `v1` | 10 | 0.800 | 0.478 | 8 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.619 | 10 |
| `sampled` | `user_06` | `v1` | 10 | 1.000 | 0.641 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.624 | 9 |
| `sampled` | `user_07` | `v1` | 10 | 0.600 | 0.356 | 6 |
| `sampled` | `user_08` | `random` | 10 | 0.200 | 0.058 | 2 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.749 | 9 |
| `sampled` | `user_08` | `v1` | 10 | 0.900 | 0.614 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.032 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.865 | 10 |
| `sampled` | `user_09` | `v1` | 10 | 0.700 | 0.322 | 7 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.900 | 0.793 | 9 |
| `sampled` | `user_10` | `v1` | 10 | 0.800 | 0.610 | 8 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.027 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.933 | 10 |
| `sampled` | `user_11` | `v1` | 10 | 1.000 | 0.643 | 10 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.028 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.653 | 10 |
| `sampled` | `user_01` | `v1` | 10 | 0.800 | 0.524 | 8 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.691 | 10 |
| `sampled` | `user_12` | `v1` | 10 | 0.800 | 0.595 | 8 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.061 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.756 | 9 |
| `sampled` | `user_13` | `v1` | 10 | 0.600 | 0.462 | 6 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.833 | 10 |
| `sampled` | `user_14` | `v1` | 10 | 0.800 | 0.458 | 8 |
| `sampled` | `user_15` | `random` | 10 | 0.100 | 0.028 | 1 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_15` | `v1` | 10 | 0.600 | 0.373 | 6 |
| `sampled` | `user_16` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.886 | 10 |
| `sampled` | `user_16` | `v1` | 10 | 0.800 | 0.535 | 8 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.900 | 0.829 | 9 |
| `sampled` | `user_17` | `v1` | 10 | 0.900 | 0.620 | 9 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `v1` | 10 | 0.700 | 0.508 | 7 |
| `sampled` | `user_19` | `random` | 10 | 0.300 | 0.133 | 3 |
| `sampled` | `user_19` | `popularity` | 10 | 0.600 | 0.349 | 6 |
| `sampled` | `user_19` | `v1` | 10 | 0.400 | 0.234 | 4 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.542 | 7 |
| `sampled` | `user_20` | `v1` | 9 | 0.889 | 0.537 | 8 |

## 2026-12-10 08:17 — v1: франшиза по названию

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 15.4 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0011 | 0.998 | 0.000 | 0.000 |
| `popularity` | 0.000 | 0.000 | 0.0011 | 0.902 | 0.000 | 0.000 |
| `v1` | 0.000 | 0.000 | 0.0011 | 0.915 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.110 | 0.042 | 0.997 | 0.000 | 0.005 |
| `popularity` | 0.904 | 0.727 | 0.970 | 0.000 | 0.000 |
| `v1` | 0.759 | 0.495 | 0.949 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `v1` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.100 | 0.050 | 1 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.950 | 10 |
| `sampled` | `user_02` | `v1` | 10 | 0.900 | 0.587 | 9 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.510 | 8 |
| `sampled` | `user_03` | `v1` | 10 | 0.600 | 0.495 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `v1` | 10 | 0.600 | 0.271 | 6 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.762 | 9 |
| `sampled` | `user_05` | `v1` | 10 | 0.800 | 0.478 | 8 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.619 | 10 |
| `sampled` | `user_06` | `v1` | 10 | 1.000 | 0.641 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.624 | 9 |
| `sampled` | `user_07` | `v1` | 10 | 0.600 | 0.356 | 6 |
| `sampled` | `user_08` | `random` | 10 | 0.200 | 0.058 | 2 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.749 | 9 |
| `sampled` | `user_08` | `v1` | 10 | 0.900 | 0.614 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.032 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.865 | 10 |
| `sampled` | `user_09` | `v1` | 10 | 0.700 | 0.322 | 7 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.900 | 0.793 | 9 |
| `sampled` | `user_10` | `v1` | 10 | 0.800 | 0.610 | 8 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.027 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.933 | 10 |
| `sampled` | `user_11` | `v1` | 10 | 1.000 | 0.643 | 10 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.637 | 10 |
| `sampled` | `user_01` | `v1` | 10 | 0.800 | 0.570 | 8 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.691 | 10 |
| `sampled` | `user_12` | `v1` | 10 | 0.800 | 0.595 | 8 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.061 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.756 | 9 |
| `sampled` | `user_13` | `v1` | 10 | 0.600 | 0.462 | 6 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.833 | 10 |
| `sampled` | `user_14` | `v1` | 10 | 0.800 | 0.458 | 8 |
| `sampled` | `user_15` | `random` | 10 | 0.100 | 0.028 | 1 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_15` | `v1` | 10 | 0.600 | 0.373 | 6 |
| `sampled` | `user_16` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.886 | 10 |
| `sampled` | `user_16` | `v1` | 10 | 0.800 | 0.535 | 8 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.900 | 0.829 | 9 |
| `sampled` | `user_17` | `v1` | 10 | 0.900 | 0.620 | 9 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `v1` | 10 | 0.700 | 0.508 | 7 |
| `sampled` | `user_19` | `random` | 10 | 0.300 | 0.133 | 3 |
| `sampled` | `user_19` | `popularity` | 10 | 0.600 | 0.349 | 6 |
| `sampled` | `user_19` | `v1` | 10 | 0.400 | 0.234 | 4 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.542 | 7 |
| `sampled` | `user_20` | `v1` | 9 | 0.889 | 0.537 | 8 |

## 2026-12-10 08:21 — v1: отклонённый вариант (счёт выбранных франшиз)

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 15.6 с.
- Отклонено: выбранные игры считались каждой за отдельный слот франшизы. В протоколе B `selected_appids` — вся train-история, поэтому лимиты исчерпывались до скоринга: NDCG упал до 0.453. В финале выбранная франшиза занимает максимум один слот (как в UI, где выбрано 1–2 игры).

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0011 | 0.998 | 0.000 | 0.000 |
| `popularity` | 0.000 | 0.000 | 0.0011 | 0.902 | 0.000 | 0.000 |
| `v1` | 0.000 | 0.000 | 0.0011 | 0.915 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.110 | 0.042 | 0.997 | 0.000 | 0.005 |
| `popularity` | 0.904 | 0.727 | 0.970 | 0.000 | 0.000 |
| `v1` | 0.714 | 0.453 | 0.949 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `v1` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.100 | 0.050 | 1 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.950 | 10 |
| `sampled` | `user_02` | `v1` | 10 | 0.800 | 0.537 | 8 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.510 | 8 |
| `sampled` | `user_03` | `v1` | 10 | 0.400 | 0.295 | 4 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `v1` | 10 | 0.600 | 0.271 | 6 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.762 | 9 |
| `sampled` | `user_05` | `v1` | 10 | 0.800 | 0.484 | 8 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.619 | 10 |
| `sampled` | `user_06` | `v1` | 10 | 1.000 | 0.641 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.624 | 9 |
| `sampled` | `user_07` | `v1` | 10 | 0.600 | 0.356 | 6 |
| `sampled` | `user_08` | `random` | 10 | 0.200 | 0.058 | 2 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.749 | 9 |
| `sampled` | `user_08` | `v1` | 10 | 0.800 | 0.514 | 8 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.032 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.865 | 10 |
| `sampled` | `user_09` | `v1` | 10 | 0.700 | 0.322 | 7 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.900 | 0.793 | 9 |
| `sampled` | `user_10` | `v1` | 10 | 0.800 | 0.610 | 8 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.027 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.933 | 10 |
| `sampled` | `user_11` | `v1` | 10 | 1.000 | 0.643 | 10 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.637 | 10 |
| `sampled` | `user_01` | `v1` | 10 | 0.700 | 0.470 | 7 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.691 | 10 |
| `sampled` | `user_12` | `v1` | 10 | 0.700 | 0.495 | 7 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.061 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.756 | 9 |
| `sampled` | `user_13` | `v1` | 10 | 0.600 | 0.462 | 6 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.833 | 10 |
| `sampled` | `user_14` | `v1` | 10 | 0.700 | 0.358 | 7 |
| `sampled` | `user_15` | `random` | 10 | 0.100 | 0.028 | 1 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_15` | `v1` | 10 | 0.600 | 0.373 | 6 |
| `sampled` | `user_16` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.886 | 10 |
| `sampled` | `user_16` | `v1` | 10 | 0.800 | 0.535 | 8 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.900 | 0.829 | 9 |
| `sampled` | `user_17` | `v1` | 10 | 0.800 | 0.520 | 8 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `v1` | 10 | 0.700 | 0.508 | 7 |
| `sampled` | `user_19` | `random` | 10 | 0.300 | 0.133 | 3 |
| `sampled` | `user_19` | `popularity` | 10 | 0.600 | 0.349 | 6 |
| `sampled` | `user_19` | `v1` | 10 | 0.400 | 0.234 | 4 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.542 | 7 |
| `sampled` | `user_20` | `v1` | 9 | 0.778 | 0.426 | 7 |

## 2026-12-10 08:22 — v1: финальная формула

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 19.9 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0011 | 0.998 | 0.000 | 0.000 |
| `popularity` | 0.000 | 0.000 | 0.0011 | 0.902 | 0.000 | 0.000 |
| `v1` | 0.000 | 0.000 | 0.0011 | 0.915 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.110 | 0.042 | 0.997 | 0.000 | 0.005 |
| `popularity` | 0.904 | 0.727 | 0.970 | 0.000 | 0.000 |
| `v1` | 0.759 | 0.495 | 0.949 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `v1` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.100 | 0.050 | 1 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.950 | 10 |
| `sampled` | `user_02` | `v1` | 10 | 0.900 | 0.587 | 9 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.510 | 8 |
| `sampled` | `user_03` | `v1` | 10 | 0.600 | 0.495 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `v1` | 10 | 0.600 | 0.271 | 6 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.762 | 9 |
| `sampled` | `user_05` | `v1` | 10 | 0.800 | 0.478 | 8 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.619 | 10 |
| `sampled` | `user_06` | `v1` | 10 | 1.000 | 0.641 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.624 | 9 |
| `sampled` | `user_07` | `v1` | 10 | 0.600 | 0.356 | 6 |
| `sampled` | `user_08` | `random` | 10 | 0.200 | 0.058 | 2 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.749 | 9 |
| `sampled` | `user_08` | `v1` | 10 | 0.900 | 0.614 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.032 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.865 | 10 |
| `sampled` | `user_09` | `v1` | 10 | 0.700 | 0.322 | 7 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.900 | 0.793 | 9 |
| `sampled` | `user_10` | `v1` | 10 | 0.800 | 0.610 | 8 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.027 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.933 | 10 |
| `sampled` | `user_11` | `v1` | 10 | 1.000 | 0.643 | 10 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.637 | 10 |
| `sampled` | `user_01` | `v1` | 10 | 0.800 | 0.570 | 8 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.691 | 10 |
| `sampled` | `user_12` | `v1` | 10 | 0.800 | 0.595 | 8 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.061 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.756 | 9 |
| `sampled` | `user_13` | `v1` | 10 | 0.600 | 0.462 | 6 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.833 | 10 |
| `sampled` | `user_14` | `v1` | 10 | 0.800 | 0.458 | 8 |
| `sampled` | `user_15` | `random` | 10 | 0.100 | 0.028 | 1 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_15` | `v1` | 10 | 0.600 | 0.373 | 6 |
| `sampled` | `user_16` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.886 | 10 |
| `sampled` | `user_16` | `v1` | 10 | 0.800 | 0.535 | 8 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.900 | 0.829 | 9 |
| `sampled` | `user_17` | `v1` | 10 | 0.900 | 0.620 | 9 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `v1` | 10 | 0.700 | 0.508 | 7 |
| `sampled` | `user_19` | `random` | 10 | 0.300 | 0.133 | 3 |
| `sampled` | `user_19` | `popularity` | 10 | 0.600 | 0.349 | 6 |
| `sampled` | `user_19` | `v1` | 10 | 0.400 | 0.234 | 4 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.542 | 7 |
| `sampled` | `user_20` | `v1` | 9 | 0.889 | 0.537 | 8 |

## 2026-12-10 18:23 — v1 + content-gate top-50, α=0,5 (A1-A4, B1)

- Протокол A (full-catalog, strict): пользователей 1; тестовых игр: 11.
- Протокол B (sampled negatives): пользователей 20, запросов 199 (1 позитив + 99 негативов), до 10 тестовых игр на пользователя.
- K = 12; seed = 20261121; время выполнения: 17.7 с.

### A. Full-catalog (strict, `rtime_last_played`)

| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|---:|
| `random` | 0.000 | 0.000 | 0.0011 | 0.998 | 0.000 | 0.000 |
| `popularity` | 0.000 | 0.000 | 0.0011 | 0.902 | 0.000 | 0.000 |
| `v1` | 0.000 | 0.000 | 0.0011 | 0.895 | 0.000 | 0.000 |

### B. Sampled negatives (основной протокол)

| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |
|---|---:|---:|---:|---:|---:|
| `random` | 0.110 | 0.042 | 0.997 | 0.000 | 0.007 |
| `popularity` | 0.904 | 0.727 | 0.970 | 0.000 | 0.001 |
| `v1` | 0.779 | 0.543 | 0.950 | 0.000 | 0.000 |

По пользователям (CSV: `docs/eval.csv`):

| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |
|---|---|---|---:|---:|---:|---:|
| `full` | `user_01` | `random` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `popularity` | 1 | 0.000 | 0.000 | 0 |
| `full` | `user_01` | `v1` | 1 | 0.000 | 0.000 | 0 |
| `sampled` | `user_02` | `random` | 10 | 0.100 | 0.050 | 1 |
| `sampled` | `user_02` | `popularity` | 10 | 1.000 | 0.950 | 10 |
| `sampled` | `user_02` | `v1` | 10 | 0.900 | 0.623 | 9 |
| `sampled` | `user_03` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_03` | `popularity` | 10 | 0.800 | 0.510 | 8 |
| `sampled` | `user_03` | `v1` | 10 | 0.600 | 0.496 | 6 |
| `sampled` | `user_04` | `random` | 10 | 0.200 | 0.089 | 2 |
| `sampled` | `user_04` | `popularity` | 10 | 0.900 | 0.863 | 9 |
| `sampled` | `user_04` | `v1` | 10 | 0.600 | 0.303 | 6 |
| `sampled` | `user_05` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_05` | `popularity` | 10 | 0.900 | 0.762 | 9 |
| `sampled` | `user_05` | `v1` | 10 | 0.700 | 0.512 | 7 |
| `sampled` | `user_06` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_06` | `popularity` | 10 | 1.000 | 0.619 | 10 |
| `sampled` | `user_06` | `v1` | 10 | 1.000 | 0.634 | 10 |
| `sampled` | `user_07` | `random` | 10 | 0.100 | 0.063 | 1 |
| `sampled` | `user_07` | `popularity` | 10 | 0.900 | 0.624 | 9 |
| `sampled` | `user_07` | `v1` | 10 | 0.600 | 0.372 | 6 |
| `sampled` | `user_08` | `random` | 10 | 0.200 | 0.058 | 2 |
| `sampled` | `user_08` | `popularity` | 10 | 0.900 | 0.749 | 9 |
| `sampled` | `user_08` | `v1` | 10 | 0.900 | 0.647 | 9 |
| `sampled` | `user_09` | `random` | 10 | 0.100 | 0.032 | 1 |
| `sampled` | `user_09` | `popularity` | 10 | 1.000 | 0.865 | 10 |
| `sampled` | `user_09` | `v1` | 10 | 0.700 | 0.469 | 7 |
| `sampled` | `user_10` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_10` | `popularity` | 10 | 0.900 | 0.793 | 9 |
| `sampled` | `user_10` | `v1` | 10 | 0.700 | 0.600 | 7 |
| `sampled` | `user_11` | `random` | 10 | 0.100 | 0.027 | 1 |
| `sampled` | `user_11` | `popularity` | 10 | 1.000 | 0.933 | 10 |
| `sampled` | `user_11` | `v1` | 10 | 1.000 | 0.765 | 10 |
| `sampled` | `user_01` | `random` | 10 | 0.100 | 0.029 | 1 |
| `sampled` | `user_01` | `popularity` | 10 | 1.000 | 0.637 | 10 |
| `sampled` | `user_01` | `v1` | 10 | 0.900 | 0.599 | 9 |
| `sampled` | `user_12` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_12` | `popularity` | 10 | 1.000 | 0.691 | 10 |
| `sampled` | `user_12` | `v1` | 10 | 0.800 | 0.763 | 8 |
| `sampled` | `user_13` | `random` | 10 | 0.200 | 0.061 | 2 |
| `sampled` | `user_13` | `popularity` | 10 | 0.900 | 0.756 | 9 |
| `sampled` | `user_13` | `v1` | 10 | 0.800 | 0.485 | 8 |
| `sampled` | `user_14` | `random` | 10 | 0.000 | 0.000 | 0 |
| `sampled` | `user_14` | `popularity` | 10 | 1.000 | 0.833 | 10 |
| `sampled` | `user_14` | `v1` | 10 | 0.900 | 0.567 | 9 |
| `sampled` | `user_15` | `random` | 10 | 0.100 | 0.028 | 1 |
| `sampled` | `user_15` | `popularity` | 10 | 0.800 | 0.645 | 8 |
| `sampled` | `user_15` | `v1` | 10 | 0.700 | 0.414 | 7 |
| `sampled` | `user_16` | `random` | 10 | 0.200 | 0.066 | 2 |
| `sampled` | `user_16` | `popularity` | 10 | 1.000 | 0.886 | 10 |
| `sampled` | `user_16` | `v1` | 10 | 0.900 | 0.636 | 9 |
| `sampled` | `user_17` | `random` | 10 | 0.300 | 0.105 | 3 |
| `sampled` | `user_17` | `popularity` | 10 | 0.900 | 0.829 | 9 |
| `sampled` | `user_17` | `v1` | 10 | 0.900 | 0.638 | 9 |
| `sampled` | `user_18` | `random` | 10 | 0.100 | 0.039 | 1 |
| `sampled` | `user_18` | `popularity` | 10 | 0.800 | 0.700 | 8 |
| `sampled` | `user_18` | `v1` | 10 | 0.700 | 0.508 | 7 |
| `sampled` | `user_19` | `random` | 10 | 0.300 | 0.133 | 3 |
| `sampled` | `user_19` | `popularity` | 10 | 0.600 | 0.349 | 6 |
| `sampled` | `user_19` | `v1` | 10 | 0.400 | 0.231 | 4 |
| `sampled` | `user_20` | `random` | 9 | 0.000 | 0.000 | 0 |
| `sampled` | `user_20` | `popularity` | 9 | 0.778 | 0.542 | 7 |
| `sampled` | `user_20` | `v1` | 9 | 0.889 | 0.590 | 8 |
