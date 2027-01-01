-- Atomic indexing + chat attachment: when either operation fails neither is committed.
begin;
create or replace function public.tb_ingest_chat_document(
 p_chat_id uuid, p_name text, p_kind text, p_sha256 text, p_bytes integer,
 p_pages integer, p_skipped_pages jsonb, p_chunks jsonb
) returns jsonb
language plpgsql security invoker set search_path = ''
as $$
declare
 v_user uuid := auth.uid();
 v_result jsonb;
 v_document uuid;
begin
 if v_user is null or not exists(select 1 from public.tb_chats c where c.id=p_chat_id and c.user_id=v_user) then
  raise exception 'Chat not found' using errcode='42501';
 end if;
 v_result := public.tb_ingest_document(p_name,p_kind,p_sha256,p_bytes,p_pages,p_skipped_pages,p_chunks);
 v_document := (v_result->'document'->>'id')::uuid;
 insert into public.tb_chat_documents(user_id,chat_id,document_id)
 values(v_user,p_chat_id,v_document)
 on conflict(chat_id,document_id) do nothing;
 return v_result;
end;
$$;
revoke all on function public.tb_ingest_chat_document(uuid,text,text,text,integer,integer,jsonb,jsonb) from public,anon,authenticated;
grant execute on function public.tb_ingest_chat_document(uuid,text,text,text,integer,integer,jsonb,jsonb) to authenticated;
commit;
