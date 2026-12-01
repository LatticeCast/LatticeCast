-- Two ways a column could be lost.
--
-- 1. update_col_order kept only the columns the caller listed, so a partial or
--    stale list deleted the rest, and their blob objects after the next row PUT.
--    The list must now name every column exactly once.
-- 2. update_col_order and delete_column computed the new column array from an
--    unlocked read, so a concurrent column write was silently undone. Both now
--    lock the table row first. NO KEY UPDATE, not UPDATE: row writes hold KEY
--    SHARE on it, and delete_column may still need to lock rows to drop an
--    index.
--
-- The lock is its own statement: the read that follows takes a new snapshot,
-- and a caller RLS does not let lock the row sees the same errors as before.

CREATE OR REPLACE FUNCTION public.update_col_order(
    p_workspace_id UUID,
    p_table_id     BIGINT,
    p_order        JSONB,
    p_by           UUID
) RETURNS JSONB
LANGUAGE plpgsql
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
    v_order_arr   TEXT[];
    v_old_columns JSONB;
    v_new_columns JSONB;
    v_new_cfg     JSONB;
BEGIN
    SELECT ARRAY(
        SELECT jsonb_array_elements_text(p_order)
    ) INTO v_order_arr;

    PERFORM 1
    FROM public.tables
    WHERE workspace_id = p_workspace_id AND table_id = p_table_id
    FOR NO KEY UPDATE;

    SELECT config -> 'columns'
    INTO   v_old_columns
    FROM   public.tables
    WHERE  workspace_id = p_workspace_id
    AND    table_id     = p_table_id;

    IF v_old_columns IS NULL THEN
        RAISE EXCEPTION 'table not found: %, %',
            p_workspace_id, p_table_id;
    END IF;

    -- Same length and every column listed: the list is a permutation.
    IF cardinality(v_order_arr) <> jsonb_array_length(v_old_columns)
        OR EXISTS (
            SELECT 1
            FROM jsonb_array_elements(v_old_columns) AS c
            WHERE (c ->> 'column_id' = ANY(v_order_arr)) IS NOT TRUE
        )
    THEN
        RAISE EXCEPTION 'col_order must list every column exactly once'
            USING ERRCODE = 'invalid_parameter_value';
    END IF;

    SELECT jsonb_agg(
        c ORDER BY array_position(
            v_order_arr, c ->> 'column_id'
        )
    )
    INTO   v_new_columns
    FROM   jsonb_array_elements(v_old_columns) AS c;

    UPDATE public.tables
    SET    config     = jsonb_set(
               config, '{columns}',
               coalesce(v_new_columns, '[]'::JSONB)
           ),
           updated_by = p_by,
           updated_at = now()
    WHERE  workspace_id = p_workspace_id
    AND    table_id     = p_table_id
    RETURNING config INTO v_new_cfg;

    RETURN v_new_cfg;
END;
$function$;

CREATE OR REPLACE FUNCTION public.delete_column(
    p_workspace_id UUID,
    p_table_id     BIGINT,
    p_column_id    TEXT,
    p_by           UUID
) RETURNS JSONB
LANGUAGE plpgsql
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
    v_old_columns JSONB;
    v_new_columns JSONB;
    v_new_cfg     JSONB;
    v_idx_name    TEXT;
BEGIN
    PERFORM 1
    FROM public.tables
    WHERE workspace_id = p_workspace_id AND table_id = p_table_id
    FOR NO KEY UPDATE;

    SELECT config -> 'columns' INTO v_old_columns
    FROM public.tables
    WHERE workspace_id = p_workspace_id AND table_id = p_table_id;
    IF v_old_columns IS NULL THEN
        RAISE EXCEPTION 'table not found: %, %', p_workspace_id, p_table_id;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM jsonb_array_elements(v_old_columns) AS column_data
        WHERE column_data ->> 'column_id' = p_column_id
    ) THEN
        RAISE EXCEPTION 'column not found: %', p_column_id;
    END IF;

    v_idx_name := public._build_rd_idx_name(p_workspace_id, p_table_id, p_column_id);
    PERFORM public.drop_row_data_index(
        p_workspace_id, v_idx_name, p_table_id, p_column_id
    );

    SELECT coalesce(jsonb_agg(column_data), '[]'::JSONB) INTO v_new_columns
    FROM jsonb_array_elements(v_old_columns) AS column_data
    WHERE column_data ->> 'column_id' <> p_column_id;
    UPDATE public.tables
    SET config = jsonb_set(config, '{columns}', v_new_columns),
        updated_by = p_by, updated_at = now()
    WHERE workspace_id = p_workspace_id AND table_id = p_table_id
    RETURNING config INTO v_new_cfg;
    RETURN v_new_cfg;
END;
$function$;
