-- Phase 1 PostgreSQL schema: Supabase owns identity; FastAPI owns authorization.
-- Run in the Supabase SQL editor. Business access remains server-side during MVP.

create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  display_name text not null default '',
  avatar_url text not null default '',
  status text not null default 'active' check (status in ('active', 'disabled', 'banned', 'deleted')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.families (
  id uuid primary key default gen_random_uuid(),
  name text not null default '',
  created_by uuid not null references auth.users(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.elders (
  id uuid primary key default gen_random_uuid(),
  display_name text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.family_members (
  family_id uuid not null references public.families(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  role text not null check (role in ('owner', 'parent', 'elder', 'viewer')),
  status text not null default 'active' check (status in ('invited', 'active', 'disabled')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (family_id, user_id)
);

create table if not exists public.elder_bindings (
  family_id uuid not null references public.families(id) on delete cascade,
  elder_id uuid not null references public.elders(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  role text not null check (role in ('parent', 'elder', 'viewer')),
  created_at timestamptz not null default now(),
  deleted_at timestamptz,
  primary key (elder_id, user_id, role)
);

create index if not exists idx_family_members_user on public.family_members(user_id, status);
create index if not exists idx_elder_bindings_user on public.elder_bindings(user_id) where deleted_at is null;
create index if not exists idx_elder_bindings_elder on public.elder_bindings(elder_id) where deleted_at is null;

-- No browser-direct business-table access in the MVP. FastAPI performs authorization
-- and uses a server-only database connection. Enabling RLS without permissive policies
-- makes accidental anon/authenticated Data API access fail closed.
alter table public.profiles enable row level security;
alter table public.families enable row level security;
alter table public.elders enable row level security;
alter table public.family_members enable row level security;
alter table public.elder_bindings enable row level security;

create or replace function public.handle_new_auth_user()
returns trigger
language plpgsql
security definer set search_path = ''
as $$
begin
  insert into public.profiles (id, display_name)
  values (new.id, coalesce(new.raw_user_meta_data ->> 'display_name', ''))
  on conflict (id) do nothing;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute procedure public.handle_new_auth_user();
