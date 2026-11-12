-- Fleet Manager Pro: driver app <-> office import
-- Installed by Fleet Manager (Settings > Mobile app > Enable Android access) when it is connected to this
-- Supabase database; otherwise run it in the Supabase SQL editor (Dashboard > SQL Editor > paste > Run).
-- Safe to re-run.
--
-- Accounts
--   * Drivers sign in to the Android app with Supabase Auth (email + password). Use the same email as on
--     the driver's record in Fleet Manager (Drivers > Email) so submissions match the right driver.
--   * The office account used by Fleet Manager (Settings > Mobile app) must carry the role "office":
--       update auth.users set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb) || '{"role":"office"}'
--       where email = 'office@yourcompany.com';
--
-- If Fleet Manager's own database is this same Supabase project, keep its tables in the private "fleet"
-- schema (the default in Settings > Database). Never put them in "public", which the web API exposes.

create extension if not exists pgcrypto;

create table if not exists public.mobile_submissions (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  submitted_by  uuid not null default auth.uid() references auth.users (id) on delete cascade,
  kind          text not null check (kind in ('trip', 'fuel', 'document', 'checklist')),
  vehicle_reg   text,
  driver_email  text default (auth.jwt() ->> 'email'),
  driver_name   text,
  payload       jsonb not null default '{}'::jsonb,
  attachments   jsonb not null default '[]'::jsonb,
  status        text not null default 'pending' check (status in ('pending', 'imported', 'rejected')),
  imported_at   timestamptz,
  import_note   text
);

create index if not exists mobile_submissions_pending on public.mobile_submissions (status, created_at);

create or replace function public.is_office() returns boolean
language sql stable as $$
  select coalesce((auth.jwt() -> 'app_metadata' ->> 'role') in ('office', 'admin'), false)
$$;

alter table public.mobile_submissions enable row level security;

drop policy if exists "drivers insert own" on public.mobile_submissions;
create policy "drivers insert own" on public.mobile_submissions
  for insert to authenticated
  with check (submitted_by = auth.uid()
              and status = 'pending'
              and driver_email = (auth.jwt() ->> 'email'));

drop policy if exists "drivers read own, office reads all" on public.mobile_submissions;
create policy "drivers read own, office reads all" on public.mobile_submissions
  for select to authenticated
  using (submitted_by = auth.uid() or public.is_office());

drop policy if exists "office marks imported" on public.mobile_submissions;
create policy "office marks imported" on public.mobile_submissions
  for update to authenticated
  using (public.is_office()) with check (public.is_office());

-- Private bucket for photos and scans. Drivers upload to a folder named after their user id:
--   fleet-uploads/<auth.uid()>/<anything>.jpg
-- (Some projects only let the storage admin change storage policies: then this part only warns, and the bucket
-- and its two policies can be added under Dashboard > Storage.)
do $$
begin
  insert into storage.buckets (id, name, public, file_size_limit)
  values ('fleet-uploads', 'fleet-uploads', false, 15728640)
  on conflict (id) do nothing;

  drop policy if exists "drivers upload to own folder" on storage.objects;
  create policy "drivers upload to own folder" on storage.objects
    for insert to authenticated
    with check (bucket_id = 'fleet-uploads' and (storage.foldername(name))[1] = auth.uid()::text);

  drop policy if exists "drivers read own files, office reads all" on storage.objects;
  create policy "drivers read own files, office reads all" on storage.objects
    for select to authenticated
    using (bucket_id = 'fleet-uploads'
           and ((storage.foldername(name))[1] = auth.uid()::text or public.is_office()));
exception when insufficient_privilege then
  raise warning 'Storage bucket/policies not installed (no permission): %', sqlerrm;
end $$;

notify pgrst, 'reload schema';  -- let the Data API see the new table straight away
