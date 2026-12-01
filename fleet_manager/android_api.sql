-- Fleet Manager Pro: Android office app access through the Supabase Data API (schema "fleet").
-- Applied by the Windows app (Settings > Mobile app > Enable Android access) while it is connected to the
-- Supabase database. Safe to re-apply. The Windows app connects as the database owner, so the row-level
-- security below never restricts it; it only governs Android (Data API) access.
--
-- Access: a Supabase Auth account whose app_metadata.role is 'office' or 'admin'. Grant it from the Windows app
-- (Settings > Mobile app > Android accounts).

create or replace function fleet.is_office() returns boolean language sql stable as $$
  select coalesce((auth.jwt() -> 'app_metadata' ->> 'role') in ('office', 'admin'), false)
$$;

-- the name recorded on checks and logs: the one the administrator set (app_metadata, which users cannot change),
-- else the account's own name (older accounts), else the username
create or replace function fleet.actor() returns text language sql stable as $$
  select coalesce(nullif(auth.jwt() -> 'app_metadata' ->> 'full_name', ''),
                  nullif(auth.jwt() -> 'user_metadata' ->> 'full_name', ''),
                  replace(auth.jwt() ->> 'email', '@users.fleet.invalid', ''), 'Android user')
$$;

create or replace function fleet.require_office() returns void language plpgsql stable as $$
begin
  if not fleet.is_office() then
    raise exception 'This account has no office access. Ask an administrator to grant it.' using errcode = '42501';
  end if;
end $$;

grant usage on schema fleet to authenticated;
revoke all on schema fleet from anon;

-- documents uploaded from Android live in Storage; the row keeps the path instead of the bytes
alter table fleet.documents add column if not exists storage_path text;

do $$
declare t text;
begin
  -- operational data: office accounts can read and write
  foreach t in array array['vehicles', 'drivers', 'customers', 'dispatches', 'dispatch_lines', 'dispatch_stops',
                           'fuel_logs', 'service_logs',
                           'gps_points', 'vehicle_updates', 'trip_sheets', 'trip_activities', 'driver_training',
                           'dispatch_checks', 'dispatch_handover', 'documents', 'driver_assignments',
                           'work_orders', 'trailers', 'trailer_couplings',
                           'compliance_documents', 'dispatch_verifications', 'pouch_custody', 'trip_events'] loop
    execute format('alter table fleet.%I enable row level security', t);
    execute format('drop policy if exists office_all on fleet.%I', t);
    execute format('create policy office_all on fleet.%I for all to authenticated '
                   'using (fleet.is_office()) with check (fleet.is_office())', t);
    execute format('grant select, insert, update, delete on fleet.%I to authenticated', t);
    execute format('revoke all on fleet.%I from anon', t);
  end loop;
  -- sign-in accounts, settings and integration secrets never leave the database through the API
  foreach t in array array['users', 'app_settings', 'tracking_providers', 'tracking_devices', 'mobile_imports'] loop
    execute format('alter table fleet.%I enable row level security', t);
    execute format('revoke all on fleet.%I from anon, authenticated', t);
  end loop;
end $$;

grant usage, select on all sequences in schema fleet to authenticated;

-- ── release rule, enforced on the table itself ──
-- "No load goes out before the checklist" holds for every writer: Start trip, a dispatch form or save_dispatch
-- sending a status, and direct Data API updates. A trip is In transit only with every check OK or N/A, no open
-- defect and the driver's countersign; it is Completed only after being In transit.
create or replace function fleet.dispatch_gate() returns trigger language plpgsql as $$
begin
  -- copying an existing database or loading demo data keeps history as it is (owner connections only)
  if current_setting('fleet.bulk_copy', true) = 'on' and current_user not in ('anon', 'authenticated') then
    return new;
  end if;
  if new.status = 'In transit' and (tg_op = 'INSERT' or old.status is distinct from 'In transit') then
    if (select count(*) from fleet.dispatch_checks
         where dispatch_id = new.id and status in ('Pass', 'N/A')) < {checklist_count}
       or exists (select 1 from fleet.dispatch_checks where dispatch_id = new.id and status in ('Fail', 'Not checked'))
       or not exists (select 1 from fleet.dispatch_handover where dispatch_id = new.id and acknowledged = 1) then
      raise exception 'Complete the pre-dispatch checklist and get the driver''s countersign before starting the trip'
        using errcode = 'check_violation';
    end if;
    -- gate recheck: the last run of the 6 checks must have passed (PC or phone)
    if not exists (select 1 from fleet.dispatch_verifications where dispatch_id = new.id)
       or exists (select 1 from fleet.dispatch_verifications v where v.dispatch_id = new.id and v.result = 'FAIL'
                    and v.run_no = (select max(run_no) from fleet.dispatch_verifications where dispatch_id = new.id)) then
      raise exception 'Run the gate recheck (6 checks) until every check passes before the trip leaves'
        using errcode = 'check_violation';
    end if;
    -- compliance vault: nothing on DOCUMENT_HOLD / EVALUATION_OVERDUE leaves the yard
    if fleet.hold_reason(new.vehicle_id, new.trailer_id, new.driver_id, new.co_driver_id) <> '' then
      raise exception 'On document hold: %', fleet.hold_reason(new.vehicle_id, new.trailer_id, new.driver_id,
                                                                  new.co_driver_id)
        using errcode = 'check_violation';
    end if;
  end if;
  if new.status = 'Completed' and (tg_op = 'INSERT' or coalesce(old.status, '') not in ('In transit', 'Completed')) then
    raise exception 'Only a trip in transit can be completed (start it first)' using errcode = 'check_violation';
  end if;
  return new;
end $$;

drop trigger if exists dispatch_gate on fleet.dispatches;
create trigger dispatch_gate before insert or update of status on fleet.dispatches
  for each row execute function fleet.dispatch_gate();

-- ── read models for the app (security_invoker: the caller's row-level security applies) ──
-- dropped first: "create or replace view" cannot change existing columns, and d.* / f.* pick up new table columns
drop view if exists fleet.v_dispatches, fleet.v_vehicles, fleet.v_fuel, fleet.v_documents;

create or replace view fleet.v_dispatches with (security_invoker = true) as
  select d.*, v.reg, v.asset_code, coalesce(t.capacity_t, v.capacity_t) as capacity_t, dr.name as driver,
         t.asset_code as trailer_code, t.plate as trailer_plate, co.name as co_driver,
         (select count(*) from fleet.dispatch_lines l where l.dispatch_id = d.id) as line_count,
         (select count(*) from fleet.documents x where x.entity_type = 'dispatch' and x.entity_id = d.id) as doc_count,
         (select count(*) from fleet.dispatch_checks c where c.dispatch_id = d.id and c.status <> 'Not checked') as checks_done,
         (select count(*) from fleet.dispatch_checks c where c.dispatch_id = d.id and c.status = 'Fail') as check_fails
  from fleet.dispatches d join fleet.vehicles v on v.id = d.vehicle_id join fleet.drivers dr on dr.id = d.driver_id
  left join fleet.trailers t on t.id = d.trailer_id left join fleet.drivers co on co.id = d.co_driver_id;

create or replace view fleet.v_vehicles with (security_invoker = true) as
  select v.id, v.reg, v.model, v.vehicle_type, v.capacity_t, v.odometer, v.status, v.home_depot, v.tracker_id,
         v.licence_expiry, v.insurance_expiry, v.cof_expiry, v.last_service_km, v.service_interval_km,
         v.last_service_date, v.service_interval_days, v.assigned_driver_id, rd.name as regular_driver,
         v.asset_code, v.truck_type, ct.id as trailer_id, ct.asset_code as trailer_code, ct.plate as trailer_plate,
         g.ts as last_fix, g.speed as last_speed, g.lat as last_lat, g.lon as last_lon
  from fleet.vehicles v
  left join fleet.drivers rd on rd.id = v.assigned_driver_id
  left join fleet.trailers ct on ct.current_vehicle_id = v.id and ct.status = 'Active'
  left join lateral (select ts, speed, lat, lon from fleet.gps_points p where p.vehicle_id = v.id
                     order by ts desc limit 1) g on true;

create or replace view fleet.v_fuel with (security_invoker = true) as
  select f.*, v.reg, dr.name as driver,
         exists (select 1 from fleet.documents x where x.entity_type = 'fuel' and x.entity_id = f.id
                 and x.doc_type = 'Fuel receipt (POP)') as has_pop
  from fleet.fuel_logs f join fleet.vehicles v on v.id = f.vehicle_id left join fleet.drivers dr on dr.id = f.driver_id;

create or replace view fleet.v_documents with (security_invoker = true) as
  select x.id, x.title, x.doc_type, x.entity_type, x.entity_id, x.filename, x.mime, x.size_bytes, x.expiry_date,
         x.notes, x.uploaded_by, x.uploaded_at, x.source, x.storage_path,
         case x.entity_type
           when 'driver' then 'Driver: ' || (select name from fleet.drivers where id = x.entity_id)
           when 'vehicle' then 'Vehicle: ' || (select reg from fleet.vehicles where id = x.entity_id)
           when 'dispatch' then 'Dispatch: ' || (select ref from fleet.dispatches where id = x.entity_id)
           when 'fuel' then 'Fuel fill: ' || (select v.reg || ' ' || f.date from fleet.fuel_logs f
                                               join fleet.vehicles v on v.id = f.vehicle_id where f.id = x.entity_id)
           when 'trip' then 'Trip sheet #' || x.entity_id
           else 'Company' end as owner
  from fleet.documents x;

grant select on fleet.v_dispatches, fleet.v_vehicles, fleet.v_fuel, fleet.v_documents to authenticated;

-- ── actions (one transaction each, same rules as the Windows app) ──
create or replace function fleet.company_name() returns text language sql stable security definer
  set search_path = fleet as $$
  select case when fleet.is_office() then (select value from fleet.app_settings where key = 'company_name') end
$$;

-- the document hold (compliance vault) of the resources on a dispatch; '' when none is on hold
create or replace function fleet.hold_reason(p_vehicle integer, p_trailer integer, p_driver integer,
                                             p_co_driver integer) returns text language sql stable as $$
  select coalesce(string_agg(x, '; '), '') from (
    select 'Truck ' || coalesce(nullif(asset_code, ''), reg) || ': ' || doc_hold as x from fleet.vehicles
     where id = p_vehicle and coalesce(doc_hold, '') <> ''
    union all select 'Trailer ' || asset_code || ': ' || doc_hold from fleet.trailers
     where id = p_trailer and coalesce(doc_hold, '') <> ''
    union all select 'Driver ' || name || ': ' || doc_hold from fleet.drivers
     where id in (p_driver, p_co_driver) and coalesce(doc_hold, '') <> '') h
$$;

create or replace function fleet.save_dispatch(p jsonb) returns integer language plpgsql as $$
declare
  v_id integer := nullif(p ->> 'id', '')::integer;
  v_lines jsonb := coalesce(p -> 'lines', '[]'::jsonb);
  v_t double precision;
  v_prod text;
  v_old jsonb := '[]'::jsonb;  -- lines before this save: their stop and actual loaded figures are kept
begin
  perform fleet.require_office();
  if coalesce(p ->> 'ref', '') = '' or (p ->> 'vehicle_id') is null or (p ->> 'driver_id') is null then
    raise exception 'Dispatch ref, truck and driver are required';
  end if;
  if jsonb_array_length(v_lines) = 0 then
    raise exception 'A dispatch needs at least one load line';
  end if;
  if fleet.hold_reason((p ->> 'vehicle_id')::integer, nullif(p ->> 'trailer_id', '')::integer,
                       (p ->> 'driver_id')::integer, nullif(p ->> 'co_driver_id', '')::integer) <> '' then
    raise exception 'On document hold: %. Renew the documents in the compliance vault or choose others.',
      fleet.hold_reason((p ->> 'vehicle_id')::integer, nullif(p ->> 'trailer_id', '')::integer,
                        (p ->> 'driver_id')::integer, nullif(p ->> 'co_driver_id', '')::integer);
  end if;
  if exists (select 1 from jsonb_array_elements(v_lines) l where coalesce(l ->> 'product', '') = '') then
    raise exception 'Every load line needs a product';
  end if;
  select coalesce(sum((l ->> 'weight_t')::double precision), 0),
         case when count(distinct l ->> 'product') = 1 then max(l ->> 'product') else 'Mixed' end
    into v_t, v_prod from jsonb_array_elements(v_lines) l;
  if v_id is null then
    insert into fleet.dispatches (ref, date, vehicle_id, driver_id, origin, destination, customer, product_line,
                                  tonnage, distance_km, revenue, driver_cost, toll_cost, other_cost, status, notes,
                                  demand_type, requested_by, requester_contact, order_ref, required_date,
                                  trailer_id, co_driver_id)
    values (p ->> 'ref', p ->> 'date', (p ->> 'vehicle_id')::integer, (p ->> 'driver_id')::integer,
            coalesce(p ->> 'origin', ''), coalesce(p ->> 'destination', ''), coalesce(p ->> 'customer', ''), v_prod,
            round(v_t::numeric, 3), coalesce((p ->> 'distance_km')::double precision, 0),
            coalesce((p ->> 'revenue')::double precision, 0), coalesce((p ->> 'driver_cost')::double precision, 0),
            coalesce((p ->> 'toll_cost')::double precision, 0), coalesce((p ->> 'other_cost')::double precision, 0),
            'Planned', coalesce(p ->> 'notes', ''),  -- a new dispatch always starts Planned
            coalesce(p ->> 'demand_type', ''), coalesce(p ->> 'requested_by', ''),
            coalesce(p ->> 'requester_contact', ''), coalesce(p ->> 'order_ref', ''), nullif(p ->> 'required_date', ''),
            nullif(p ->> 'trailer_id', '')::integer, nullif(p ->> 'co_driver_id', '')::integer)
    returning id into v_id;
  else
    update fleet.dispatches set ref = p ->> 'ref', date = p ->> 'date', vehicle_id = (p ->> 'vehicle_id')::integer,
           driver_id = (p ->> 'driver_id')::integer, origin = coalesce(p ->> 'origin', ''),
           destination = coalesce(p ->> 'destination', ''), customer = coalesce(p ->> 'customer', ''),
           product_line = v_prod, tonnage = round(v_t::numeric, 3),
           distance_km = coalesce((p ->> 'distance_km')::double precision, 0),
           revenue = coalesce((p ->> 'revenue')::double precision, 0),
           driver_cost = coalesce((p ->> 'driver_cost')::double precision, 0),
           toll_cost = coalesce((p ->> 'toll_cost')::double precision, 0),
           other_cost = coalesce((p ->> 'other_cost')::double precision, 0),
           status = coalesce(nullif(p ->> 'status', ''), status), notes = coalesce(p ->> 'notes', ''),
           -- demand fields: only changed when sent (older app versions do not send them)
           demand_type = coalesce(p ->> 'demand_type', demand_type),
           requested_by = coalesce(p ->> 'requested_by', requested_by),
           requester_contact = coalesce(p ->> 'requester_contact', requester_contact),
           order_ref = coalesce(p ->> 'order_ref', order_ref),
           required_date = case when p ? 'required_date' then nullif(p ->> 'required_date', '') else required_date end,
           trailer_id = case when p ? 'trailer_id' then nullif(p ->> 'trailer_id', '')::integer else trailer_id end,
           co_driver_id = case when p ? 'co_driver_id' then nullif(p ->> 'co_driver_id', '')::integer else co_driver_id end
     where id = v_id;
    if not found then raise exception 'Dispatch % not found', v_id; end if;
    select coalesce(jsonb_agg(to_jsonb(l)), '[]'::jsonb) into v_old from fleet.dispatch_lines l where dispatch_id = v_id;
    delete from fleet.dispatch_lines where dispatch_id = v_id;
  end if;
  insert into fleet.dispatch_lines (dispatch_id, line_no, product, description, unit, quantity, weight_t, notes,
                                    stop_no, loaded_qty, loaded_weight_t)
  select v_id, x.ord::integer, x.l ->> 'product', coalesce(x.l ->> 'description', ''), coalesce(x.l ->> 'unit', 't'),
         coalesce((x.l ->> 'quantity')::double precision, 0), coalesce((x.l ->> 'weight_t')::double precision, 0),
         coalesce(x.l ->> 'notes', ''),
         coalesce((o ->> 'stop_no')::integer, 1),
         case when o ->> 'product' = x.l ->> 'product' then (o ->> 'loaded_qty')::double precision end,
         case when o ->> 'product' = x.l ->> 'product' then (o ->> 'loaded_weight_t')::double precision end
    from jsonb_array_elements(v_lines) with ordinality as x(l, ord)
    left join lateral (select e as o from jsonb_array_elements(v_old) e
                        where (e ->> 'line_no')::integer = x.ord::integer limit 1) prev on true;
  return v_id;
end $$;

-- actual loaded at Start trip: [{line_no, loaded_qty, loaded_weight_t}], before the trip leaves (as on Windows)
create or replace function fleet.record_loaded(p_id integer, p_lines jsonb, p_at text) returns double precision
language plpgsql as $$
declare v_total double precision;
begin
  perform fleet.require_office();
  if not exists (select 1 from fleet.dispatches where id = p_id and status in ('Planned', 'In transit')) then
    raise exception 'Actual loaded can only be recorded on a planned or started trip';
  end if;
  update fleet.dispatch_lines l set loaded_qty = (x ->> 'loaded_qty')::double precision,
         loaded_weight_t = round(((x ->> 'loaded_weight_t')::double precision)::numeric, 3)
    from jsonb_array_elements(coalesce(p_lines, '[]'::jsonb)) x
   where l.dispatch_id = p_id and l.line_no = (x ->> 'line_no')::integer;
  select coalesce(sum(coalesce(loaded_weight_t, weight_t)), 0) into v_total from fleet.dispatch_lines
   where dispatch_id = p_id;
  update fleet.dispatches set loaded_t = round(v_total::numeric, 3), loaded_at = p_at, loaded_by = fleet.actor()
   where id = p_id;
  return v_total;
end $$;

-- a truck's regular driver, with history; a driver is the regular driver of one truck at a time
create or replace function fleet.set_regular_driver(p_vehicle integer, p_driver integer) returns void
language plpgsql as $$
declare v_day text := to_char(now(), 'YYYY-MM-DD');
begin
  perform fleet.require_office();
  if (select assigned_driver_id from fleet.vehicles where id = p_vehicle) is not distinct from p_driver then return; end if;
  update fleet.driver_assignments set to_date = v_day where vehicle_id = p_vehicle and to_date is null;
  if p_driver is not null then
    update fleet.driver_assignments set to_date = v_day
     where to_date is null and vehicle_id in (select id from fleet.vehicles where assigned_driver_id = p_driver);
    update fleet.vehicles set assigned_driver_id = null where assigned_driver_id = p_driver;
    insert into fleet.driver_assignments (vehicle_id, driver_id, from_date, assigned_by)
    values (p_vehicle, p_driver, v_day, fleet.actor());
  end if;
  update fleet.vehicles set assigned_driver_id = p_driver where id = p_vehicle;
  insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
  values (p_vehicle, to_char(now(), 'YYYY-MM-DD HH24:MI:SS'), 'Note',
          coalesce('Regular driver: ' || (select name from fleet.drivers where id = p_driver), 'Regular driver removed'),
          fleet.actor());
end $$;

create or replace function fleet.start_trip(p_id integer, p_at text) returns void language plpgsql as $$
declare d fleet.dispatches;
begin
  perform fleet.require_office();
  -- no load goes out before both checklists are complete, without open defects, and countersigned by the driver
  if (select count(*) from fleet.dispatch_checks where dispatch_id = p_id and status in ('Pass', 'N/A')) < {checklist_count}
     or exists (select 1 from fleet.dispatch_checks where dispatch_id = p_id and status in ('Fail', 'Not checked'))
     or not exists (select 1 from fleet.dispatch_handover where dispatch_id = p_id and acknowledged = 1) then
    raise exception 'Complete the pre-dispatch checklist and get the driver''s countersign before starting the trip';
  end if;
  -- release record as on Windows: plan snapshot, gate pass number, who released it, trailer pouch issued
  -- (the phone's own 6-check gate recheck comes with camera scanning; the PC runs it before release)
  update fleet.dispatches set status = 'In transit', started_at = p_at,
         planned_vehicle_id = coalesce(planned_vehicle_id, vehicle_id),
         planned_trailer_id = case when planned_vehicle_id is null then trailer_id else planned_trailer_id end,
         planned_driver_id = coalesce(planned_driver_id, driver_id),
         planned_co_driver_id = case when planned_driver_id is null then co_driver_id else planned_co_driver_id end,
         released_at = p_at, released_by = fleet.actor(),
         gate_pass_no = coalesce(gate_pass_no, 'GP-' || to_char(p_at::date, 'YYMMDD') || '-' || lpad((
           select count(*) + 1 from fleet.dispatches x
            where x.gate_pass_no like 'GP-' || to_char(p_at::date, 'YYMMDD') || '-%')::text, 2, '0'))
   where id = p_id and status = 'Planned'
  returning * into d;
  if d.id is null then raise exception 'Only a planned dispatch can be started'; end if;
  if d.trailer_id is not null then
    if exists (select 1 from fleet.trailers where id = d.trailer_id and pouch_status = 'ISSUED_TO_DRIVER'
               and pouch_dispatch_id is distinct from d.id) then
      raise exception 'The original document pouch of this trailer is still out on another trip: return it to the safe';
    end if;
    update fleet.trailers set pouch_status = 'ISSUED_TO_DRIVER', pouch_dispatch_id = d.id where id = d.trailer_id;
    insert into fleet.pouch_custody (trailer_id, dispatch_id, status, at, by_user, driver_id)
    values (d.trailer_id, d.id, 'ISSUED_TO_DRIVER', p_at, fleet.actor(), d.driver_id);
  end if;
  update fleet.dispatches set trip_state = 'DISPATCHED_EN_ROUTE', trip_state_at = p_at where id = d.id;
  insert into fleet.trip_events (dispatch_id, event_type, at, details, reported_by, source)
  values (d.id, 'DEPARTED', p_at, 'gate pass ' || d.gate_pass_no, fleet.actor(), 'Android');
  insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
  values (d.vehicle_id, p_at, 'Status', 'Trip ' || d.ref || ' released (' || d.gate_pass_no || '): ' || d.origin
          || ' to ' || d.destination, fleet.actor());
end $$;

-- live trip events from the phone (same states and 24-hour accident clock as trips.py on Windows)
create or replace function fleet.log_trip_event(p_id integer, p_type text, p_at text, p_location text,
                                                p_details text, p_delay_mins double precision) returns void
language plpgsql as $$
declare
  d fleet.dispatches;
  v_state text := case p_type when 'CHECKPOINT' then 'AT_CHECKPOINT_DELAYED' when 'DELAY' then 'AT_CHECKPOINT_DELAYED'
                    when 'RESUMED' then 'DISPATCHED_EN_ROUTE' when 'BREAKDOWN' then 'BREAKDOWN_HOLD'
                    when 'BREAKDOWN_CLEARED' then 'DISPATCHED_EN_ROUTE' when 'ACCIDENT' then 'ACCIDENT_ALERT'
                    when 'ARRIVED_DESTINATION' then 'DISPATCHED_EN_ROUTE' when 'RETURNED_BASE' then 'RETURNED_PENDING_TRIPSHEET'
                    end;
begin
  perform fleet.require_office();
  if p_type not in ('CHECKPOINT', 'DELAY', 'RESUMED', 'BREAKDOWN', 'BREAKDOWN_CLEARED', 'ACCIDENT',
                    'ARRIVED_DESTINATION', 'RETURNED_BASE', 'NOTE') then
    raise exception 'Unknown trip event %', p_type;
  end if;
  if p_type = 'ACCIDENT' and coalesce(trim(p_details), '') = '' then
    raise exception 'Describe the accident (what happened, injuries, damage)';
  end if;
  select * into d from fleet.dispatches where id = p_id;
  if d.id is null or d.status <> 'In transit' then raise exception 'Trip events can only be logged on a trip in transit'; end if;
  insert into fleet.trip_events (dispatch_id, event_type, at, location, details, delay_mins, report_due_at, reported_by, source)
  values (p_id, p_type, p_at, coalesce(p_location, ''), coalesce(p_details, ''), coalesce(p_delay_mins, 0),
          case when p_type = 'ACCIDENT' then to_char(p_at::timestamp + interval '24 hours', 'YYYY-MM-DD HH24:MI:SS') end,
          fleet.actor(), 'Android');
  if v_state is not null then
    update fleet.dispatches set trip_state = v_state, trip_state_at = p_at where id = p_id;
  end if;
  insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
  values (d.vehicle_id, p_at, case when v_state is null then 'Note' else 'Status' end,
          'Trip ' || d.ref || ': ' || lower(replace(p_type, '_', ' ')) ||
          case when coalesce(p_location, '') <> '' then ' at ' || p_location else '' end, fleet.actor());
end $$;

create or replace function fleet.complete_trip(p_id integer, p_at text, p_start double precision,
    p_end double precision, p_fuel_l double precision, p_fuel_cost double precision, p_delivered boolean,
    p_notes text) returns void language plpgsql as $$
declare
  d fleet.dispatches;
  km double precision := p_end - p_start;
  note text := case when p_delivered then 'Delivered in full. ' else 'Delivery exception. ' end || coalesce(p_notes, '');
  sheet integer;
begin
  perform fleet.require_office();
  if p_end < p_start then raise exception 'End odometer cannot be lower than the start odometer'; end if;
  select * into d from fleet.dispatches where id = p_id for update;
  if d.id is null or d.status <> 'In transit' then
    raise exception 'Only a trip in transit can be completed (start it first)';
  end if;
  update fleet.dispatches set status = 'Completed', completed_at = p_at, completed_by = fleet.actor(),
         trip_state = 'RETURNED_PENDING_TRIPSHEET', trip_state_at = p_at,
         planned_km = coalesce(planned_km, distance_km),
         distance_km = case when km > 0 then km else distance_km end,
         notes = case when coalesce(notes, '') = '' then note else notes || ' | ' || note end
   where id = p_id;
  select id into sheet from fleet.trip_sheets where dispatch_id = p_id order by id desc limit 1;
  if sheet is null then
    insert into fleet.trip_sheets (dispatch_id, vehicle_id, driver_id, date, start_odometer, end_odometer, fuel_litres,
                                   fuel_cost, notes, status, source)
    values (p_id, d.vehicle_id, d.driver_id, left(p_at, 10), p_start, p_end, p_fuel_l, p_fuel_cost, note, 'Closed',
            'Android');
  else
    update fleet.trip_sheets set date = left(p_at, 10), start_odometer = p_start, end_odometer = p_end,
           fuel_litres = p_fuel_l, fuel_cost = p_fuel_cost, notes = note, status = 'Closed' where id = sheet;
  end if;
  update fleet.vehicles set odometer = greatest(odometer, p_end) where id = d.vehicle_id;
  insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
  values (d.vehicle_id, p_at, 'Note', 'Trip ' || d.ref || ' completed: ' || round(km::numeric) || ' km, '
          || case when p_delivered then 'delivered in full' else 'delivery exception' end, fleet.actor());
end $$;

create or replace function fleet.ensure_checks(p_dispatch integer) returns void language sql as $$
  insert into fleet.dispatch_checks (dispatch_id, category, item)
  select p_dispatch, c.category, c.item from (values {checklist_values}) as c(category, item)
  on conflict (dispatch_id, item) do nothing
$$;

create or replace function fleet.set_check(p_dispatch integer, p_item text, p_status text, p_note text, p_at text)
returns void language plpgsql as $$
begin
  perform fleet.require_office();
  if p_status not in ('Pass', 'Fail', 'N/A', 'Not checked') then raise exception 'Unknown check result %', p_status; end if;
  if p_status = 'Fail' and coalesce(trim(p_note), '') = '' then raise exception 'Describe the defect in the note'; end if;
  perform fleet.ensure_checks(p_dispatch);
  update fleet.dispatch_checks
     set status = p_status, notes = coalesce(p_note, ''),
         checked_by = case when p_status = 'Not checked' then '' else fleet.actor() end,
         checked_at = case when p_status = 'Not checked' then null else p_at end
   where dispatch_id = p_dispatch and item = p_item;
  if not found then raise exception 'Unknown checklist item %', p_item; end if;
end $$;

create or replace function fleet.tick_all(p_dispatch integer, p_category text, p_at text) returns void language plpgsql as $$
begin
  perform fleet.require_office();
  perform fleet.ensure_checks(p_dispatch);
  update fleet.dispatch_checks set status = 'Pass', checked_by = fleet.actor(), checked_at = p_at
   where dispatch_id = p_dispatch and category = p_category and status <> 'Fail';  -- never hides a defect
end $$;

-- driver countersign of the checklist (the driver signs on the office phone or tablet)
create or replace function fleet.countersign(p_dispatch integer, p_on boolean, p_at text) returns void
language plpgsql as $$
declare v_driver text;
begin
  perform fleet.require_office();
  select dr.name into v_driver from fleet.dispatches d join fleet.drivers dr on dr.id = d.driver_id
   where d.id = p_dispatch;
  if v_driver is null then raise exception 'Dispatch not found'; end if;
  insert into fleet.dispatch_handover (dispatch_id, handed_over_by, taken_over_by, inspected_by, acknowledged,
                                       acknowledged_at, notes)
  values (p_dispatch, fleet.actor(), v_driver, fleet.actor(), case when p_on then 1 else 0 end,
          case when p_on then p_at end, '')
  on conflict (dispatch_id) do update set handed_over_by = excluded.handed_over_by,
    taken_over_by = excluded.taken_over_by, inspected_by = excluded.inspected_by,
    acknowledged = excluded.acknowledged, acknowledged_at = excluded.acknowledged_at;
end $$;

create or replace function fleet.add_document(p jsonb) returns integer language plpgsql as $$
declare v_id integer;
begin
  perform fleet.require_office();
  if coalesce(p ->> 'storage_path', '') = '' then raise exception 'Upload the file first'; end if;
  insert into fleet.documents (title, doc_type, entity_type, entity_id, filename, mime, size_bytes, expiry_date,
                               notes, uploaded_by, uploaded_at, source, storage_path)
  values (coalesce(nullif(p ->> 'title', ''), p ->> 'filename'), coalesce(p ->> 'doc_type', 'Other'),
          coalesce(p ->> 'entity_type', 'general'), (p ->> 'entity_id')::integer, p ->> 'filename',
          coalesce(p ->> 'mime', 'application/octet-stream'), coalesce((p ->> 'size_bytes')::integer, 0),
          nullif(p ->> 'expiry_date', ''), coalesce(p ->> 'notes', ''), fleet.actor(), p ->> 'uploaded_at', 'Android',
          p ->> 'storage_path')
  returning id into v_id;
  return v_id;
end $$;

create or replace function fleet.add_fuel(p jsonb) returns integer language plpgsql as $$
declare v_id integer; v_reg text;
begin
  perform fleet.require_office();
  if coalesce(p ->> 'storage_path', '') = '' then
    raise exception 'A fuel receipt (POP) photo is required for every fuel fill';
  end if;
  if coalesce((p ->> 'litres')::double precision, 0) <= 0 then raise exception 'Litres must be greater than zero'; end if;
  insert into fleet.fuel_logs (vehicle_id, driver_id, date, litres, cost, odometer, station, source)
  values ((p ->> 'vehicle_id')::integer, (p ->> 'driver_id')::integer, p ->> 'date',
          (p ->> 'litres')::double precision, coalesce((p ->> 'cost')::double precision, 0),
          coalesce((p ->> 'odometer')::double precision, 0), coalesce(p ->> 'station', ''), 'Android')
  returning id into v_id;
  update fleet.vehicles set odometer = greatest(odometer, coalesce((p ->> 'odometer')::double precision, 0))
   where id = (p ->> 'vehicle_id')::integer returning reg into v_reg;
  perform fleet.add_document(p || jsonb_build_object('doc_type', 'Fuel receipt (POP)', 'entity_type', 'fuel',
                                                     'entity_id', v_id, 'title', 'Fuel receipt ' || v_reg || ' ' || (p ->> 'date')));
  insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
  values ((p ->> 'vehicle_id')::integer, p ->> 'uploaded_at', 'Fuel',
          (p ->> 'litres') || ' L at ' || coalesce(nullif(p ->> 'station', ''), 'unknown station') || ' (Android)',
          fleet.actor());
  return v_id;
end $$;

create or replace function fleet.document_content(p_id integer) returns jsonb language sql stable as $$
  select jsonb_build_object('filename', filename, 'mime', mime, 'storage_path', storage_path,
                            'base64', case when content is null then null else encode(content, 'base64') end)
  from fleet.documents where id = p_id and fleet.is_office()
$$;

create or replace function fleet.dashboard(p_today text) returns jsonb language sql stable as $$
  select case when fleet.is_office() then jsonb_build_object(
    'active_vehicles', (select count(*) from fleet.vehicles where status = 'Active'),
    'in_workshop', (select count(*) from fleet.vehicles where status = 'In workshop'),
    'planned', (select count(*) from fleet.dispatches where status = 'Planned'),
    'in_transit', (select count(*) from fleet.dispatches where status = 'In transit'),
    'completed_today', (select count(*) from fleet.dispatches where status = 'Completed' and left(completed_at, 10) = p_today),
    'tonnes_open', (select coalesce(sum(tonnage), 0) from fleet.dispatches where status in ('Planned', 'In transit')),
    'fuel_without_pop', (select count(*) from fleet.v_fuel where not has_pop),
    -- uploaded documents plus licence / insurance / COF / medical dates on truck and driver records,
    -- one per owner and type (latest date wins, as on Windows)
    'docs_expiring', (select count(*) from (
        select max(x) as x from (
          select 'vehicle' as et, id as eid, 'Vehicle licence' as t, licence_expiry as x
            from fleet.vehicles where status <> 'Retired'
          union all select 'vehicle', id, 'Insurance', insurance_expiry from fleet.vehicles where status <> 'Retired'
          union all select 'vehicle', id, 'Certificate of fitness', cof_expiry from fleet.vehicles where status <> 'Retired'
          union all select 'driver', id, 'Driver licence', licence_expiry from fleet.drivers where status = 'Active'
          union all select 'driver', id, 'Medical certificate', medical_expiry from fleet.drivers where status = 'Active'
          union all select entity_type, coalesce(entity_id, -id), doc_type, expiry_date from fleet.documents
        ) e where coalesce(x, '') <> '' group by et, eid, t) q
      where x <= to_char(p_today::date + 30, 'YYYY-MM-DD')),
    'checks_incomplete', (select count(*) from fleet.v_dispatches where status = 'Planned' and checks_done < {checklist_count})
  ) end
$$;

grant execute on function fleet.is_office(), fleet.actor(), fleet.company_name(), fleet.save_dispatch(jsonb),
  fleet.start_trip(integer, text), fleet.complete_trip(integer, text, double precision, double precision,
  double precision, double precision, boolean, text), fleet.ensure_checks(integer),
  fleet.set_check(integer, text, text, text, text), fleet.tick_all(integer, text, text),
  fleet.countersign(integer, boolean, text), fleet.add_document(jsonb),
  fleet.add_fuel(jsonb), fleet.document_content(integer), fleet.dashboard(text),
  fleet.record_loaded(integer, jsonb, text), fleet.set_regular_driver(integer, integer),
  fleet.hold_reason(integer, integer, integer, integer),
  fleet.log_trip_event(integer, text, text, text, text, double precision) to authenticated;
revoke execute on all functions in schema fleet from anon;

-- Storage: office accounts may upload and read anything in the private bucket
do $$
begin
  if to_regclass('storage.objects') is not null then
    insert into storage.buckets (id, name, public, file_size_limit)
    values ('fleet-uploads', 'fleet-uploads', false, 15728640) on conflict (id) do nothing;
    drop policy if exists "office uploads" on storage.objects;
    create policy "office uploads" on storage.objects for insert to authenticated
      with check (bucket_id = 'fleet-uploads' and fleet.is_office());
    drop policy if exists "office reads uploads" on storage.objects;
    create policy "office reads uploads" on storage.objects for select to authenticated
      using (bucket_id = 'fleet-uploads' and fleet.is_office());
  end if;
end $$;

notify pgrst, 'reload schema';
