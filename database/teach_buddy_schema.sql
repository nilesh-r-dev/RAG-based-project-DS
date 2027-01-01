-- Teach Buddy Chat v3.0 - Supabase only. Apply to the dedicated Teach Buddy project.
-- All application operations run with an authenticated user's JWT (not service_role).
begin;
create extension if not exists vector with schema extensions;

create table public.tb_documents (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  name text not null check (length(name) between 1 and 250),
  kind text not null check (kind in ('pdf','transcript')),
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  bytes integer not null check (bytes between 1 and 20971520),
  pages integer check (pages between 1 and 400),
  skipped_pages jsonb not null default '[]'::jsonb check (jsonb_typeof(skipped_pages) = 'array'),
  chunk_count integer not null check (chunk_count between 1 and 1500),
  created_at timestamptz not null default now(),
  unique (user_id, sha256),
  unique (id, user_id)
);
create index tb_documents_user_created_idx on public.tb_documents(user_id, created_at desc);

create table public.tb_chunks (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  document_id uuid not null,
  position integer not null check (position >= 0),
  text text not null check (length(text) between 1 and 50000),
  page integer check (page between 1 and 400),
  video_number text,
  title text,
  start double precision,
  "end" double precision,
  embedding extensions.vector(768) not null,
  search_vector tsvector generated always as (to_tsvector('simple'::regconfig, text)) stored,
  foreign key (document_id,user_id) references public.tb_documents(id,user_id) on delete cascade,
  unique(document_id,position),
  check (start is null or start >= 0),
  check ("end" is null or "end" >= start)
);
create index tb_chunks_user_doc_idx on public.tb_chunks(user_id,document_id);
create index tb_chunks_search_idx on public.tb_chunks using gin(search_vector);

create table public.tb_chats (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  title text not null default 'New chat' check (length(title) between 1 and 100),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(id,user_id)
);
create index tb_chats_user_updated_idx on public.tb_chats(user_id,updated_at desc);

create table public.tb_messages (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  chat_id uuid not null,
  role text not null check(role in ('user','assistant')),
  content text not null check(length(content) between 1 and 50000),
  sources jsonb not null default '[]'::jsonb check (jsonb_typeof(sources) = 'array'),
  created_at timestamptz not null default now(),
  foreign key(chat_id,user_id) references public.tb_chats(id,user_id) on delete cascade
);
create index tb_messages_user_chat_id_idx on public.tb_messages(user_id,chat_id,id);

-- Explicit grants plus ownership-based RLS: the browser key is not a privileged key.
alter table public.tb_documents enable row level security;
alter table public.tb_chunks enable row level security;
alter table public.tb_chats enable row level security;
alter table public.tb_messages enable row level security;
revoke all on public.tb_documents, public.tb_chunks, public.tb_chats, public.tb_messages from public, anon, authenticated;
grant select,insert,delete on public.tb_documents, public.tb_chunks, public.tb_messages to authenticated;
grant select,insert,update,delete on public.tb_chats to authenticated;
grant usage,select on sequence public.tb_chunks_id_seq, public.tb_messages_id_seq to authenticated;

create policy tb_documents_owner on public.tb_documents for all to authenticated
  using ((select auth.uid())=user_id) with check ((select auth.uid())=user_id);
create policy tb_chunks_owner on public.tb_chunks for all to authenticated
  using ((select auth.uid())=user_id) with check ((select auth.uid())=user_id);
create policy tb_chats_owner on public.tb_chats for all to authenticated
  using ((select auth.uid())=user_id) with check ((select auth.uid())=user_id);
create policy tb_messages_owner on public.tb_messages for all to authenticated
  using ((select auth.uid())=user_id) with check ((select auth.uid())=user_id);

-- Atomic ingest: all chunks or no document. Duplicate hashes are scoped by user.
create function public.tb_ingest_document(
 p_name text, p_kind text, p_sha256 text, p_bytes integer,
 p_pages integer, p_skipped_pages jsonb, p_chunks jsonb
) returns jsonb
language plpgsql security invoker set search_path = ''
as $$
declare
 v_user uuid := auth.uid();
 v_doc public.tb_documents%rowtype;
 v_count integer;
begin
 if v_user is null then raise exception 'Authentication required' using errcode='42501'; end if;
 if jsonb_typeof(p_chunks) is distinct from 'array' then raise exception 'Invalid chunks'; end if;
 v_count := jsonb_array_length(p_chunks);
 if v_count < 1 or v_count > 1500 then raise exception 'Document chunk limit exceeded'; end if;
 perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(v_user::text, 1));
 select d.* into v_doc from public.tb_documents d where d.user_id=v_user and d.sha256=p_sha256;
 if found then return jsonb_build_object('document',to_jsonb(v_doc)-'user_id','duplicate',true); end if;
 if (select count(*) from public.tb_documents d where d.user_id=v_user) >= 100 then
  raise exception 'Document library limit reached';
 end if;
 if (select count(*) from public.tb_chunks c where c.user_id=v_user) + v_count > 25000 then
  raise exception 'Study library chunk limit reached';
 end if;
 insert into public.tb_documents(user_id,name,kind,sha256,bytes,pages,skipped_pages,chunk_count)
 values(v_user,p_name,p_kind,p_sha256,p_bytes,p_pages,coalesce(p_skipped_pages,'[]'::jsonb),v_count)
 returning * into v_doc;
 insert into public.tb_chunks(user_id, document_id, position, text, page, video_number,title,start,"end",embedding)
 select v_user, v_doc.id, (r.ordinality-1)::integer, r.item->>'text',
    (r.item->>'page')::integer, r.item->>'video_number', r.item->>'title',
    (r.item->>'start')::double precision, (r.item->>'end')::double precision,
    (r.item->'embedding')::text::extensions.vector(768)
 from jsonb_array_elements(p_chunks) with ordinality as r(item, ordinality);
 return jsonb_build_object('document',to_jsonb(v_doc)-'user_id','duplicate',false);
end;
$$;

-- Exact cosine + indexed PostgreSQL full-text ranking, fused by reciprocal rank.
-- RLS applies to all table references; explicit user and document filters defend in depth.
create function public.tb_retrieve(
 p_query_embedding extensions.vector(768), p_keyword_query text,
 p_document_ids uuid[] default null, p_top_k integer default 8,
 p_min_similarity double precision default 0.35
) returns table (
 id bigint, document_id uuid, text text, page integer, video_number text,
 title text, start double precision, "end" double precision, name text, kind text
)
language sql stable security invoker set search_path = ''
as $$
 with bounds as (
   select greatest(1,least(20,p_top_k)) as k, greatest(24,least(80,p_top_k*4)) as candidates
 ),
 sem_candidates as (
   select c.id, 1-(c.embedding operator(extensions.<=>) p_query_embedding) as similarity
   from public.tb_chunks c
   where c.user_id=(select auth.uid())
     and (p_document_ids is null or c.document_id=any(p_document_ids))
   order by c.embedding operator(extensions.<=>) p_query_embedding, c.id
   limit (select candidates from bounds)
 ), sem as (
   select sc.id, row_number() over(order by sc.similarity desc,sc.id) as pos
   from sem_candidates sc where sc.similarity>=p_min_similarity
 ), words as (
   select pg_catalog.websearch_to_tsquery('simple'::regconfig,coalesce(p_keyword_query,'')) as q
 ), lex_candidates as (
   select c.id, pg_catalog.ts_rank_cd(c.search_vector,w.q) as relevance
   from public.tb_chunks c cross join words w
   where c.user_id=(select auth.uid())
     and (p_document_ids is null or c.document_id=any(p_document_ids))
     and c.search_vector @@ w.q
   order by relevance desc,c.id limit (select candidates from bounds)
 ), lex as (
   select l.id,row_number() over(order by l.relevance desc,l.id) as pos from lex_candidates l
 ), fused as (
   select r.id,sum(r.score) as score from (
      select s.id, 1.0/(60+s.pos) as score from sem s
      union all select l.id, 1.0/(60+l.pos) as score from lex l
   ) r group by r.id
 )
 select c.id,c.document_id,c.text,c.page,c.video_number,c.title,c.start,c."end",d.name,d.kind
 from fused f join public.tb_chunks c on c.id=f.id
 join public.tb_documents d on d.id=c.document_id and d.user_id=c.user_id
 where c.user_id=(select auth.uid())
 order by f.score desc,c.id limit (select k from bounds);
$$;

-- Save both sides of a completed chat turn in a single transaction.
create function public.tb_save_turn(p_chat_id uuid,p_question text,p_answer text,p_sources jsonb)
returns void language plpgsql security invoker set search_path=''
as $$
declare v_user uuid:=auth.uid(); v_title text;
begin
 select title into v_title from public.tb_chats where id=p_chat_id and user_id=v_user for update;
 if not found then raise exception 'Chat not found' using errcode='42501'; end if;
 insert into public.tb_messages(user_id,chat_id,role,content)
 values(v_user,p_chat_id,'user',p_question);
 insert into public.tb_messages(user_id,chat_id,role,content,sources)
 values(v_user,p_chat_id,'assistant',p_answer,p_sources);
 update public.tb_chats set title=case when v_title='New chat' then left(p_question,60) else v_title end,
 updated_at=now() where id=p_chat_id and user_id=v_user;
end;
$$;

revoke all on function public.tb_ingest_document(text,text,text,integer,integer,jsonb,jsonb),
 public.tb_retrieve(extensions.vector,text,uuid[],integer,double precision),
 public.tb_save_turn(uuid,text,text,jsonb) from public, anon, authenticated;
grant execute on function public.tb_ingest_document(text,text,text,integer,integer,jsonb,jsonb),
 public.tb_retrieve(extensions.vector,text,uuid[],integer,double precision),
 public.tb_save_turn(uuid,text,text,jsonb) to authenticated;
commit;
