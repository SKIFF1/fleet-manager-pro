-- Management functions for the Android office app: add/edit trucks and drivers, and reports.
-- Installed together with android_api.sql by "Enable Android access". The report rules match the Windows app
-- (fleet_manager/analysis.py and Analytics.vehicle_kpis); tests compare both on the same data.

-- next free asset code for a prefix (HRS / RGD / TRL), as assets.next_code on Windows
create or replace function fleet.next_asset_code(p_prefix text) returns text language sql stable as $$
  select p_prefix || '-' || lpad((coalesce(max(substring(c from '-(\d+)$')::integer), 0) + 1)::text, 3, '0')
  from (select asset_code as c from fleet.vehicles union all select asset_code from fleet.trailers) codes
  where c like p_prefix || '-%' and c ~ ('^' || p_prefix || '-\d+$')
$$;

create or replace function fleet.save_vehicle(p jsonb) returns integer language plpgsql as $$
declare
  v_id integer := nullif(p ->> 'id', '')::integer;
  v_reg text := upper(trim(coalesce(p ->> 'reg', '')));
  v_type text := coalesce(nullif(p ->> 'truck_type', ''), 'Rigid_Truck');
  v_code text := upper(trim(coalesce(p ->> 'asset_code', '')));
begin
  perform fleet.require_office();
  if v_reg = '' then raise exception 'Plate number is required'; end if;
  if v_type not in ('Tractor_Horse', 'Rigid_Truck') then raise exception 'Unknown truck type %', v_type; end if;
  if v_code <> '' and v_code !~ '^[A-Z]{2,4}-\d{3,5}$' then
    raise exception 'Asset code: 2-4 letters, a dash and a number, e.g. HRS-001';
  end if;
  if v_id is null then
    if v_code = '' then
      v_code := fleet.next_asset_code(case when v_type = 'Tractor_Horse' then 'HRS' else 'RGD' end);
    end if;
    insert into fleet.vehicles (reg, asset_code, truck_type, model, vehicle_type, capacity_t, odometer, home_depot,
                                tracker_id, speed_limit_kmh, licence_expiry, insurance_expiry, cof_expiry, status)
    values (v_reg, v_code, v_type, coalesce(p ->> 'model', ''), coalesce(nullif(p ->> 'vehicle_type', ''), 'Heavy duty'),
            coalesce(nullif(p ->> 'capacity_t', '')::double precision, 0),
            coalesce(nullif(p ->> 'odometer', '')::double precision, 0), coalesce(p ->> 'home_depot', ''),
            coalesce(p ->> 'tracker_id', ''), coalesce(nullif(p ->> 'speed_limit_kmh', '')::double precision, 80),
            nullif(p ->> 'licence_expiry', ''), nullif(p ->> 'insurance_expiry', ''), nullif(p ->> 'cof_expiry', ''),
            coalesce(nullif(p ->> 'status', ''), 'Active'))
    returning id into v_id;
    insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
    values (v_id, to_char(now(), 'YYYY-MM-DD HH24:MI:SS'), 'Note', 'Vehicle added from the Android app', fleet.actor());
  else
    update fleet.vehicles set reg = v_reg, model = coalesce(p ->> 'model', model),
           asset_code = coalesce(nullif(v_code, ''), asset_code),
           truck_type = coalesce(nullif(p ->> 'truck_type', ''), truck_type),
           vehicle_type = coalesce(nullif(p ->> 'vehicle_type', ''), vehicle_type),
           capacity_t = coalesce(nullif(p ->> 'capacity_t', '')::double precision, capacity_t),
           -- the odometer only moves forward
           odometer = greatest(odometer, coalesce(nullif(p ->> 'odometer', '')::double precision, odometer)),
           home_depot = coalesce(p ->> 'home_depot', home_depot), tracker_id = coalesce(p ->> 'tracker_id', tracker_id),
           speed_limit_kmh = coalesce(nullif(p ->> 'speed_limit_kmh', '')::double precision, speed_limit_kmh),
           licence_expiry = nullif(p ->> 'licence_expiry', ''), insurance_expiry = nullif(p ->> 'insurance_expiry', ''),
           cof_expiry = nullif(p ->> 'cof_expiry', ''), status = coalesce(nullif(p ->> 'status', ''), status)
     where id = v_id;
    if not found then raise exception 'Vehicle not found'; end if;
    insert into fleet.vehicle_updates (vehicle_id, ts, kind, message, author)
    values (v_id, to_char(now(), 'YYYY-MM-DD HH24:MI:SS'), 'Note', 'Vehicle details updated from the Android app',
            fleet.actor());
  end if;
  return v_id;
exception when unique_violation then
  raise exception 'Plate % or asset code % is already in the fleet', v_reg, v_code;
end $$;

create or replace function fleet.save_driver(p jsonb) returns integer language plpgsql as $$
declare v_id integer := nullif(p ->> 'id', '')::integer;
begin
  perform fleet.require_office();
  if coalesce(trim(p ->> 'name'), '') = '' then raise exception 'The driver''s name is required'; end if;
  if v_id is null then
    insert into fleet.drivers (name, licence_no, licence_class, licence_expiry, medical_expiry, phone, email, status)
    values (trim(p ->> 'name'), coalesce(p ->> 'licence_no', ''), coalesce(p ->> 'licence_class', ''),
            nullif(p ->> 'licence_expiry', ''), nullif(p ->> 'medical_expiry', ''), coalesce(p ->> 'phone', ''),
            lower(trim(coalesce(p ->> 'email', ''))), coalesce(nullif(p ->> 'status', ''), 'Active'))
    returning id into v_id;
  else
    update fleet.drivers set name = trim(p ->> 'name'), licence_no = coalesce(p ->> 'licence_no', licence_no),
           licence_class = coalesce(p ->> 'licence_class', licence_class),
           licence_expiry = nullif(p ->> 'licence_expiry', ''), medical_expiry = nullif(p ->> 'medical_expiry', ''),
           phone = coalesce(p ->> 'phone', phone), email = lower(trim(coalesce(p ->> 'email', email))),
           status = coalesce(nullif(p ->> 'status', ''), status)
     where id = v_id;
    if not found then raise exception 'Driver not found'; end if;
  end if;
  return v_id;
end $$;

-- Driver behaviour for one dispatch: GPS overspeeding against the truck's limit plus non-compliance, score 0-100.
create or replace function fleet.trip_behaviour(p_id integer) returns jsonb language plpgsql stable as $$
declare
  d record;
  lim double precision;
  w_start text;
  w_end text;
  ev integer := 0;
  mx double precision := 0;
  mins double precision := 0;
  pts integer := 0;
  ok_checks integer;
  fails integer;
  ack integer;
  major text[] := '{}';
  minor text[] := '{}';
  n_failed integer;
  n_partial integer;
  sh record;
  avg_kmpl double precision;
  trip_kmpl double precision;
begin
  select di.*, v.speed_limit_kmh, v.capacity_t into d
    from fleet.dispatches di join fleet.vehicles v on v.id = di.vehicle_id where di.id = p_id;
  if d.id is null then return null; end if;
  lim := coalesce(nullif(d.speed_limit_kmh, 0), 80);
  w_start := replace(coalesce(d.started_at, d.date || ' 00:00:00'), 'T', ' ');
  w_end := replace(coalesce(d.completed_at, case when d.started_at is null then d.date || ' 23:59:59'
                                                 else to_char(now(), 'YYYY-MM-DD HH24:MI:SS') end), 'T', ' ');
  if d.status in ('In transit', 'Completed') then
    with g as (
      select ts, speed, speed > lim + 5 as fast, lag(speed > lim + 5) over (order by ts) as prev_fast,
             lead(ts) over (order by ts) as next_ts
        from fleet.gps_points where vehicle_id = d.vehicle_id and ts between w_start and w_end)
    select count(*), coalesce(max(speed), 0), count(*) filter (where fast and not coalesce(prev_fast, false)),
           coalesce(sum(case when fast then least(greatest(coalesce(
             extract(epoch from (next_ts::timestamp - ts::timestamp)) / 60, 15), 0), 15) end), 0)
      into pts, mx, ev, mins from g;
  end if;
  select count(*) filter (where status in ('Pass', 'N/A')), count(*) filter (where status = 'Fail')
    into ok_checks, fails from fleet.dispatch_checks where dispatch_id = p_id;
  if d.status in ('In transit', 'Completed') then
    if ok_checks < {checklist_count} then
      major := major || format('Left with checklist incomplete (%s/{checklist_count})', ok_checks);
    end if;
    select acknowledged into ack from fleet.dispatch_handover where dispatch_id = p_id;
    if coalesce(ack, 0) <> 1 then major := major || 'No driver countersign'::text; end if;
  end if;
  if fails > 0 then minor := minor || format('%s checklist defect(s)', fails); end if;
  if coalesce(d.capacity_t, 0) > 0 and coalesce(d.tonnage, 0) > d.capacity_t then
    major := major || format('Overloaded %s t on %s t', round(d.tonnage::numeric, 1), round(d.capacity_t::numeric, 1));
  end if;
  if d.status = 'Completed' then
    if not exists (select 1 from fleet.documents where entity_type = 'dispatch' and entity_id = p_id
                   and doc_type = 'Delivery note / POD') then
      minor := minor || 'No proof of delivery'::text;
    end if;
    select count(*) filter (where status = 'Failed'), count(*) filter (where status = 'Partial')
      into n_failed, n_partial from fleet.dispatch_stops where dispatch_id = p_id;
    if n_failed > 0 then major := major || format('%s failed delivery(ies)', n_failed); end if;
    if n_partial > 0 then minor := minor || format('%s partial delivery(ies)', n_partial); end if;
    select variance_pct, gps_km, fuel_litres, start_odometer, end_odometer into sh
      from fleet.trip_sheets where dispatch_id = p_id order by id desc limit 1;
    if coalesce(sh.gps_km, 0) <> 0 and abs(coalesce(sh.variance_pct, 0)) > 15 then
      minor := minor || format('Mileage variance %s%s%% vs GPS', case when sh.variance_pct >= 0 then '+' else '' end,
                               round(sh.variance_pct::numeric));
    end if;
    if coalesce(sh.fuel_litres, 0) > 0 then
      trip_kmpl := (coalesce(sh.end_odometer, 0) - coalesce(sh.start_odometer, 0)) / sh.fuel_litres;
      with f as (select odometer, litres, row_number() over (order by odometer) as rn
                   from fleet.fuel_logs where vehicle_id = d.vehicle_id)
      select case when count(*) >= 2 then (max(odometer) - min(odometer)) / nullif(sum(litres) filter (where rn > 1), 0)
             end into avg_kmpl from f;
      if coalesce(avg_kmpl, 0) > 0 and trip_kmpl > 0 and (trip_kmpl / avg_kmpl - 1) * 100 < -20 then
        minor := minor || format('Fuel economy %s km/L vs truck average %s', to_char(trip_kmpl, 'FM9990.00'),
                                 to_char(avg_kmpl, 'FM9990.00'));
      end if;
    end if;
  end if;
  return jsonb_build_object('events', ev, 'max_speed', mx, 'minutes_over', mins, 'points', pts, 'limit', lim,
                            'major', to_jsonb(major), 'minor', to_jsonb(minor),
                            'score', greatest(0, 100 - 8 * ev - 10 * cardinality(major) - 5 * cardinality(minor)));
end $$;

create or replace function fleet.rating(p_score double precision) returns text language sql immutable as $$
  select case when p_score >= 90 then 'Good' when p_score >= 75 then 'Watch' else 'Poor' end
$$;

-- Per-truck figures for a period, the same sums as the Windows app's vehicle KPIs.
create or replace function fleet.truck_figures(p_start text, p_end text, p_vehicle integer default null)
returns table (vid integer, reg text, trips bigint, km double precision, tonnes double precision,
               load_factor double precision, fuel_l double precision, fuel_cost double precision,
               maint double precision, other_cost double precision, revenue double precision)
language sql stable as $$
  select v.id, v.reg,
         (select count(*) from fleet.dispatches d where d.vehicle_id = v.id and d.date between p_start and p_end
            and d.status <> 'Cancelled'),
         (select coalesce(sum(d.distance_km), 0) from fleet.dispatches d where d.vehicle_id = v.id
            and d.date between p_start and p_end and d.status <> 'Cancelled'),
         (select coalesce(sum(d.tonnage), 0) from fleet.dispatches d where d.vehicle_id = v.id
            and d.date between p_start and p_end and d.status <> 'Cancelled'),
         (select coalesce(avg(d.tonnage / v.capacity_t * 100), 0) from fleet.dispatches d where d.vehicle_id = v.id
            and d.date between p_start and p_end and d.status <> 'Cancelled' and v.capacity_t > 0),
         (select coalesce(sum(f.litres), 0) from fleet.fuel_logs f where f.vehicle_id = v.id
            and f.date between p_start and p_end),
         (select coalesce(sum(f.cost), 0) from fleet.fuel_logs f where f.vehicle_id = v.id
            and f.date between p_start and p_end),
         (select coalesce(sum(s.cost), 0) from fleet.service_logs s where s.vehicle_id = v.id
            and s.date between p_start and p_end),
         (select coalesce(sum(d.driver_cost + d.toll_cost + d.other_cost), 0) from fleet.dispatches d
            where d.vehicle_id = v.id and d.date between p_start and p_end and d.status <> 'Cancelled'),
         (select coalesce(sum(d.revenue), 0) from fleet.dispatches d where d.vehicle_id = v.id
            and d.date between p_start and p_end and d.status <> 'Cancelled')
    from fleet.vehicles v where p_vehicle is null or v.id = p_vehicle
$$;

-- Reports for the phone: {"title", "columns": [...], "rows": [[...], ...]}. p_name: fleet | trucks | months |
-- drivers | trips.
create or replace function fleet.report(p_name text, p_start text, p_end text, p_vehicle integer default null)
returns jsonb language plpgsql stable as $$
declare
  r jsonb;
  cols text[];
begin
  perform fleet.require_office();
  if p_name = 'trucks' then
    cols := array['Vehicle', 'Trips', 'Loads (t)', 'Distance km', 'Load factor %', 'Fuel L', 'km/L', 'Fuel cost',
                  'Maintenance', 'Driver, tolls & other', 'Total expenses', 'Revenue', 'Margin', 'Margin %',
                  'Cost/km', 'Cost/kg', 'Cost/km vs fleet %'];
    with t as (select *, fuel_cost + maint + other_cost as total from fleet.truck_figures(p_start, p_end, p_vehicle)),
         a as (select sum(f.fuel_cost + f.maint + f.other_cost) filter (where f.trips > 0)
                        / nullif(sum(f.km) filter (where f.trips > 0), 0) as avg_ckm
                 from fleet.truck_figures(p_start, p_end, null) f)
    select coalesce(jsonb_agg(jsonb_build_array(
             reg, trips, round(tonnes::numeric, 2), round(km::numeric, 1), round(load_factor::numeric, 1),
             round(fuel_l::numeric, 1), round((km / nullif(fuel_l, 0))::numeric, 2), round(fuel_cost::numeric, 2),
             round(maint::numeric, 2), round(other_cost::numeric, 2), round(total::numeric, 2),
             round(revenue::numeric, 2), round((revenue - total)::numeric, 2),
             round(((revenue - total) / nullif(revenue, 0) * 100)::numeric, 1),
             round((total / nullif(km, 0))::numeric, 2), round((total / nullif(tonnes * 1000, 0))::numeric, 4),
             round(((total / nullif(km, 0)) / nullif(a.avg_ckm, 0) * 100 - 100)::numeric, 1)) order by reg), '[]')
      into r from t, a;
  elsif p_name = 'months' then
    cols := array['Month', 'Trips', 'Completed', 'Distance km', 'Loads (t)', 'Deliveries', 'Delivered in full %',
                  'Fuel L', 'km/L', 'Total expenses', 'Revenue', 'Margin', 'Margin %', 'Cost/km', 'Cost/kg',
                  'Overspeed events',
                  'Non-compliance', 'Avg driver score'];
    with m as (
      select to_char(g, 'YYYY-MM') as label, greatest(g::date, p_start::date)::text as ms,
             least((g + interval '1 month - 1 day')::date, p_end::date)::text as me
        from generate_series(date_trunc('month', p_start::date), p_end::date, interval '1 month') g),
    x as (
      select m.label,
             (select count(*) from fleet.dispatches d where d.date between m.ms and m.me and d.status <> 'Cancelled'
                and (p_vehicle is null or d.vehicle_id = p_vehicle)) as trips,
             (select count(*) from fleet.dispatches d where d.date between m.ms and m.me and d.status = 'Completed'
                and (p_vehicle is null or d.vehicle_id = p_vehicle)) as completed,
             (select coalesce(sum(km), 0) from fleet.truck_figures(m.ms, m.me, p_vehicle)) as km,
             (select coalesce(sum(tonnes), 0) from fleet.truck_figures(m.ms, m.me, p_vehicle)) as tonnes,
             (select count(*) from fleet.dispatch_stops s join fleet.dispatches d on d.id = s.dispatch_id
               where d.date between m.ms and m.me and d.status = 'Completed'
                 and (p_vehicle is null or d.vehicle_id = p_vehicle)) as deliveries,
             (select count(*) from fleet.dispatch_stops s join fleet.dispatches d on d.id = s.dispatch_id
               where d.date between m.ms and m.me and d.status = 'Completed' and s.status = 'Delivered'
                 and (p_vehicle is null or d.vehicle_id = p_vehicle)) as delivered,
             (select coalesce(sum(fuel_l), 0) from fleet.truck_figures(m.ms, m.me, p_vehicle)) as fuel_l,
             (select coalesce(sum(fuel_cost + maint + other_cost), 0)
                from fleet.truck_figures(m.ms, m.me, p_vehicle)) as total,
             (select coalesce(sum(revenue), 0) from fleet.truck_figures(m.ms, m.me, p_vehicle)) as revenue,
             (select coalesce(jsonb_agg(fleet.trip_behaviour(d.id)), '[]') from fleet.dispatches d
               where d.date between m.ms and m.me and d.status <> 'Cancelled'
                 and (p_vehicle is null or d.vehicle_id = p_vehicle)) as beh
        from m)
    select coalesce(jsonb_agg(jsonb_build_array(
             label, trips, completed, round(km::numeric, 1), round(tonnes::numeric, 2), deliveries,
             round((delivered::numeric / nullif(deliveries, 0) * 100), 1), round(fuel_l::numeric, 1),
             round((km / nullif(fuel_l, 0))::numeric, 2), round(total::numeric, 2), round(revenue::numeric, 2),
             round((revenue - total)::numeric, 2), round(((revenue - total) / nullif(revenue, 0) * 100)::numeric, 1),
             round((total / nullif(km, 0))::numeric, 2), round((total / nullif(tonnes * 1000, 0))::numeric, 4),
             (select coalesce(sum((b ->> 'events')::int), 0) from jsonb_array_elements(beh) b),
             (select coalesce(sum(jsonb_array_length(b -> 'major') + jsonb_array_length(b -> 'minor')), 0)
                from jsonb_array_elements(beh) b),
             (select round(avg((b ->> 'score')::numeric), 1) from jsonb_array_elements(beh) b)) order by label), '[]')
      into r from x;
  elsif p_name in ('drivers', 'trips') then
    with t as (
      select d.id, d.date, d.ref, dr.name as driver, v.reg, d.status, d.distance_km,
             fleet.trip_behaviour(d.id) as b
        from fleet.dispatches d join fleet.drivers dr on dr.id = d.driver_id join fleet.vehicles v on v.id = d.vehicle_id
       where d.date between p_start and p_end and d.status in ('In transit', 'Completed')
         and (p_vehicle is null or d.vehicle_id = p_vehicle))
    select case when p_name = 'trips' then
             (select coalesce(jsonb_agg(jsonb_build_array(
                date, ref, driver, reg, status, round(distance_km::numeric, 1), (b ->> 'events')::int,
                round((b ->> 'max_speed')::numeric, 1), (b ->> 'score')::int, fleet.rating((b ->> 'score')::float),
                (select string_agg(x, '; ') from jsonb_array_elements_text((b -> 'major') || (b -> 'minor')) x))
                order by date desc, ref desc), '[]') from (select * from t order by date desc, ref desc limit 300) t)
           else
             (select coalesce(jsonb_agg(rw order by rw ->> 0), '[]') from (
                select jsonb_build_array(driver, count(*), round(sum(distance_km)::numeric, 1),
                         sum((b ->> 'events')::int),
                         round((sum((b ->> 'events')::int) * 100.0 / nullif(sum(distance_km), 0))::numeric, 2),
                         round(max((b ->> 'max_speed')::numeric), 1),
                         sum(jsonb_array_length(b -> 'major')), sum(jsonb_array_length(b -> 'minor')),
                         round(avg((b ->> 'score')::numeric), 1),
                         fleet.rating(avg((b ->> 'score')::float))) as rw
                  from t group by driver) q)
           end into r;
    cols := case when p_name = 'trips' then
              array['Date', 'Ref', 'Driver', 'Vehicle', 'Status', 'km', 'Overspeed events', 'Max speed', 'Score',
                    'Rating', 'Details']
            else array['Driver', 'Trips', 'Distance km', 'Overspeed events', 'Overspeed per 100 km', 'Max speed',
                       'Major issues', 'Minor issues', 'Avg score', 'Rating'] end;
  elsif p_name = 'fleet' then
    cols := array['Figure', 'Value'];
    with t as (select coalesce(sum(trips), 0) trips, coalesce(sum(km), 0) km, coalesce(sum(tonnes), 0) tonnes,
                      coalesce(sum(fuel_l), 0) fuel_l, coalesce(sum(fuel_cost), 0) fuel_cost,
                      coalesce(sum(maint), 0) maint, coalesce(sum(other_cost), 0) other_cost,
                      coalesce(sum(revenue), 0) revenue
                 from fleet.truck_figures(p_start, p_end, p_vehicle)),
         b as (select fleet.trip_behaviour(d.id) b from fleet.dispatches d
                where d.date between p_start and p_end and d.status in ('In transit', 'Completed')
                  and (p_vehicle is null or d.vehicle_id = p_vehicle))
    select jsonb_build_array(
             jsonb_build_array('Trips', trips), jsonb_build_array('Distance (km)', round(km::numeric, 1)),
             jsonb_build_array('Loads (t)', round(tonnes::numeric, 2)),
             jsonb_build_array('Fuel (L)', round(fuel_l::numeric, 1)),
             jsonb_build_array('Fuel economy (km/L)', round((km / nullif(fuel_l, 0))::numeric, 2)),
             jsonb_build_array('Fuel cost', round(fuel_cost::numeric, 2)),
             jsonb_build_array('Maintenance', round(maint::numeric, 2)),
             jsonb_build_array('Driver, tolls & other', round(other_cost::numeric, 2)),
             jsonb_build_array('Total expenses', round((fuel_cost + maint + other_cost)::numeric, 2)),
             jsonb_build_array('Revenue', round(revenue::numeric, 2)),
             jsonb_build_array('Margin', round((revenue - fuel_cost - maint - other_cost)::numeric, 2)),
             jsonb_build_array('Margin %', round(((revenue - fuel_cost - maint - other_cost) / nullif(revenue, 0) * 100)
                                                 ::numeric, 1)),
             jsonb_build_array('Cost per km', round(((fuel_cost + maint + other_cost) / nullif(km, 0))::numeric, 2)),
             jsonb_build_array('Cost per kg', round(((fuel_cost + maint + other_cost) / nullif(tonnes * 1000, 0))
                                                    ::numeric, 4)),
             jsonb_build_array('Overspeed events', (select coalesce(sum((b ->> 'events')::int), 0) from b)),
             jsonb_build_array('Non-compliance issues', (select coalesce(sum(jsonb_array_length(b -> 'major')
                                                          + jsonb_array_length(b -> 'minor')), 0) from b)),
             jsonb_build_array('Average driver score', (select round(avg((b ->> 'score')::numeric), 1) from b)))
      into r from t;
  else
    raise exception 'Unknown report %', p_name;
  end if;
  return jsonb_build_object('title', p_name, 'start', p_start, 'end', p_end, 'columns', to_jsonb(cols), 'rows', r);
end $$;

grant execute on function fleet.next_asset_code(text), fleet.save_vehicle(jsonb), fleet.save_driver(jsonb), fleet.trip_behaviour(integer),
  fleet.rating(double precision), fleet.truck_figures(text, text, integer), fleet.report(text, text, text, integer)
  to authenticated;
revoke execute on function fleet.save_vehicle(jsonb), fleet.save_driver(jsonb), fleet.trip_behaviour(integer),
  fleet.rating(double precision), fleet.truck_figures(text, text, integer), fleet.report(text, text, text, integer)
  from anon, public;
