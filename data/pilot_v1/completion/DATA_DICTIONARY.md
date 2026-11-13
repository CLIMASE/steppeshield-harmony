# Словарь текущей исследовательской выборки

Контракт — `pilot_contract.json`. Одна строка соответствует окну, области, дате UTC, D/N и платформе. Все строки присутствуют, включая отсутствие положительных записей. JSON и CSV сверены по каждому полю.

| Поле | Тип | Значение |
|---|---|---|
| schema_version | string | Версия формата из контракта |
| method_version | string | Фиксированная политика подсчёта всех исходных классов |
| window_id | string | Один из двух ID окон в контракте |
| area_id | string | east или north |
| date_utc | string | Дата YYYY-MM-DD |
| daynight | string | D или N из продукта; это режим наблюдения, не искусственное деление суток на две равные половины |
| platform | string | aqua, snpp или noaa20 |
| period_kind | string | UTC_day_partitioned_by_daynight |
| period_start_utc | string | Начало даты UTC с Z |
| period_end_utc | string | Начало следующей даты UTC, граница исключена |
| data_kind | string | standard или nrt; типы не смешаны внутри строки |
| grid_id | string | sphere_cea_lat50_origin0_10km_v1 |
| positive_count | integer или null | Число уникальных положительных записей, минимум 1; при отсутствии записей null по политике этого календаря |
| positive_cells | integer или null | Число занятых ими ячеек; не больше positive_count; при отсутствии записей null |
| observation_state | string | positive_detection_present либо positive_record_absent_observation_unknown |
| availability_flags | array[string] | positive_records_present / positive_records_absent_in_snapshot, дополнительно delivery_stop_during_date / delivery_stop_before_date для S-NPP в оперативном окне |
| availability_event_ids | array[string] | Ссылка на событие доставки из метаданных; может сосуществовать с положительными записями |
| partial_snapshot_date | boolean | Есть предупреждение о неполной дате сохранённого выпуска хотя бы у одного источника строки |
| partial_snapshot_source_refs | array[string] | Источники, к которым относится это предупреждение; это не доля наблюдённой площади |
| source_refs | непустой array[string] | Относительные пути исходных снимков, включая строки без обнаружений |
| record_versions | непустой array[string] | Исходные значения version из манифеста. Например, 61.03 и 2.0NRT; единая шкала из них не выводится |
| observation_product | string | NASA FIRMS MODIS либо VIIRS 375m active-fire point records |
| coverage | null | Для этих строк нет проверенной общей маски |
| harmonized_index | null | Индекс в текущем режиме не допущен |
| seasonal_anomaly | null | Аномалия в текущем режиме не допущена |
| uncertainty | null | Интервал общего индекса не рассчитан |
| comparability_status | string | Только coverage_unknown для этой выборки |
| reason_codes | array[string] | NO_MATCHED_COVERAGE_MASK |
| detection_refs | array[string] | ID из pilot_trace.json. Пуст при неизвестном отсутствии обнаружений |

Главный JSON содержит schema_version, contract_sha256, rows, source_manifests, availability_events и scientific_status. `pilot_metadata.json` содержит те же метаданные без rows. `pilot_trace.json` содержит источники каждой регистрации и исходную строку CSV с её номером. При одинаковом ключе сохраняются все происхождения; конфликт классов отмечается отдельно, не разрешается выбором более удобного значения.

CSV передаётся с метаданными и trace. Списки сериализованы JSON внутри поля CSV, boolean — true/false, null — пустое поле. Для счётчиков и идентификаторов требуется точное совпадение при повторении. Названия времён означают сутки UTC; D/N остаётся дополнительным условием отбора внутри этих суток.
