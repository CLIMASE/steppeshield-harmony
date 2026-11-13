"""Проверить передачу исследовательской выборки по прошлым независимым таблицам."""
import csv
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent
RUN=ROOT.parent


def read(path):return json.loads(path.read_text(encoding='utf-8'))


def verify():
    contract=read(ROOT/'pilot_contract.json');calendar=read(ROOT/'pilot_calendar.json');trace=read(ROOT/'pilot_trace.json')
    digest=hashlib.sha256((ROOT/'pilot_contract.json').read_bytes()).hexdigest()
    assert digest==calendar['contract_sha256']==trace['contract_sha256']
    baselines={}
    for name in ('country_core.csv','rolling7_results.csv','rolling_noaa20_results.csv'):
        with (RUN/name).open(encoding='utf-8',newline='') as file:
            baselines[name]={(r['region'],r['date_utc'],r['daynight']):r for r in csv.DictReader(file) if r['scale']=='pixels'}
    expected=0
    for window in contract['windows']:
        from datetime import date
        expected+=(date.fromisoformat(window['end_exclusive'])-date.fromisoformat(window['start_inclusive'])).days*len(window['areas'])*2*len(window['platforms'])
    assert len(calendar['rows'])==expected==152
    seen=set();compared=0
    for row in calendar['rows']:
        key=(row['window_id'],row['area_id'],row['date_utc'],row['daynight'],row['platform'])
        assert key not in seen;seen.add(key)
        assert all(row[k] is None for k in ('coverage','harmonized_index','seasonal_anomaly','uncertainty'))
        assert row['comparability_status']=='coverage_unknown'
        ids=row['detection_refs'];assert len(ids)==len(set(ids))
        assert row['positive_count']==(len(ids) or None)
        assert row['positive_cells']==(len({tuple(trace['detections'][i]['grid_cell']) for i in ids}) or None)
        for ident in ids:
            entry=trace['detections'][ident]
            assert (entry['date_utc'],entry['daynight'],entry['platform'])==(row['date_utc'],row['daynight'],row['platform'])
        name='country_core.csv' if row['data_kind']=='standard' else 'rolling_noaa20_results.csv' if row['platform']=='noaa20' else 'rolling7_results.csv'
        field='modis' if row['platform']=='aqua' else 'viirs'
        baseline=baselines[name].get((row['area_id'],row['date_utc'],row['daynight']),{})
        old=baseline.get(field)
        assert row['positive_count']==(int(old) if old else None),(key,row['positive_count'],old)
        compared+=1
        if row['platform']=='snpp' and row['data_kind']=='nrt' and row['date_utc']>'2026-11-02':
            assert not ids and row['availability_event_ids']==['snpp_delivery_cessation_20261102']
    with (ROOT/'pilot_calendar.csv').open(encoding='utf-8',newline='') as file:
        export=list(csv.DictReader(file))
    assert len(export)==len(calendar['rows'])
    for source,row in zip(calendar['rows'],export):
        for key,value in source.items():
            if value is None:assert row[key]==''
            elif isinstance(value,(list,bool)):assert json.loads(row[key])==value
            else:assert row[key]==str(value)
    report=dict(status='passed',calendar_rows=expected,compared_to_original_tables=compared,trace_detections=len(trace['detections']),
                json_csv_roundtrip=True,no_unverified_index_values=True,contract_sha256=digest,
                limitation='Проверяется согласованность исследовательской передачи, не качество гармонизированного индекса.')
    (ROOT/'pilot_fixture_verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':verify()
