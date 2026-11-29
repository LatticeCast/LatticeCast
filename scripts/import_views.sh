#!/usr/bin/env bash
# Write exported views into each workspace's `_config` table (columns `type`,
# `data`), where the web
# client keeps them from 0.95.0. Run AFTER upgrading, with the file made by
# export_views.sh.
#
#   LC_URL=https://host LC_TOKEN=... bash scripts/import_views.sh views.json
#
# Needs write access to the workspaces, curl and jq. A table that already has
# entries in `_config` is skipped, so running it again is safe.
set -euo pipefail
shopt -s inherit_errexit

: "${LC_URL:?set LC_URL, e.g. http://localhost:13491}"
: "${LC_TOKEN:?set LC_TOKEN to an access token}"
in="${1:?usage: import_views.sh <views.json>}"

call() { # method path [json]
    curl --fail-with-body -sS -X "$1" -H "Authorization: Bearer $LC_TOKEN" \
        -H "Content-Type: application/json" ${3:+--data-raw "$3"} "$LC_URL/api/v1$2"
}

config_table() { # workspace_id -> the _config table as JSON
    local found
    found="$(call GET /tables | jq -c --arg ws "$1" \
        'map(select(.workspace_id == $ws and .table_name == "_config"))[0] // empty')"
    if [[ -z "$found" ]]; then
        found="$(call POST /tables "$(jq -nc --arg ws "$1" '{table_name: "_config", workspace_id: $ws,
            columns: [{name: "type", type: "text"}, {name: "data", type: "text"}]}')")"
    fi
    echo "$found"
}

jq -c '.[]' "$in" | while read -r table; do
    ws="$(jq -r .workspace_id <<<"$table")"
    tid="$(jq -r .table_id <<<"$table")"
    if ! call GET "/tables/$tid" >/dev/null 2>&1; then
        echo "table $tid: no longer exists, skipped"
        continue
    fi
    config="$(config_table "$ws")"
    cfg_id="$(jq -r .table_id <<<"$config")"
    col() { jq -r --arg name "$1" '.columns[] | select(.name == $name) | .column_id' <<<"$config"; }
    c_type="$(col type)" c_data="$(col data)"

    existing="$(call GET "/rows?table_ids=%5B$cfg_id%5D" | jq --arg c "$c_data" --argjson t "$tid" \
        '[.items[] | .row_data[$c] | fromjson? | select(.table_id == $t)] | length')"
    if [[ "$existing" != 0 ]]; then
        echo "table $tid: already has entries, skipped"
        continue
    fi

    add() { # type data -> new row_id
        call POST "/tables/$cfg_id/rows" "$(jq -nc --arg t "$c_type" --arg d "$c_data" --arg type "$1" \
            --argjson data "$2" '{row_data: {($t): $type, ($d): ($data | tojson)}}')" | jq -r .row_id
    }

    # A view's id becomes its row_id, so order and default are rewritten.
    ids='{}'
    while read -r view; do
        [[ -z "$view" ]] && continue
        new="$(add view "$(jq -c --argjson t "$tid" '{table_id: $t, name, type, config}' <<<"$view")")"
        ids="$(jq -c --arg old "$(jq -r .view_id <<<"$view")" --argjson new "$new" '. + {($old): $new}' <<<"$ids")"
    done < <(jq -c '.views[]' <<<"$table")

    add view_orders "$(jq -c --argjson ids "$ids" --argjson t "$tid" '{
        table_id: $t,
        order: [.view_order[] | $ids[tostring] // empty],
        default_view: ($ids[.default_view | tostring] // 0),
        view_config: (.view_config // {})}' <<<"$table")" >/dev/null
    echo "table $tid: $(jq '.views | length' <<<"$table") views imported"
done
