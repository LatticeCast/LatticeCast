-- The system announcement table was seeded (V70) with the types V80 retired.
-- LatticeQL omits such columns, so the public announcement query failed on
-- every install.
--
-- This table is LatticeCast's own: its client queries these columns by name,
-- so what they mean is known here. Users' columns are never converted by a
-- migration. Only the column definitions change; the stored values are already
-- text and epoch milliseconds, and the migration stops if any is not.

DO $$
DECLARE
    c_workspace CONSTANT UUID := 'f8bb8500-10f2-4e8c-b0a3-0d5c30778086';
    v_table     BIGINT;
    v_column    JSONB;
    v_id        TEXT;
    v_new_type  TEXT;
BEGIN
    FOR v_table, v_column IN
        SELECT t.table_id, c.column_data
        FROM   public.tables AS t
        CROSS JOIN LATERAL
            jsonb_array_elements(t.config -> 'columns') AS c (column_data)
        WHERE  t.workspace_id = c_workspace
        AND    t.table_name = 'announcement'
        AND    c.column_data ->> 'type' IN ('select', 'date')
    LOOP
        v_id := v_column ->> 'column_id';
        v_new_type := CASE v_column ->> 'type'
            WHEN 'date' THEN 'int'
            ELSE 'text'
        END;

        IF EXISTS (
            SELECT 1 FROM public.rows AS r
            WHERE  r.table_id = v_table
            AND    NOT public._column_value_fits(v_new_type, r.row_data -> v_id)
        ) THEN
            RAISE EXCEPTION 'announcement column % has a value that is not %',
                v_column ->> 'name', v_new_type;
        END IF;

        -- An index built for the old type must not outlive it.
        EXECUTE format(
            'DROP INDEX IF EXISTS public.%I',
            public._build_rd_idx_name(c_workspace, v_table, v_id)
        );
        EXECUTE format(
            'DROP INDEX IF EXISTS public.%I',
            public._build_rd_idx_name(v_table, v_id)
        );

        UPDATE public.tables AS t
        SET    config = jsonb_set(t.config, '{columns}', (
                   SELECT jsonb_agg(
                       CASE
                           WHEN c.column_data ->> 'column_id' = v_id
                               THEN c.column_data || jsonb_build_object(
                                   'type', v_new_type,
                                   'options',
                                   coalesce(v_column -> 'options', '{}'::JSONB)
                                   || jsonb_build_object(
                                       'display', v_column ->> 'type'
                                   )
                               )
                           ELSE c.column_data
                       END
                       ORDER BY c.ordinality
                   )
                   FROM jsonb_array_elements(t.config -> 'columns')
                       WITH ORDINALITY AS c (column_data, ordinality)
               )),
               updated_at = now()
        WHERE  t.table_id = v_table;
    END LOOP;
END;
$$;
