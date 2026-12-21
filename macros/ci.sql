{# dbt macros used by the pipeline. dbt loads every macro in this folder.

   drop_ci_objects: drops only the models, seeds and snapshots that this project
                    builds, and only in the CI schema. Other objects in the schema
                    are not touched. It refuses to run outside CI mode, or on any
                    schema whose name does not start with CI.
   generate_schema_name and generate_database_name live in your own macro file
   and must return target.schema / target.database when DBT_CI_MODE is 'true'. #}

{% macro drop_ci_objects() %}
  {{ log("CI cleanup target: [" ~ target.database ~ "].[" ~ target.schema ~ "]", info=True) }}

  {% if env_var('DBT_CI_MODE', 'false') != 'true' %}
    {{ exceptions.raise_compiler_error("drop_ci_objects only runs in CI mode") }}
  {% endif %}
  {% if not target.schema.upper().startswith('CI') %}
    {{ exceptions.raise_compiler_error("Refusing to clean schema " ~ target.schema ~ ": name does not start with CI") }}
  {% endif %}

  {% for node in graph.nodes.values() %}
    {% if node.resource_type in ['model', 'seed', 'snapshot']
          and node.database | upper == target.database | upper
          and node.schema | upper == target.schema | upper %}
      {% set rel = adapter.get_relation(database=target.database, schema=target.schema, identifier=node.alias) %}
      {% if rel is not none %}
        {{ log("CI cleanup: dropping " ~ rel, info=True) }}
        {% do adapter.drop_relation(rel) %}
      {% endif %}
    {% endif %}
  {% endfor %}
{% endmacro %}