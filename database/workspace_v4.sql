-- Additive upgrade for Teach Buddy Chat. Existing documents remain in Stored documents.
begin;
alter table public.tb_documents drop constraint if exists tb_documents_kind_check;
alter table public.tb_documents add constraint tb_documents_kind_check check(kind in ('pdf','transcript','video'));
create table if not exists public.tb_chat_documents (
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  chat_id uuid not null,
  document_id uuid not null,
  primary key(chat_id,document_id),
  foreign key(chat_id,user_id) references public.tb_chats(id,user_id) on delete cascade,
  foreign key(document_id,user_id) references public.tb_documents(id,user_id) on delete cascade
);
create index if not exists tb_chat_documents_user_chat on public.tb_chat_documents(user_id,chat_id);
create index if not exists tb_chat_documents_doc_user on public.tb_chat_documents(document_id,user_id);
alter table public.tb_chat_documents enable row level security;
revoke all on public.tb_chat_documents from public,anon,authenticated;
grant select,insert,delete on public.tb_chat_documents to authenticated;
create policy tb_chat_documents_owner on public.tb_chat_documents for all to authenticated
 using ((select auth.uid())=user_id) with check ((select auth.uid())=user_id);

create table if not exists public.tb_study_activity (
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  day date not null,
  seconds integer not null check(seconds between 0 and 86400),
  last_seen timestamptz not null,
  primary key(user_id,day)
);
alter table public.tb_study_activity enable row level security;
revoke all on public.tb_study_activity from public,anon,authenticated;
grant select,insert,update on public.tb_study_activity to authenticated;
create policy tb_study_activity_owner on public.tb_study_activity for all to authenticated
 using ((select auth.uid())=user_id) with check ((select auth.uid())=user_id);

create or replace function public.tb_record_activity() returns void language sql security invoker set search_path='' as $$
 insert into public.tb_study_activity as a(user_id,day,seconds,last_seen)
 values((select auth.uid()),(now() at time zone 'UTC')::date,30,now())
 on conflict(user_id,day) do update set seconds=least(86400,a.seconds+30),last_seen=excluded.last_seen
 where excluded.last_seen-a.last_seen>=interval '25 seconds';
$$;
create or replace function public.tb_workspace_stats() returns jsonb language sql stable security invoker set search_path='' as $$
 select jsonb_build_object(
 'chats',(select count(*) from public.tb_chats where user_id=(select auth.uid())),
 'documents',(select count(*) from public.tb_documents where user_id=(select auth.uid())),
 'videos',(select count(*) from public.tb_documents where user_id=(select auth.uid()) and kind='video'),
 'questions',(select count(*) from public.tb_messages where user_id=(select auth.uid()) and role='user'),
 'seconds',(select coalesce(sum(seconds),0) from public.tb_study_activity where user_id=(select auth.uid())),
 'days',(select coalesce(jsonb_agg(jsonb_build_object('day',day,'seconds',seconds) order by day),'[]'::jsonb)
 from public.tb_study_activity where user_id=(select auth.uid()) and day >= (now() at time zone 'UTC')::date-6)
 );
$$;
revoke all on function public.tb_record_activity(),public.tb_workspace_stats() from public,anon,authenticated;
grant execute on function public.tb_record_activity(),public.tb_workspace_stats() to authenticated;
commit;
