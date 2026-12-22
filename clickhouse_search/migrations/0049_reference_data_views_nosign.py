import re

from django.db import migrations

UNSIGNED_GCS_SOURCE = re.compile(r"(gcs\('https://storage\.googleapis\.com/seqr-reference-data/[^']*')(?!, NOSIGN)")


def add_nosign_to_reference_data_views(apps, schema_editor):
    # Views created before NOSIGN was added to the public reference data sources can not be refreshed in ClickHouse 26.7+
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "SELECT name, as_select FROM system.tables WHERE database = currentDatabase() AND engine = 'MaterializedView'"
        )
        updated = 0
        for name, query in cursor.fetchall():
            nosign_query = UNSIGNED_GCS_SOURCE.sub(r'\1, NOSIGN', query)
            if nosign_query != query:
                cursor.execute(f'ALTER TABLE "{name}" MODIFY QUERY {nosign_query}')
                updated += 1
    print(f'Updated {updated} reference data views.')


class Migration(migrations.Migration):

    dependencies = [
        ('clickhouse_search', '0048_alter_entriessv_calls'),
    ]

    operations = [
        migrations.RunPython(add_nosign_to_reference_data_views, reverse_code=migrations.RunPython.noop),
    ]
