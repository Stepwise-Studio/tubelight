-- A project, its trigger-created thread and all memberships commit together.
create or replace function public.create_workspace_project(
  p_owner uuid, p_name text, p_description text, p_color text, p_icon text, p_members uuid[]
) returns jsonb language plpgsql security invoker set search_path = pg_catalog, public as $$
declare
  project public.projects%rowtype;
  found_members integer;
begin
  perform id from public.teammates where owner_id = p_owner and id = any(p_members)
    order by id for share;
  get diagnostics found_members = row_count;
  if found_members <> cardinality(p_members) then return null; end if;
  insert into public.projects(owner_id, name, description, color, icon)
    values (p_owner, p_name, p_description, p_color, p_icon) returning * into project;
  insert into public.project_members(owner_id, project_id, teammate_id)
    select p_owner, project.id, member_id from unnest(p_members) as members(member_id);
  return to_jsonb(project);
end $$;
revoke all on function public.create_workspace_project(uuid,text,text,text,text,uuid[]) from public;
do $$
declare
  role_name text;
begin
  for role_name in select rolname from pg_roles where rolname in ('anon','authenticated','service_role','tl_records') loop
    execute format('%s on function public.create_workspace_project(uuid,text,text,text,text,uuid[]) %s %I',
      case when role_name in ('anon','authenticated') then 'revoke all' else 'grant execute' end,
      case when role_name in ('anon','authenticated') then 'from' else 'to' end, role_name);
  end loop;
end $$;
