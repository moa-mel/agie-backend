from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('ledger', '0001_initial')]
    operations = [
        migrations.CreateModel(name='LedgerAccount', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('owner_type', models.CharField(max_length=20)),
            ('owner_id', models.CharField(max_length=64)),
            ('kind', models.CharField(max_length=20)),
        ], options={'constraints': [models.UniqueConstraint(fields=('owner_type', 'owner_id', 'kind'), name='agie_account_owner_kind_unique')]}),
        migrations.CreateModel(name='LedgerEvent', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('key', models.CharField(max_length=180, unique=True)),
            ('description', models.CharField(blank=True, max_length=240)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
        ]),
        migrations.CreateModel(name='LedgerPosting', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('delta', models.BigIntegerField()),
            ('account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='postings', to='ledger.ledgeraccount')),
            ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='postings', to='ledger.ledgerevent')),
        ], options={'constraints': [models.UniqueConstraint(fields=('event', 'account'), name='agie_posting_event_account_unique')],
                    'indexes':[models.Index(fields=['account'], name='agie_postin_account_e144bd_idx')]}),
    ]
