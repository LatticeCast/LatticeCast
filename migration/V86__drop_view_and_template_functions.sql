-- Views and templates belong to the client. PostgreSQL keeps the primitives:
-- tables, columns, rows, blobs and indexes.
--
-- A client stores its views in an ordinary table of its own, and a template is
-- the client seeding a table through the same calls as anyone else.
--
-- public.table_views is dropped with its data. Export the views BEFORE applying
-- this (scripts/export_views.sh); nothing here moves them.

DROP TABLE IF EXISTS public.table_views;
DROP FUNCTION IF EXISTS public.trg_set_view_id_fn();

DROP FUNCTION IF EXISTS public.create_view(UUID, BIGINT, JSONB, UUID);
DROP FUNCTION IF EXISTS public.update_view(UUID, BIGINT, BIGINT, JSONB, UUID);
DROP FUNCTION IF EXISTS public.delete_view(UUID, BIGINT, BIGINT, UUID);
DROP FUNCTION IF EXISTS public.update_view_order(UUID, BIGINT, JSONB, UUID);
DROP FUNCTION IF EXISTS public.update_default_view(UUID, BIGINT, BIGINT, UUID);

DROP FUNCTION IF EXISTS
    public.create_table_from_template(UUID, VARCHAR, VARCHAR, UUID);
DROP FUNCTION IF EXISTS public._seed_blank(UUID, BIGINT, UUID);
DROP FUNCTION IF EXISTS public._seed_basic(UUID, BIGINT, UUID);
DROP FUNCTION IF EXISTS public._seed_pm(UUID, BIGINT, UUID);
DROP FUNCTION IF EXISTS public._seed_crm(UUID, BIGINT, UUID);
DROP FUNCTION IF EXISTS public._seed_workflow(UUID, BIGINT, UUID);
DROP FUNCTION IF EXISTS public._columns_name_map(JSONB);
