{# Simple naming rules.

   Normal run:  a model goes to the schema set for its folder in dbt_project.yml
                (+schema), used exactly as written. A model with no schema set
                goes to the profile's schema.
   CI run:      every model goes to the profile's schema, which is the CI schema
                (DBT_CI_MODE=true).

   The database is not overridden: models use the profile's database. #}

{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if env_var('DBT_CI_MODE', 'false') == 'true' -%}
        {{ return(target.schema) }}
    {%- elif custom_schema_name is none or custom_schema_name | trim == '' -%}
        {{ return(target.schema) }}
    {%- else -%}
        {{ return(custom_schema_name | trim) }}
    {%- endif -%}
{%- endmacro %}