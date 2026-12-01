-- Compliance vault and gate recheck for the phone (Enable Android access installs it with android_api.sql).
-- Same rules as vault.py and verifier.py on Windows; the lists below are filled in from those files at install.
-- The phone never receives the vault's document numbers: it sends what it reads, the server compares.

create or replace function fleet.vault_types()
returns table (code text, owner text, label text, expires boolean, required boolean, record_column text, hold text)
language sql immutable as $$
  select * from (values {vault_types_values}) as t(code, owner, label, expires, required, record_column, hold)
$$;

create or replace function fleet.owner_name(p_type text, p_id integer) returns text language sql stable as $$
  select case p_type
    when 'vehicle' then (select coalesce(nullif(asset_code, '') || ' · ', '') || reg from fleet.vehicles where id = p_id)
    when 'trailer' then (select asset_code || ' · ' || plate from fleet.trailers where id = p_id)
    else (select name from fleet.drivers where id = p_id) end
$$;

-- hold of one owner from its ACTIVE documents (as vault.refresh_hold); returns the hold text ('' = none)
create or replace function fleet.refresh_doc_hold(p_type text, p_id integer) returns text language plpgsql as $$
declare v_text text;
begin
  with x as (
    select t.hold, t.label || ' ' || c.document_number || ' expired ' || left(c.expiry_date, 10) as reason
      from fleet.compliance_documents c join fleet.vault_types() t on t.code = c.doc_code
     where c.owner_type = p_type and c.owner_id = p_id and c.status = 'ACTIVE' and t.expires
       and c.expiry_date is not null and left(c.expiry_date, 10) < to_char(current_date, 'YYYY-MM-DD'))
  select case when count(*) = 0 then '' else
           (select string_agg(h, ' / ' order by h <> 'EVALUATION_OVERDUE', h) from (select distinct hold as h from x) k)
           || ': ' || string_agg(reason, '; ' order by reason) end
    into v_text from x;
  if p_type = 'vehicle' then
    update fleet.vehicles set doc_hold = v_text where id = p_id and coalesce(doc_hold, '') <> v_text;
  elsif p_type = 'trailer' then
    update fleet.trailers set doc_hold = v_text where id = p_id and coalesce(doc_hold, '') <> v_text;
  else
    update fleet.drivers set doc_hold = v_text where id = p_id and coalesce(doc_hold, '') <> v_text;
  end if;
  return v_text;
end $$;

-- add or renew a vault document from the phone (the scan is already in Storage); the previous ACTIVE version is
-- archived, the owner's hold refreshed. p: owner_type, owner_id, doc_code, document_number, issue_date, expiry_date,
-- storage_path, filename, mime, size_bytes, sha256, capture_mode, notes, at
create or replace function fleet.add_vault_version(p jsonb) returns integer language plpgsql as $$
declare
  t record;
  v_cur fleet.compliance_documents;
  v_doc integer;
  v_id integer;
  v_type text := p ->> 'owner_type';
  v_owner integer := (p ->> 'owner_id')::integer;
  v_no text := upper(trim(coalesce(p ->> 'document_number', '')));
  v_at text := coalesce(nullif(p ->> 'at', ''), to_char(now(), 'YYYY-MM-DD HH24:MI:SS'));
begin
  perform fleet.require_office();
  select * into t from fleet.vault_types() where code = p ->> 'doc_code';
  if t.code is null or t.owner <> v_type then raise exception '% is not a % document', p ->> 'doc_code', v_type; end if;
  if v_no = '' then raise exception 'Enter the document / serial number as printed on the document'; end if;
  if t.expires and coalesce(p ->> 'expiry_date', '') = '' then raise exception '% expires: enter its expiry date', t.label; end if;
  if coalesce(p ->> 'issue_date', '') <> '' and coalesce(p ->> 'expiry_date', '') <> ''
     and p ->> 'expiry_date' < p ->> 'issue_date' then
    raise exception 'The expiry date is before the issue date';
  end if;
  if coalesce(p ->> 'storage_path', '') = '' then raise exception 'Upload the scan first'; end if;
  select * into v_cur from fleet.compliance_documents
   where owner_type = v_type and owner_id = v_owner and doc_code = t.code and status = 'ACTIVE'
   order by version desc, id desc limit 1;
  insert into fleet.documents (title, doc_type, entity_type, entity_id, filename, mime, size_bytes, expiry_date, notes,
                               uploaded_by, uploaded_at, source, storage_path, sha256)
  values (t.label || ' ' || v_no, t.label, v_type, v_owner, coalesce(p ->> 'filename', 'scan.jpg'),
          coalesce(p ->> 'mime', 'image/jpeg'), coalesce((p ->> 'size_bytes')::integer, 0),
          nullif(p ->> 'expiry_date', ''), 'Vault ' || t.code, fleet.actor(), v_at, 'Android', p ->> 'storage_path',
          coalesce(p ->> 'sha256', ''))
  returning id into v_doc;
  if v_cur.id is not null then
    update fleet.compliance_documents set status = 'EXPIRED_ARCHIVED', archived_by = fleet.actor(), archived_at = v_at
     where id = v_cur.id;
  end if;
  insert into fleet.compliance_documents (owner_type, owner_id, doc_code, document_number, issue_date, expiry_date,
         status, version, previous_id, document_id, sha256_hash, file_size_bytes, capture_device, capture_mode, notes,
         created_by, created_at)
  values (v_type, v_owner, t.code, v_no, nullif(p ->> 'issue_date', ''), case when t.expires then p ->> 'expiry_date' end,
          'ACTIVE', coalesce(v_cur.version, 0) + 1, v_cur.id, v_doc, coalesce(p ->> 'sha256', ''),
          coalesce((p ->> 'size_bytes')::integer, 0), 'MOBILE', coalesce(nullif(p ->> 'capture_mode', ''), 'SCAN'),
          coalesce(p ->> 'notes', ''), fleet.actor(), v_at)
  returning id into v_id;
  if t.record_column <> '' and t.expires then  -- older screens and reminders read these columns
    execute format('update fleet.%I set %I = $1 where id = $2',
                   case v_type when 'vehicle' then 'vehicles' else 'drivers' end, t.record_column)
      using p ->> 'expiry_date', v_owner;
  end if;
  perform fleet.refresh_doc_hold(v_type, v_owner);
  return v_id;
end $$;

-- the vault as the phone shows it: ACTIVE documents with days left (no scans, no history)
create or replace function fleet.vault_list(p_type text, p_id integer) returns jsonb language sql stable as $$
  select coalesce(jsonb_agg(jsonb_build_object(
           'doc_code', t.code, 'label', t.label, 'required', t.required, 'expires', t.expires,
           'document_number', c.document_number, 'expiry_date', c.expiry_date, 'version', c.version,
           'days_left', case when c.expiry_date is null then null
                             else (left(c.expiry_date, 10)::date - current_date) end) order by t.code), '[]'::jsonb)
  from fleet.vault_types() t
  left join fleet.compliance_documents c on c.doc_code = t.code and c.owner_type = p_type and c.owner_id = p_id
       and c.status = 'ACTIVE'
  where t.owner = p_type and fleet.is_office()
$$;

-- documents read at the gate (as verifier.recheck_items) WITHOUT the vault numbers
create or replace function fleet.recheck_items(p_vehicle integer, p_trailer integer, p_driver integer,
                                               p_co_driver integer) returns jsonb language sql stable as $$
  select coalesce(jsonb_agg(jsonb_build_object(
           'key', o.typ || ':' || o.oid || ':' || t.code, 'owner_type', o.typ, 'owner_id', o.oid,
           'owner', fleet.owner_name(o.typ, o.oid), 'doc_code', t.code, 'label', t.label,
           'in_vault', exists (select 1 from fleet.compliance_documents c where c.owner_type = o.typ
                               and c.owner_id = o.oid and c.doc_code = t.code and c.status = 'ACTIVE'))
         order by o.ord, t.code), '[]'::jsonb)
  from (values ('vehicle', p_vehicle, 1), ('trailer', p_trailer, 2), ('driver', p_driver, 3),
               ('driver', p_co_driver, 4)) o(typ, oid, ord)
  join fleet.vault_types() t on t.owner = o.typ
   and (case when o.typ = 'driver' then t.code in ({driver_recheck}) else t.required end)
  where o.oid is not null and fleet.is_office()
$$;

-- OCR text from a phone scan: which recheck items' numbers appear in it ({key: number}); look-alikes O/0, I/L/1
create or replace function fleet.match_scan(p_items jsonb, p_text text) returns jsonb language sql stable as $$
  with norm as (select translate(regexp_replace(upper(coalesce(p_text, '')), '[^A-Z0-9|]', '', 'g'),
                                 'OQDIL|', '000111') as txt)
  select coalesce(jsonb_object_agg(i ->> 'key', c.document_number), '{}'::jsonb)
  from jsonb_array_elements(p_items) i
  join fleet.compliance_documents c on c.owner_type = i ->> 'owner_type' and c.owner_id = (i ->> 'owner_id')::integer
       and c.doc_code = i ->> 'doc_code' and c.status = 'ACTIVE'
  cross join norm
  where fleet.is_office()
    and length(translate(regexp_replace(upper(c.document_number), '[^A-Z0-9|]', '', 'g'), 'OQDIL|', '000111')) >= 4
    and position(translate(regexp_replace(upper(c.document_number), '[^A-Z0-9|]', '', 'g'), 'OQDIL|', '000111')
                 in norm.txt) > 0
$$;

-- the 6 gate checks (as verifier.run_checks); stores one run and returns [{check_no, check_name, result, detail}]
create or replace function fleet.run_gate_checks(p_id integer, p_actual jsonb, p_entered jsonb, p_trailer_plate text,
                                                 p_pouch_code text, p_pouch_plate text, p_at text)
returns jsonb language plpgsql as $$
declare
  d fleet.dispatches;
  v_vehicle integer := nullif(p_actual ->> 'vehicle_id', '')::integer;
  v_trailer integer := nullif(p_actual ->> 'trailer_id', '')::integer;
  v_driver integer := nullif(p_actual ->> 'driver_id', '')::integer;
  v_co integer := nullif(p_actual ->> 'co_driver_id', '')::integer;
  v_until text;
  v_mode text := coalesce((select value from fleet.app_settings where key = 'serial_match_mode'), 'EXACT');
  v_issues text[] := '{}';
  v_bad text[] := '{}';
  v_read integer := 0;
  v_res jsonb := '[]'::jsonb;
  v_run integer;
  r record;
  t record;
  o record;
  v_seen text;
  v_hold text;
  v_ok boolean;
  v_cls text;
  v_need text[];
  v_kind text;
  v_missing text[] := '{}';
begin
  perform fleet.require_office();
  select * into d from fleet.dispatches where id = p_id;
  if d.id is null or d.status <> 'Planned' then raise exception 'Only a planned dispatch can be rechecked for release'; end if;
  v_until := case when d.planned_arrival_at is not null
                  then to_char(d.planned_arrival_at::timestamp + make_interval(hours => coalesce(d.planned_turnaround_h, 0)::integer), 'YYYY-MM-DD')
                  else greatest(coalesce(d.required_date, ''), d.date, to_char(current_date, 'YYYY-MM-DD')) end;

  -- 1 active & expiry window, required documents present
  for o in select * from (values ('vehicle', v_vehicle, 'Truck'), ('trailer', v_trailer, 'Trailer'),
                                 ('driver', v_driver, 'Driver'), ('driver', v_co, 'Co-driver')) x(typ, oid, role)
           where oid is not null loop
    v_hold := fleet.refresh_doc_hold(o.typ, o.oid);
    if v_hold <> '' then
      v_issues := v_issues || (o.role || ' ' || fleet.owner_name(o.typ, o.oid) || ' is on ' || v_hold);
    else
      for r in select t2.label, c.document_number, c.expiry_date from fleet.compliance_documents c
                 join fleet.vault_types() t2 on t2.code = c.doc_code
                where c.owner_type = o.typ and c.owner_id = o.oid and c.status = 'ACTIVE' and t2.expires
                  and left(c.expiry_date, 10) < v_until loop
        v_issues := v_issues || (o.role || ' ' || fleet.owner_name(o.typ, o.oid) || ': ' || r.label || ' ' ||
                                 r.document_number || ' expires ' || left(r.expiry_date, 10) || ' before the trip ends');
      end loop;
    end if;
    for t in select label from fleet.vault_types() vt where vt.owner = o.typ and vt.required
               and not exists (select 1 from fleet.compliance_documents c where c.owner_type = o.typ
                               and c.owner_id = o.oid and c.doc_code = vt.code and c.status = 'ACTIVE') loop
      v_issues := v_issues || (fleet.owner_name(o.typ, o.oid) || ': ' || t.label || ' not in the vault');
    end loop;
  end loop;
  v_res := v_res || jsonb_build_object('check_no', 1, 'check_name', 'Active status & expiry window',
    'result', case when cardinality(v_issues) > 0 then 'FAIL' else 'PASS' end,
    'detail', coalesce(nullif(array_to_string(v_issues, '; '), ''), 'all documents valid until ' || v_until));

  -- 2 serial numbers read at the gate
  for r in select i ->> 'key' as key, i ->> 'owner' as owner, i ->> 'label' as label, c.document_number
             from jsonb_array_elements(fleet.recheck_items(v_vehicle, v_trailer, v_driver, v_co)) i
             join fleet.compliance_documents c on c.owner_type = i ->> 'owner_type'
                  and c.owner_id = (i ->> 'owner_id')::integer and c.doc_code = i ->> 'doc_code' and c.status = 'ACTIVE'
  loop
    v_read := v_read + 1;
    v_seen := regexp_replace(upper(coalesce(p_entered ->> r.key, '')), '[^A-Z0-9]', '', 'g');
    v_ok := v_seen <> '' and case when v_mode = 'LAST_6'
              then right(v_seen, 6) = right(regexp_replace(upper(r.document_number), '[^A-Z0-9]', '', 'g'), 6)
              else v_seen = regexp_replace(upper(r.document_number), '[^A-Z0-9]', '', 'g') end;
    if not v_ok then
      v_bad := v_bad || (r.owner || ' ' || r.label || ': read ''' || coalesce(nullif(p_entered ->> r.key, ''), '-')
                         || ''' does not match the vault');
    end if;
  end loop;
  v_res := v_res || jsonb_build_object('check_no', 2, 'check_name', 'Serial / document number match',
    'result', case when cardinality(v_bad) > 0 then 'FAIL' else 'PASS' end,
    'detail', case when cardinality(v_bad) > 0 then 'Document mismatch: ' || array_to_string(v_bad, '; ')
                   else v_read || ' document number(s) match (' || v_mode || ')' end);

  -- 3 trailer-to-document pairing, 4 original pouch custody
  if v_trailer is not null then
    select * into r from fleet.trailers where id = v_trailer;
    v_bad := '{}';
    if regexp_replace(upper(coalesce(p_trailer_plate, '')), '[^A-Z0-9]', '', 'g') <> regexp_replace(upper(r.plate), '[^A-Z0-9]', '', 'g') then
      v_bad := v_bad || ('plate on the trailer ''' || coalesce(nullif(p_trailer_plate, ''), '-') || ''' is not ' || r.plate);
    end if;
    if regexp_replace(upper(coalesce(p_pouch_code, '')), '[^A-Z0-9]', '', 'g') <> regexp_replace(upper(r.asset_code), '[^A-Z0-9]', '', 'g') then
      v_bad := v_bad || ('pouch label code ''' || coalesce(nullif(p_pouch_code, ''), '-') || ''' is not ' || r.asset_code);
    end if;
    if regexp_replace(upper(coalesce(p_pouch_plate, '')), '[^A-Z0-9]', '', 'g') <> regexp_replace(upper(r.plate), '[^A-Z0-9]', '', 'g') then
      v_bad := v_bad || ('pouch label plate ''' || coalesce(nullif(p_pouch_plate, ''), '-') || ''' is not ' || r.plate);
    end if;
    v_res := v_res || jsonb_build_object('check_no', 3, 'check_name', 'Trailer-to-document pairing',
      'result', case when cardinality(v_bad) > 0 then 'FAIL' else 'PASS' end,
      'detail', coalesce(nullif(array_to_string(v_bad, '; '), ''), 'trailer and pouch match ' || r.asset_code || ' · ' || r.plate));
    v_res := v_res || jsonb_build_object('check_no', 4, 'check_name', 'Original pouch custody',
      'result', case when r.pouch_status = 'ISSUED_TO_DRIVER' and r.pouch_dispatch_id is distinct from p_id then 'FAIL' else 'PASS' end,
      'detail', case when r.pouch_status = 'ISSUED_TO_DRIVER' and r.pouch_dispatch_id is distinct from p_id
                     then 'original pouch of ' || r.asset_code || ' is still out on ' ||
                          coalesce((select ref from fleet.dispatches where id = r.pouch_dispatch_id), 'another trip') ||
                          ': return it to the safe first'
                     else 'original pouch of ' || r.asset_code || ' is in the dispatch safe' end);
  else
    v_res := v_res || jsonb_build_object('check_no', 3, 'check_name', 'Trailer-to-document pairing', 'result', 'PASS',
                                         'detail', 'no trailer on this trip')
                   || jsonb_build_object('check_no', 4, 'check_name', 'Original pouch custody', 'result', 'PASS',
                                         'detail', 'no trailer pouch on this trip');
  end if;

  -- 5 driver class & eligibility
  v_bad := '{}';
  v_issues := '{}';
  for r in select name, licence_class, status from fleet.drivers where id in (v_driver, v_co) loop
    v_cls := trim(coalesce(r.licence_class, ''));
    if r.status <> 'Active' then
      v_bad := v_bad || (r.name || ' is ' || lower(r.status));
    elsif not (v_cls = any (case when v_trailer is not null then array[{class_artic}] else array[{class_rigid}] end)) then
      v_bad := v_bad || (r.name || ' holds class ''' || coalesce(nullif(v_cls, ''), 'none') || '''; a ' ||
                         case when v_trailer is not null then 'horse with trailer needs CE' else 'rigid truck needs C' end);
    else
      v_issues := v_issues || (r.name || ' class ' || v_cls);
    end if;
  end loop;
  v_res := v_res || jsonb_build_object('check_no', 5, 'check_name', 'Driver class & eligibility',
    'result', case when cardinality(v_bad) > 0 or v_driver is null then 'FAIL' else 'PASS' end,
    'detail', coalesce(nullif(array_to_string(v_bad || v_issues, '; '), ''), 'no driver'));

  -- 6 trip attachments with a valid SHA-256 (files stored in the database are re-hashed)
  v_need := array[{trip_attachments}];
  foreach v_kind in array v_need loop
    if v_kind = 'Trailer pairing confirmation' and v_trailer is null then continue; end if;
    if not exists (select 1 from fleet.documents x where x.entity_type = 'dispatch' and x.entity_id = p_id
                     and x.doc_type = v_kind and coalesce(x.sha256, '') <> ''
                     and (x.content is null or encode(sha256(x.content), 'hex') = x.sha256)) then
      v_missing := v_missing || v_kind;
    end if;
  end loop;
  v_res := v_res || jsonb_build_object('check_no', 6, 'check_name', 'Trip attachment completeness',
    'result', case when cardinality(v_missing) > 0 then 'FAIL' else 'PASS' end,
    'detail', case when cardinality(v_missing) > 0 then 'missing: ' || array_to_string(v_missing, ', ')
                   else 'attachments present, hashes valid' end);

  select coalesce(max(run_no), 0) + 1 into v_run from fleet.dispatch_verifications where dispatch_id = p_id;
  insert into fleet.dispatch_verifications (dispatch_id, run_no, stage, check_no, check_name, result, detail,
                                            checked_by, checked_at, actual_json)
  select p_id, v_run, 'RELEASE', (e ->> 'check_no')::integer, e ->> 'check_name', e ->> 'result', e ->> 'detail',
         fleet.actor(), p_at, p_actual::text
  from jsonb_array_elements(v_res) e;
  return v_res;
end $$;

-- release from the phone after a passing recheck on the same actual resources (as the Windows release)
create or replace function fleet.release_dispatch(p_id integer, p_actual jsonb, p_reason text, p_note text, p_at text)
returns text language plpgsql as $$
declare
  d fleet.dispatches;
  v_vehicle integer := nullif(p_actual ->> 'vehicle_id', '')::integer;
  v_trailer integer := nullif(p_actual ->> 'trailer_id', '')::integer;
  v_driver integer := nullif(p_actual ->> 'driver_id', '')::integer;
  v_co integer := nullif(p_actual ->> 'co_driver_id', '')::integer;
  v_run integer;
  v_subs boolean;
  v_gate text;
begin
  perform fleet.require_office();
  select * into d from fleet.dispatches where id = p_id for update;
  if d.id is null or d.status <> 'Planned' then raise exception 'Only a planned dispatch can be released'; end if;
  select max(run_no) into v_run from fleet.dispatch_verifications where dispatch_id = p_id;
  if v_run is null or exists (select 1 from fleet.dispatch_verifications where dispatch_id = p_id and run_no = v_run
                                and result = 'FAIL') then
    raise exception 'Run the gate recheck (6 checks) until every check passes before releasing';
  end if;
  if (select actual_json from fleet.dispatch_verifications where dispatch_id = p_id and run_no = v_run limit 1)::jsonb
     is distinct from p_actual then
    raise exception 'The resources changed after the recheck: run the 6 checks again';
  end if;
  v_subs := coalesce(d.planned_vehicle_id, d.vehicle_id) is distinct from v_vehicle
            or (case when d.planned_vehicle_id is null then d.trailer_id else d.planned_trailer_id end) is distinct from v_trailer
            or coalesce(d.planned_driver_id, d.driver_id) is distinct from v_driver
            or (case when d.planned_driver_id is null then d.co_driver_id else d.planned_co_driver_id end) is distinct from v_co;
  if v_subs and coalesce(p_reason, '') = '' then raise exception 'Give a substitution reason code'; end if;
  v_gate := 'GP-' || to_char(p_at::date, 'YYMMDD') || '-' || lpad((select count(*) + 1 from fleet.dispatches x
             where x.gate_pass_no like 'GP-' || to_char(p_at::date, 'YYMMDD') || '-%')::text, 2, '0');
  update fleet.dispatches set
         planned_vehicle_id = coalesce(planned_vehicle_id, vehicle_id),
         planned_trailer_id = case when planned_vehicle_id is null then trailer_id else planned_trailer_id end,
         planned_driver_id = coalesce(planned_driver_id, driver_id),
         planned_co_driver_id = case when planned_driver_id is null then co_driver_id else planned_co_driver_id end
   where id = p_id;
  update fleet.dispatches set vehicle_id = v_vehicle, trailer_id = v_trailer, driver_id = v_driver, co_driver_id = v_co,
         substitution_reason = case when v_subs then p_reason else '' end,
         substitution_note = case when v_subs then coalesce(p_note, '') else '' end,
         released_at = p_at, released_by = fleet.actor(), gate_pass_no = v_gate,
         status = 'In transit', started_at = p_at, trip_state = 'DISPATCHED_EN_ROUTE', trip_state_at = p_at
   where id = p_id;  -- the dispatch_gate trigger still checks the checklist, countersign, holds and the recheck
  if v_trailer is not null then
    update fleet.trailers set pouch_status = 'ISSUED_TO_DRIVER', pouch_dispatch_id = p_id where id = v_trailer;
    insert into fleet.pouch_custody (trailer_id, dispatch_id, status, at, by_user, driver_id)
    values (v_trailer, p_id, 'ISSUED_TO_DRIVER', p_at, fleet.actor(), v_driver);
  end if;
  insert into fleet.trip_events (dispatch_id, event_type, at, details, reported_by, source)
  values (p_id, 'DEPARTED', p_at, 'gate pass ' || v_gate, fleet.actor(), 'Android');
  insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
  values (v_vehicle, p_at, 'Status', 'Trip ' || d.ref || ' released (' || v_gate || ') from the phone', fleet.actor());
  return v_gate;
end $$;

grant execute on function fleet.vault_types(), fleet.owner_name(text, integer), fleet.refresh_doc_hold(text, integer),
  fleet.add_vault_version(jsonb), fleet.vault_list(text, integer), fleet.recheck_items(integer, integer, integer, integer),
  fleet.match_scan(jsonb, text), fleet.run_gate_checks(integer, jsonb, jsonb, text, text, text, text),
  fleet.release_dispatch(integer, jsonb, text, text, text) to authenticated;
revoke execute on all functions in schema fleet from anon;
notify pgrst, 'reload schema';
