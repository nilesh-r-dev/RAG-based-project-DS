create index tb_chunks_doc_user_idx on public.tb_chunks(document_id,user_id);
create index tb_messages_chat_user_idx on public.tb_messages(chat_id,user_id);
