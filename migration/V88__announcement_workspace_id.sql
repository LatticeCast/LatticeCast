-- Give the system announcement workspace a recognisable fixed id.
--
-- No foreign key to workspaces updates on its own, so the workspace is created
-- under the new id, everything that refers to it is moved, and the old row is
-- deleted. Moving first matters: deleting a workspace cascades. Nothing keys a
-- stored file on the old id (the announcement table has no blob column).

DO $$
DECLARE
    c_old   CONSTANT UUID := 'f8bb8500-10f2-4e8c-b0a3-0d5c30778086';
    c_new   CONSTANT UUID := '00000000-0000-0000-0000-100000000001';
    v_index TEXT;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.workspaces WHERE workspace_id = c_old
    ) THEN
        RETURN;
    END IF;

    INSERT INTO public.workspaces (
        workspace_id, workspace_name, created_at, updated_at
    )
    SELECT c_new, workspace_name, created_at, now()
    FROM   public.workspaces
    WHERE  workspace_id = c_old;

    UPDATE public.workspace_members SET workspace_id = c_new
    WHERE  workspace_id = c_old;
    UPDATE public.tables SET workspace_id = c_new
    WHERE  workspace_id = c_old;
    -- The archive V66 made; its children follow through their own cascades.
    UPDATE public.tables_old SET workspace_id = c_new
    WHERE  workspace_id = c_old;

    -- Per-column indexes are named after the workspace id, so the API could no
    -- longer find these. An index is created again on request.
    FOR v_index IN
        SELECT indexname FROM pg_indexes
        WHERE  schemaname = 'public'
        AND    starts_with(indexname, 'idx_rd_f8bb850010f2_')
    LOOP
        EXECUTE format('DROP INDEX public.%I', v_index);
    END LOOP;

    DELETE FROM public.workspaces WHERE workspace_id = c_old;
END;
$$;
