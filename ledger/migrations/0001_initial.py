from django.db import migrations,models
class Migration(migrations.Migration):
    initial=True
    dependencies=[]
    operations=[migrations.CreateModel(name='Record',fields=[('id',models.CharField(primary_key=True,max_length=64,serialize=False)),('kind',models.CharField(max_length=20,db_index=True)),('data',models.JSONField())])]
