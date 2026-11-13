"""Собрать проверяемую исследовательскую выборку по зафиксированному контракту."""
from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
import hashlib
import json
import math
from pathlib import Path

ROOT=Path(__file__).resolve().parent
RUN=ROOT.parent


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path,value):
    temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    temporary.replace(path)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def platform(value):
    key=value.upper().replace('-','').replace('_','').replace(' ','')
    mapping={'A':'aqua','AQUA':'aqua','T':'terra','TERRA':'terra','N':'snpp','NPP':'snpp','SNPP':'snpp',
             'SUOMINPP':'snpp','N20':'noaa20','NOAA20':'noaa20'}
    if key not in mapping:
        raise ValueError('Неизвестная платформа '+value)
    return mapping[key]


def run():
    contract=load(ROOT/'pilot_contract.json')
    grid=contract['grid'];factor=math.cos(math.radians(grid['standard_parallel_degrees']))
    grid_for=lambda x,y:(math.floor((grid['radius_km']*factor*math.radians(x)-grid['origin_projected_km'][0])/grid['cell_km']),
                         math.floor((grid['radius_km']*math.sin(math.radians(y))/factor-grid['origin_projected_km'][1])/grid['cell_km']))
    calendar=[];trace={};sources={};audits=[]
    for window in contract['windows']:
        manifest=load(RUN/window['input_manifest'])
        manifest=manifest if isinstance(manifest,list) else list(manifest.values())
        entries=defaultdict(dict)
        source_by_platform=defaultdict(set)
        for source_name in window['sources']:
            meta=next(item for item in manifest if item['path']==source_name)
            path=RUN/source_name
            if sha(path)!=meta['sha256']:
                raise ValueError('Изменился исходный снимок '+source_name)
            sources[source_name]=meta
            counts=Counter()
            with path.open(encoding='utf-8-sig',newline='') as file:
                for line,row in enumerate(csv.DictReader(file),2):
                    counts['input_rows']+=1
                    observed_day=date.fromisoformat(row['acq_date']).isoformat()
                    raw_time=row['acq_time']
                    hhmm=raw_time.zfill(4)
                    if not (raw_time.isdecimal() and len(hhmm)==4 and int(hhmm[:2])<24 and int(hhmm[2:])<60):
                        raise ValueError('Неверное время наблюдения')
                    x,y=float(row['longitude']),float(row['latitude'])
                    if not (math.isfinite(x) and math.isfinite(y) and -180<=x<=180 and -90<=y<=90):
                        raise ValueError('Неверные координаты')
                    sensor=platform(row['satellite']);flag=row['daynight']
                    source_by_platform[sensor].add(source_name)
                    if flag not in contract['selection']['daynight']:
                        raise ValueError('Неизвестный режим D/N')
                    if ('NRT' in row['version'].upper())!=(window['data_kind']=='nrt'):
                        raise ValueError('Нельзя смешивать standard и nrt')
                    quality=row['confidence']
                    if sensor in ('aqua','terra'):
                        if not 0<=float(quality)<=100:raise ValueError('Неверный MODIS confidence')
                    elif quality not in ('l','n','h','low','nominal','high'):
                        raise ValueError('Неверный VIIRS confidence')
                    if sensor not in window['platforms']:
                        counts['excluded_platform']+=1
                        continue
                    if not window['start_inclusive']<=observed_day<window['end_exclusive']:
                        counts['excluded_date']+=1
                        continue
                    included=False
                    key=(sensor,observed_day,hhmm,flag,y,x)
                    ident=hashlib.sha256(json.dumps(key,separators=(',',':')).encode()).hexdigest()
                    for area in window['areas']:
                        w,s,e,n=contract['geography']['areas'][area]
                        if w<=x<e and s<=y<n:
                            included=True
                            entries[area,observed_day,flag,sensor][key]=ident
                    if included:
                        counts['included_rows']+=1
                        trace.setdefault(ident,dict(platform=sensor,date_utc=observed_day,time_utc_hhmm=hhmm,daynight=flag,
                            latitude=y,longitude=x,grid_cell=grid_for(x,y),source_rows=[]))['source_rows'].append(
                                dict(source=source_name,line=line,raw_record=row))
                    else:counts['excluded_area']+=1
            assert counts['input_rows']==meta['rows']
            audits.append(dict(window=window['id'],source=source_name,counts=dict(counts)))
        day=date.fromisoformat(window['start_inclusive'])
        while day.isoformat()<window['end_exclusive']:
            current=day.isoformat()
            for area in window['areas']:
                for flag in contract['selection']['daynight']:
                    for sensor in window['platforms']:
                        records=entries.get((area,current,flag,sensor),{})
                        ids=sorted(records.values())
                        cells={tuple(trace[i]['grid_cell']) for i in ids}
                        flags=['positive_records_present' if ids else 'positive_records_absent_in_snapshot']
                        event_ids=[]
                        if sensor=='snpp' and window['data_kind']=='nrt':
                            flags.append('delivery_stop_during_date' if current=='2026-11-02' else 'delivery_stop_before_date')
                            event_ids=['snpp_delivery_cessation_20261102']
                        source_refs=sorted(source_by_platform[sensor])
                        if not source_refs:raise ValueError('Нет источника для платформы')
                        versions=sorted({v for name in source_refs for v in sources[name]['versions']})
                        partial_refs=[name for name in source_refs if current in window.get('source_partial_dates',{}).get(name,[])]
                        calendar.append(dict(schema_version=contract['schema_version'],method_version=contract['method_version'],
                            window_id=window['id'],area_id=area,date_utc=current,daynight=flag,platform=sensor,
                            period_kind='UTC_day_partitioned_by_daynight',period_start_utc=current+'T00:00:00Z',
                            period_end_utc=(day+timedelta(days=1)).isoformat()+'T00:00:00Z',
                            data_kind=window['data_kind'],grid_id=grid['id'],positive_count=len(ids) if ids else None,
                            positive_cells=len(cells) if ids else None,observation_state='positive_detection_present' if ids else 'positive_record_absent_observation_unknown',
                            availability_flags=flags,availability_event_ids=event_ids,partial_snapshot_date=bool(partial_refs),
                            partial_snapshot_source_refs=partial_refs,source_refs=source_refs,record_versions=versions,
                            observation_product='NASA FIRMS '+('MODIS' if sensor=='aqua' else 'VIIRS 375m')+' active-fire point records',
                            coverage=None,harmonized_index=None,seasonal_anomaly=None,uncertainty=None,
                            comparability_status='coverage_unknown',reason_codes=['NO_MATCHED_COVERAGE_MASK'],detection_refs=ids))
            day+=timedelta(days=1)
    conflicts=[]
    for ident,entry in trace.items():
        signatures={(r['raw_record']['confidence'],r['raw_record'].get('type'),r['raw_record']['version']) for r in entry['source_rows']}
        if len(signatures)>1:conflicts.append(ident)
    output=dict(schema_version=contract['schema_version'],contract_sha256=sha(ROOT/'pilot_contract.json'),rows=calendar,
                source_manifests=sources,availability_events=contract['availability_events'],scientific_status='observations_only')
    save(ROOT/'pilot_calendar.json',output)
    save(ROOT/'pilot_metadata.json',{k:v for k,v in output.items() if k!='rows'})
    save(ROOT/'pilot_trace.json',dict(contract_sha256=output['contract_sha256'],detections=trace,input_audit=audits,conflicting_duplicate_metadata=conflicts))
    csv_path=ROOT/'pilot_calendar.csv'
    temporary=csv_path.with_suffix('.csv.tmp')
    with temporary.open('w',encoding='utf-8',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(calendar[0]));writer.writeheader()
        writer.writerows({k:json.dumps(v,ensure_ascii=False,separators=(',',':')) if isinstance(v,(list,bool)) else v for k,v in row.items()} for row in calendar)
    temporary.replace(csv_path)
    print(json.dumps(dict(rows=len(calendar),unique_detections=len(trace),metadata_conflicts=len(conflicts)),ensure_ascii=False))


if __name__=='__main__':
    run()
